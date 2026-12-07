# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX Backtesting Engine
Тестирование стратегий на исторических данных.

Использует те же стратегии, режим рынка и position management
что и live движок — просто на исторических свечах.
"""

import time
import logging
import importlib
from dataclasses import dataclass
from typing import Optional

from exchanges.base import Kline

log = logging.getLogger("vortex.backtest")


class _StubDict:
    """Stub возвращающий пустой dict на любой вызов метода."""
    def __getattr__(self, name):
        return lambda *a, **kw: {}


class _StubEngine:
    """Заглушка engine для стратегий в бэктесте (без orderbook/derivatives)."""
    def __init__(self, config):
        self.config = config
        self.orderbook = _StubDict()
        self.derivatives = _StubDict()
        self.market_data = _StubDict()


@dataclass
class BacktestConfig:
    """Настройки бэктеста"""
    pair: str = "BTCUSDT"
    timeframe: str = "15m"
    higher_tf: str = "1h"
    kline_limit: int = 1000       # кол-во свечей (1000 * 15m ≈ 10 дней)
    initial_balance: float = 10000.0
    leverage: int = 5
    position_size_pct: float = 2.0
    min_score: int = 60
    sl_mult: float = 1.2
    tp1_mult: float = 1.5
    tp2_mult: float = 2.5
    tp3_mult: float = 4.0
    tp1_close_pct: float = 0.15
    tp2_close_pct: float = 0.20
    trail_atr_mult: float = 2.5
    strategies: list = None       # None = все

    def __post_init__(self):
        if self.strategies is None:
            self.strategies = [
                "momentum", "mean_reversion", "breakout",
                "grid", "scalping", "funding_arb", "liquidity_sweep",
                "stat_arb"
            ]


class BacktestResult:
    """Результат бэктеста"""

    def __init__(self):
        self.trades: list[dict] = []
        self.equity_curve: list[float] = []  # balance после каждой сделки
        self.initial_balance: float = 10000
        self.final_balance: float = 10000
        self.total_pnl_pct: float = 0
        self.total_trades: int = 0
        self.wins: int = 0
        self.losses: int = 0
        self.winrate: float = 0
        self.profit_factor: float = 0
        self.max_drawdown_pct: float = 0
        self.best_trade: float = 0
        self.worst_trade: float = 0
        self.avg_win: float = 0
        self.avg_loss: float = 0
        self.avg_r: float = 0
        self.sharpe: float = 0
        self.duration_hours: float = 0
        self.pair: str = ""
        self.timeframe: str = ""
        self.klines_count: int = 0
        self.strategy_breakdown: dict = {}
        self.status: str = "pending"  # pending / running / done / error
        self.progress: float = 0.0    # 0..1
        self.error: str = ""

    def compute(self):
        """Рассчитать финальные метрики"""
        self.total_trades = len(self.trades)
        if self.total_trades == 0:
            self.status = "done"
            return

        self.wins = sum(1 for t in self.trades if t["pnl_pct"] > 0)
        self.losses = self.total_trades - self.wins
        self.winrate = self.wins / self.total_trades * 100

        pnls = [t["pnl_pct"] for t in self.trades]
        self.total_pnl_pct = sum(pnls)
        self.best_trade = max(pnls)
        self.worst_trade = min(pnls)

        win_pnls = [p for p in pnls if p > 0]
        loss_pnls = [abs(p) for p in pnls if p < 0]
        self.avg_win = sum(win_pnls) / len(win_pnls) if win_pnls else 0
        self.avg_loss = sum(loss_pnls) / len(loss_pnls) if loss_pnls else 0
        self.profit_factor = round(
            sum(win_pnls) / sum(loss_pnls), 2) if loss_pnls and sum(loss_pnls) > 0 else 99.0

        # Avg R
        r_mults = [t.get("r_multiple", 0) for t in self.trades]
        self.avg_r = sum(r_mults) / len(r_mults) if r_mults else 0

        # Max drawdown
        peak = self.initial_balance
        max_dd = 0
        bal = self.initial_balance
        for pnl in pnls:
            bal += bal * pnl / 100
            peak = max(peak, bal)
            dd = (peak - bal) / peak * 100
            max_dd = max(max_dd, dd)
        self.max_drawdown_pct = round(max_dd, 2)
        self.final_balance = round(bal, 2)

        # Sharpe (simplified, annualized assuming 15m candles)
        if len(pnls) > 1:
            import math
            mean_pnl = sum(pnls) / len(pnls)
            std_pnl = math.sqrt(sum((p - mean_pnl) ** 2 for p in pnls) / (len(pnls) - 1))
            if std_pnl > 0:
                # ~35000 15m candles per year
                self.sharpe = round(mean_pnl / std_pnl * math.sqrt(35000 / max(1, self.klines_count) * len(pnls)), 2)

        # Strategy breakdown
        by_strat = {}
        for t in self.trades:
            s = t.get("strategy", "?")
            if s not in by_strat:
                by_strat[s] = {"trades": 0, "wins": 0, "pnl": 0, "r_total": 0}
            by_strat[s]["trades"] += 1
            if t["pnl_pct"] > 0:
                by_strat[s]["wins"] += 1
            by_strat[s]["pnl"] += t["pnl_pct"]
            by_strat[s]["r_total"] += t.get("r_multiple", 0)

        for s, data in by_strat.items():
            data["winrate"] = round(data["wins"] / data["trades"] * 100, 1) if data["trades"] else 0
            data["avg_r"] = round(data["r_total"] / data["trades"], 2) if data["trades"] else 0
            data["pnl"] = round(data["pnl"], 2)

        self.strategy_breakdown = by_strat
        self.status = "done"


class BacktestEngine:
    """
    Бэктест движок. Прогоняет стратегии на исторических свечах.

    Использует:
    - RegimeDetector (без orderbook/derivatives)
    - Те же Strategy классы
    - Упрощённый position tracking (paper-only)
    """

    def __init__(self, exchange, config: BacktestConfig, full_config: dict):
        self.exchange = exchange
        self.bt_config = config
        self.full_config = full_config
        self.result = BacktestResult()
        self._running = False
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self) -> BacktestResult:
        """Запустить бэктест. Блокирующий вызов."""
        cfg = self.bt_config
        self.result.status = "running"
        self.result.pair = cfg.pair
        self.result.timeframe = cfg.timeframe
        self.result.initial_balance = cfg.initial_balance
        self._running = True

        try:
            return self._run_internal()
        except Exception as e:
            log.error(f"Backtest error: {e}", exc_info=True)
            self.result.status = "error"
            self.result.error = str(e)
            return self.result
        finally:
            self._running = False

    def _run_internal(self) -> BacktestResult:
        cfg = self.bt_config
        result = self.result

        # 1. Загружаем исторические данные
        log.info(f"Backtest: loading {cfg.kline_limit} klines for {cfg.pair} {cfg.timeframe}...")
        result.progress = 0.05

        klines = self.exchange.get_klines(cfg.pair, cfg.timeframe, limit=cfg.kline_limit)
        if not klines or len(klines) < 100:
            result.status = "error"
            result.error = f"Недостаточно данных: {len(klines) if klines else 0} свечей"
            return result

        result.klines_count = len(klines)
        log.info(f"Backtest: loaded {len(klines)} klines")

        # Higher TF (опционально)
        htf_klines = []
        if cfg.higher_tf:
            try:
                htf_klines = self.exchange.get_klines(
                    cfg.pair, cfg.higher_tf, limit=cfg.kline_limit // 4)
            except Exception:
                pass

        result.progress = 0.10

        # 2. Загружаем компоненты
        from core.regime import RegimeDetector
        from data import indicators as ind

        regime_detector = RegimeDetector()

        # Загружаем стратегии (с stub engine для orderbook/derivatives)
        stub_engine = _StubEngine(self.full_config)
        strategies = {}
        strategy_config = self.full_config.get("strategies", {})
        for name in cfg.strategies:
            strat_cfg = strategy_config.get(name, {})
            # Учитываем enabled флаг из конфига
            if not strat_cfg.get("enabled", True):
                continue
            try:
                mod = importlib.import_module(f"strategies.{name}")
                cls_name = "".join(w.capitalize() for w in name.split("_")) + "Strategy"
                cls = getattr(mod, cls_name)
                strategies[name] = cls(stub_engine, strat_cfg)
            except Exception as e:
                log.debug(f"Backtest: strategy {name} not loaded: {e}")

        if not strategies:
            result.status = "error"
            result.error = "Нет стратегий для тестирования"
            return result

        log.info(f"Backtest: {len(strategies)} strategies loaded")

        # 3. Симуляция — идём по свечам
        warmup = 60  # первые 60 свечей — прогрев индикаторов
        balance = cfg.initial_balance
        result.equity_curve = [balance]

        # Простой position tracker
        position = None  # одна позиция за раз (упрощение)
        trades = []

        total_candles = len(klines) - warmup
        for i in range(warmup, len(klines)):
            if self._cancel:
                result.status = "error"
                result.error = "Отменено"
                return result

            # Прогресс
            result.progress = 0.10 + 0.85 * (i - warmup) / total_candles

            # Текущее окно свечей
            window = klines[:i + 1]
            current = klines[i]

            # ── Обновляем позицию (если есть) ──
            if position:
                close_result = self._update_position(position, current, cfg)
                if close_result:
                    # Позиция закрылась
                    pnl_pct = close_result["pnl_pct"]
                    balance += balance * pnl_pct / 100
                    result.equity_curve.append(balance)
                    trades.append(close_result)
                    position = None

            # ── Анализ для нового сигнала (если нет позиции) ──
            if position is None and len(window) >= 50:
                # Режим
                regime_info = regime_detector.detect(window)
                regime = regime_info["regime"]
                active = regime_info.get("active_strategies",
                                          regime_detector.get_active_strategies(regime))

                # Стратегии
                best_signal = None
                best_score = 0

                for strat_name in active:
                    strat = strategies.get(strat_name)
                    if not strat:
                        continue
                    try:
                        signal = strat.analyze(cfg.pair, window, regime_info)
                        if signal and signal.get("score", 0) > best_score:
                            best_score = signal["score"]
                            best_signal = signal
                    except Exception:
                        pass

                # HTF confirmation (если есть данные)
                if best_signal and htf_klines:
                    htf_window = [k for k in htf_klines if k.ts <= current.ts]
                    if len(htf_window) >= 30:
                        ema9 = ind.ema(htf_window, 9)
                        ema21 = ind.ema(htf_window, 21)
                        if ema9 and ema21:
                            htf_bull = ema9[-1] > ema21[-1]
                            side = best_signal["side"]
                            if (side == "long" and not htf_bull) or \
                               (side == "short" and htf_bull):
                                best_signal["score"] = int(best_signal["score"] * 0.7)

                # Открываем позицию
                if best_signal and best_signal.get("score", 0) >= cfg.min_score:
                    entry = current.close
                    sl = best_signal.get("sl", 0)
                    tp1 = best_signal.get("tp1", 0)
                    tp2 = best_signal.get("tp2", 0)
                    tp3 = best_signal.get("tp3", 0)
                    atr = best_signal.get("atr", 0)

                    # R:R фильтр (минимум 1.0)
                    risk_d = abs(entry - sl)
                    reward_d = abs(tp1 - entry) if tp1 else 0
                    rr_ok = (reward_d / risk_d >= 1.0) if risk_d > 0 else False

                    if entry > 0 and sl > 0 and rr_ok:
                        risk_pct = abs(entry - sl) / entry * 100
                        qty_usd = balance * cfg.position_size_pct / 100 * cfg.leverage
                        qty = qty_usd / entry

                        position = {
                            "pair": cfg.pair,
                            "side": best_signal["side"],
                            "entry": entry,
                            "qty": qty,
                            "sl": sl,
                            "trail_sl": sl,
                            "initial_sl": sl,
                            "tp1": tp1,
                            "tp2": tp2,
                            "tp3": tp3,
                            "atr": atr,
                            "strategy": best_signal.get("strategy", "?"),
                            "regime": regime,
                            "score": best_signal.get("score", 0),
                            "reasons": best_signal.get("reasons", []),
                            "open_time": current.ts,
                            "open_idx": i,
                            "tp1_hit": False,
                            "tp2_hit": False,
                            "max_pnl_pct": 0,
                            "min_pnl_pct": 0,
                        }

        # Закрываем незакрытую позицию по последней цене
        if position:
            close_result = self._force_close(position, klines[-1], "END_OF_DATA")
            balance += balance * close_result["pnl_pct"] / 100
            result.equity_curve.append(balance)
            trades.append(close_result)

        result.trades = trades
        result.progress = 1.0

        # Время бэктеста
        if klines:
            result.duration_hours = (klines[-1].ts - klines[warmup].ts) / 1000 / 3600

        result.compute()
        log.info(f"Backtest done: {result.total_trades} trades, "
                 f"PnL={result.total_pnl_pct:+.2f}%, WR={result.winrate:.1f}%, "
                 f"PF={result.profit_factor}, DD={result.max_drawdown_pct:.1f}%")
        return result

    def _update_position(self, pos: dict, kline: Kline,
                          cfg: BacktestConfig) -> Optional[dict]:
        """Обновить позицию на новой свече. Возвращает trade dict если закрылась."""
        side = pos["side"]
        entry = pos["entry"]
        high = kline.high
        low = kline.low
        close = kline.close

        # PnL текущий
        if side == "long":
            pnl_pct = (close - entry) / entry * 100
            worst_pnl = (low - entry) / entry * 100
            best_pnl = (high - entry) / entry * 100
        else:
            pnl_pct = (entry - close) / entry * 100
            worst_pnl = (entry - high) / entry * 100
            best_pnl = (entry - low) / entry * 100

        pos["max_pnl_pct"] = max(pos["max_pnl_pct"], best_pnl)
        pos["min_pnl_pct"] = min(pos["min_pnl_pct"], worst_pnl)

        # ── Проверяем SL ──
        sl_hit = (side == "long" and low <= pos["trail_sl"]) or \
                 (side == "short" and high >= pos["trail_sl"])
        if sl_hit:
            exit_price = pos["trail_sl"]
            reason = "Trail_SL" if pos["tp1_hit"] else "SL"
            return self._make_trade(pos, exit_price, reason, cfg)

        # ── Проверяем TP1 ──
        if not pos["tp1_hit"]:
            tp1_hit = (side == "long" and high >= pos["tp1"]) or \
                      (side == "short" and low <= pos["tp1"])
            if tp1_hit:
                pos["tp1_hit"] = True
                # Безубыток
                pos["trail_sl"] = entry
                # Partial close учитываем как уменьшение qty
                pos["qty"] *= (1 - cfg.tp1_close_pct)

        # ── Проверяем TP2 ──
        if pos["tp1_hit"] and not pos["tp2_hit"]:
            tp2_hit = (side == "long" and high >= pos["tp2"]) or \
                      (side == "short" and low <= pos["tp2"])
            if tp2_hit:
                pos["tp2_hit"] = True
                pos["qty"] *= (1 - cfg.tp2_close_pct)
                # Подтягиваем SL
                if pos["atr"] > 0:
                    if side == "long":
                        pos["trail_sl"] = max(pos["trail_sl"],
                                              close - pos["atr"] * cfg.trail_atr_mult * 0.7)
                    else:
                        pos["trail_sl"] = min(pos["trail_sl"],
                                              close + pos["atr"] * cfg.trail_atr_mult * 0.7)

        # ── Проверяем TP3 ──
        tp3_hit = (side == "long" and high >= pos["tp3"]) or \
                  (side == "short" and low <= pos["tp3"])
        if tp3_hit:
            return self._make_trade(pos, pos["tp3"], "TP3", cfg)

        # ── ATR trailing (после TP1) ──
        if pos["tp1_hit"] and pos["atr"] > 0:
            # После TP2 — агрессивный trail (0.5x), после TP1 — нормальный (0.8x)
            trail_mult = cfg.trail_atr_mult * (0.5 if pos["tp2_hit"] else 0.8)
            if side == "long":
                new_sl = close - pos["atr"] * trail_mult
                if new_sl > pos["trail_sl"]:
                    pos["trail_sl"] = new_sl
            else:
                new_sl = close + pos["atr"] * trail_mult
                if new_sl < pos["trail_sl"]:
                    pos["trail_sl"] = new_sl

        # ── Max age (48h для 15m = 192 свечей) ──
        age_ms = kline.ts - pos["open_time"]
        if age_ms > 48 * 3600 * 1000:
            return self._make_trade(pos, close, "MAX_AGE", cfg)

        return None

    def _make_trade(self, pos: dict, exit_price: float, reason: str,
                     cfg: BacktestConfig) -> dict:
        """Создать запись о закрытой сделке"""
        entry = pos["entry"]
        side = pos["side"]

        if side == "long":
            pnl_raw = (exit_price - entry) / entry * 100
        else:
            pnl_raw = (entry - exit_price) / entry * 100

        pnl_leveraged = pnl_raw * cfg.leverage
        fee_pct = 0.08 * cfg.leverage  # комиссия round-trip в % от маржи
        pnl_net = round(pnl_leveraged - fee_pct, 2)

        # R-multiple
        initial_risk = abs(entry - pos["initial_sl"])
        r_mult = 0
        if initial_risk > 0:
            if side == "long":
                r_mult = (exit_price - entry) / initial_risk
            else:
                r_mult = (entry - exit_price) / initial_risk

        return {
            "pair": pos["pair"],
            "side": side,
            "entry": entry,
            "exit": exit_price,
            "pnl_pct": pnl_net,
            "pnl_raw_pct": round(pnl_raw, 4),
            "r_multiple": round(r_mult, 2),
            "reason": reason,
            "strategy": pos["strategy"],
            "regime": pos["regime"],
            "score": pos["score"],
            "tp1_hit": pos["tp1_hit"],
            "tp2_hit": pos["tp2_hit"],
            "max_pnl_pct": round(pos["max_pnl_pct"], 2),
            "min_pnl_pct": round(pos["min_pnl_pct"], 2),
            "reasons": pos.get("reasons", []),
            "open_time": pos["open_time"],
        }

    def _force_close(self, pos: dict, kline: Kline, reason: str) -> dict:
        """Принудительно закрыть по текущей цене"""
        return self._make_trade(pos, kline.close, reason, self.bt_config)


# ─────────────────────────────────────────────────
#  Multi-pair backtest
# ─────────────────────────────────────────────────

class MultiPairResult:
    """Агрегированный результат бэктеста по нескольким парам."""

    def __init__(self):
        self.pair_results: dict[str, BacktestResult] = {}
        self.initial_balance: float = 10000
        self.final_balance: float = 10000
        self.total_pnl_pct: float = 0
        self.total_trades: int = 0
        self.wins: int = 0
        self.losses: int = 0
        self.winrate: float = 0
        self.profit_factor: float = 0
        self.max_drawdown_pct: float = 0
        self.avg_r: float = 0
        self.sharpe: float = 0
        self.strategy_breakdown: dict = {}
        self.pair_breakdown: dict = {}
        self.equity_curve: list[float] = []
        self.status: str = "pending"
        self.progress: float = 0.0
        self.error: str = ""
        self.pairs_done: int = 0
        self.pairs_total: int = 0

    def compute(self):
        """Агрегировать результаты всех пар."""
        if not self.pair_results:
            self.status = "done"
            return

        # Собираем все сделки с timestamp для правильной equity curve
        all_trades = []
        for pair, res in self.pair_results.items():
            for t in res.trades:
                t["_pair"] = pair
                all_trades.append(t)

        # Сортируем по времени открытия
        all_trades.sort(key=lambda t: t.get("open_time", 0))

        self.total_trades = len(all_trades)
        if self.total_trades == 0:
            self.status = "done"
            return

        self.wins = sum(1 for t in all_trades if t["pnl_pct"] > 0)
        self.losses = self.total_trades - self.wins
        self.winrate = self.wins / self.total_trades * 100

        pnls = [t["pnl_pct"] for t in all_trades]
        self.total_pnl_pct = sum(pnls)

        win_pnls = [p for p in pnls if p > 0]
        loss_pnls = [abs(p) for p in pnls if p < 0]
        self.profit_factor = round(
            sum(win_pnls) / sum(loss_pnls), 2) if loss_pnls and sum(loss_pnls) > 0 else 99.0

        # Avg R
        r_mults = [t.get("r_multiple", 0) for t in all_trades]
        self.avg_r = sum(r_mults) / len(r_mults) if r_mults else 0

        # Equity curve (единый баланс)
        balance = self.initial_balance
        self.equity_curve = [balance]
        peak = balance
        max_dd = 0
        for pnl in pnls:
            balance += balance * pnl / 100
            self.equity_curve.append(balance)
            peak = max(peak, balance)
            dd = (peak - balance) / peak * 100
            max_dd = max(max_dd, dd)

        self.final_balance = round(balance, 2)
        self.max_drawdown_pct = round(max_dd, 2)

        # Sharpe
        if len(pnls) > 1:
            import math
            mean_pnl = sum(pnls) / len(pnls)
            std_pnl = math.sqrt(sum((p - mean_pnl) ** 2 for p in pnls) / (len(pnls) - 1))
            if std_pnl > 0:
                self.sharpe = round(mean_pnl / std_pnl * math.sqrt(len(pnls)), 2)

        # Strategy breakdown (агрегированный)
        by_strat = {}
        for t in all_trades:
            s = t.get("strategy", "?")
            if s not in by_strat:
                by_strat[s] = {"trades": 0, "wins": 0, "pnl": 0, "r_total": 0}
            by_strat[s]["trades"] += 1
            if t["pnl_pct"] > 0:
                by_strat[s]["wins"] += 1
            by_strat[s]["pnl"] += t["pnl_pct"]
            by_strat[s]["r_total"] += t.get("r_multiple", 0)

        for s, data in by_strat.items():
            data["winrate"] = round(data["wins"] / data["trades"] * 100, 1) if data["trades"] else 0
            data["avg_r"] = round(data["r_total"] / data["trades"], 2) if data["trades"] else 0
            data["pnl"] = round(data["pnl"], 2)

        self.strategy_breakdown = by_strat

        # Pair breakdown
        for pair, res in self.pair_results.items():
            self.pair_breakdown[pair] = {
                "trades": res.total_trades,
                "wins": res.wins,
                "winrate": round(res.winrate, 1),
                "pnl": round(res.total_pnl_pct, 2),
                "avg_r": round(res.avg_r, 2),
                "max_dd": round(res.max_drawdown_pct, 1),
                "pf": res.profit_factor,
            }

        self.status = "done"


class MultiPairBacktest:
    """Бэктест по нескольким парам последовательно."""

    def __init__(self, exchange, pairs: list[str], base_config: BacktestConfig,
                 full_config: dict):
        self.exchange = exchange
        self.pairs = pairs
        self.base_config = base_config
        self.full_config = full_config
        self.result = MultiPairResult()
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self) -> MultiPairResult:
        """Запустить бэктест по всем парам. Блокирующий вызов."""
        self.result.status = "running"
        self.result.pairs_total = len(self.pairs)
        self.result.initial_balance = self.base_config.initial_balance

        try:
            for idx, pair in enumerate(self.pairs):
                if self._cancel:
                    self.result.status = "error"
                    self.result.error = "Отменено"
                    return self.result

                self.result.pairs_done = idx
                self.result.progress = idx / len(self.pairs)

                log.info(f"MultiPair backtest [{idx+1}/{len(self.pairs)}]: {pair}")

                cfg = BacktestConfig(
                    pair=pair,
                    timeframe=self.base_config.timeframe,
                    higher_tf=self.base_config.higher_tf,
                    kline_limit=self.base_config.kline_limit,
                    initial_balance=self.base_config.initial_balance,
                    leverage=self.base_config.leverage,
                    position_size_pct=self.base_config.position_size_pct,
                    min_score=self.base_config.min_score,
                    sl_mult=self.base_config.sl_mult,
                    tp1_mult=self.base_config.tp1_mult,
                    tp2_mult=self.base_config.tp2_mult,
                    tp3_mult=self.base_config.tp3_mult,
                    tp1_close_pct=self.base_config.tp1_close_pct,
                    tp2_close_pct=self.base_config.tp2_close_pct,
                    trail_atr_mult=self.base_config.trail_atr_mult,
                    strategies=self.base_config.strategies,
                )

                engine = BacktestEngine(self.exchange, cfg, self.full_config)
                pair_result = engine.run()

                if pair_result.status == "done" and pair_result.total_trades > 0:
                    self.result.pair_results[pair] = pair_result
                elif pair_result.status == "error":
                    log.warning(f"MultiPair: {pair} error: {pair_result.error}")

            self.result.pairs_done = len(self.pairs)
            self.result.progress = 1.0
            self.result.compute()

            log.info(f"MultiPair backtest done: {len(self.result.pair_results)} pairs, "
                     f"{self.result.total_trades} trades, "
                     f"PnL={self.result.total_pnl_pct:+.2f}%")
            return self.result

        except Exception as e:
            log.error(f"MultiPair backtest error: {e}", exc_info=True)
            self.result.status = "error"
            self.result.error = str(e)
            return self.result
