# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX Walk-Forward Optimizer

Оптимизатор параметров стратегий на исторических данных.
Использует walk-forward метод: Train → Test → сдвиг → повтор.

Процесс:
1. Разделяем данные на окна (70% обучение, 30% тест)
2. На каждом окне перебираем комбинации параметров
3. Лучшая комбинация тестируется на OOS (out-of-sample)
4. Финальный результат = среднее OOS performance

Это защищает от оверфита — параметры проверяются на данных,
которые оптимизатор не видел.
"""

import time
import logging
import itertools
from dataclasses import dataclass, field
from typing import Optional

log = logging.getLogger("vortex.optimizer")


# ═══════════════════════════════════════════════════════════
#  PARAMETER GRID
# ═══════════════════════════════════════════════════════════

# Параметры которые можно оптимизировать
PARAM_GRID = {
    "min_score": [50, 55, 60, 65, 70, 75],
    "sl_mult": [0.8, 1.0, 1.2, 1.5, 2.0],
    "tp1_mult": [1.0, 1.5, 2.0, 2.5],
    "tp2_mult": [2.0, 2.5, 3.0, 4.0],
    "tp3_mult": [3.0, 4.0, 5.0, 6.0],
    "trail_atr_mult": [1.5, 2.0, 2.5, 3.0],
    "tp1_close_pct": [0.10, 0.15, 0.20, 0.25],
    "tp2_close_pct": [0.15, 0.20, 0.25, 0.30],
}

# Быстрый grid (меньше комбинаций для первого прохода)
PARAM_GRID_FAST = {
    "min_score": [55, 65, 75],
    "sl_mult": [1.0, 1.5],
    "tp1_mult": [1.5, 2.5],
    "trail_atr_mult": [2.0, 3.0],
}


@dataclass
class OptConfig:
    """Настройки оптимизатора."""
    pair: str = "BTCUSDT"
    timeframe: str = "15m"
    kline_limit: int = 2000       # общий объём данных
    n_windows: int = 3            # количество walk-forward окон
    train_pct: float = 0.70       # доля обучения в каждом окне
    initial_balance: float = 10000
    leverage: int = 5
    position_size_pct: float = 2.0
    fast_mode: bool = True        # быстрый grid (меньше комбинаций)
    optimize_params: list = None  # какие параметры оптимизировать (None = fast grid)
    metric: str = "sharpe"        # метрика: sharpe, profit_factor, pnl, avg_r

    def __post_init__(self):
        if self.optimize_params is None:
            self.optimize_params = list(
                PARAM_GRID_FAST.keys() if self.fast_mode else PARAM_GRID.keys()
            )


@dataclass
class OptResult:
    """Результат оптимизации."""
    status: str = "pending"   # pending / running / done / error
    progress: float = 0.0
    error: str = ""

    # Лучшие параметры
    best_params: dict = field(default_factory=dict)
    best_in_sample_score: float = 0
    best_oos_score: float = 0

    # Walk-forward окна
    windows: list = field(default_factory=list)
    # [{train_score, test_score, best_params, trades_train, trades_test}]

    # Сводка
    avg_oos_pnl: float = 0
    avg_oos_winrate: float = 0
    avg_oos_sharpe: float = 0
    avg_oos_pf: float = 0
    total_combos_tested: int = 0
    duration_sec: float = 0


# ═══════════════════════════════════════════════════════════
#  OPTIMIZER ENGINE
# ═══════════════════════════════════════════════════════════

class WalkForwardOptimizer:
    """
    Walk-Forward Optimization engine.

    Для каждого окна:
    1. Берёт train-часть данных
    2. Перебирает параметры, запускает BacktestEngine на каждой комбинации
    3. Лучшая комбинация тестируется на test-части (OOS)
    4. Результаты OOS агрегируются
    """

    def __init__(self, exchange, config: OptConfig, full_config: dict):
        self.exchange = exchange
        self.opt_config = config
        self.full_config = full_config
        self.result = OptResult()
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self) -> OptResult:
        """Запуск оптимизации. Блокирующий вызов."""
        self.result.status = "running"
        start_time = time.time()

        try:
            return self._run_internal()
        except Exception as e:
            log.error(f"Optimizer error: {e}", exc_info=True)
            self.result.status = "error"
            self.result.error = str(e)
            return self.result
        finally:
            self.result.duration_sec = time.time() - start_time

    def _run_internal(self) -> OptResult:
        cfg = self.opt_config
        result = self.result

        # 1. Загружаем данные
        log.info(f"Optimizer: loading {cfg.kline_limit} klines for {cfg.pair}...")
        result.progress = 0.05

        klines = self.exchange.get_klines(cfg.pair, cfg.timeframe, limit=cfg.kline_limit)
        if not klines or len(klines) < 200:
            result.status = "error"
            result.error = f"Недостаточно данных: {len(klines) if klines else 0}"
            return result

        total = len(klines)
        log.info(f"Optimizer: {total} klines loaded")

        # 2. Генерируем grid параметров
        grid = PARAM_GRID_FAST if cfg.fast_mode else PARAM_GRID
        # Берём только те параметры, которые нужно оптимизировать
        active_grid = {k: v for k, v in grid.items() if k in cfg.optimize_params}

        # Генерируем все комбинации
        param_names = list(active_grid.keys())
        param_values = list(active_grid.values())
        combos = list(itertools.product(*param_values))
        result.total_combos_tested = len(combos) * cfg.n_windows

        log.info(f"Optimizer: {len(combos)} combinations × {cfg.n_windows} windows = "
                 f"{result.total_combos_tested} runs")

        # 3. Walk-forward окна
        window_size = total // cfg.n_windows
        train_size = int(window_size * cfg.train_pct)
        test_size = window_size - train_size

        # Агрегируем лучшие параметры (голосование)
        param_votes = {}

        for w_idx in range(cfg.n_windows):
            if self._cancel:
                result.status = "error"
                result.error = "Отменено"
                return result

            w_start = w_idx * window_size
            train_end = w_start + train_size
            test_end = min(w_start + window_size, total)

            train_klines = klines[w_start:train_end]
            test_klines = klines[w_start:test_end]  # весь диапазон, но симуляция с train_end

            log.info(f"Optimizer window [{w_idx+1}/{cfg.n_windows}]: "
                     f"train {len(train_klines)}, test {test_end - train_end}")

            # Перебор параметров на train
            best_combo = None
            best_score = -999

            for c_idx, combo in enumerate(combos):
                if self._cancel:
                    result.status = "error"
                    result.error = "Отменено"
                    return result

                # Прогресс
                total_steps = len(combos) * cfg.n_windows
                current_step = w_idx * len(combos) + c_idx
                result.progress = 0.10 + 0.80 * current_step / total_steps

                # Создаём config с этими параметрами
                params = dict(zip(param_names, combo))
                score = self._evaluate(train_klines, params, cfg)

                if score > best_score:
                    best_score = score
                    best_combo = params.copy()

            # Тестируем лучшую комбинацию на OOS
            oos_score = self._evaluate(test_klines, best_combo, cfg, start_offset=train_size)

            window_result = {
                "window": w_idx + 1,
                "train_score": round(best_score, 4),
                "test_score": round(oos_score, 4),
                "best_params": best_combo,
                "train_candles": len(train_klines),
                "test_candles": test_end - train_end,
            }
            result.windows.append(window_result)

            # Голосование параметров
            for k, v in best_combo.items():
                key = f"{k}={v}"
                param_votes[key] = param_votes.get(key, 0) + 1

            log.info(f"Window {w_idx+1}: train={best_score:.3f}, OOS={oos_score:.3f}, "
                     f"params={best_combo}")

        # 4. Агрегация — лучшие параметры по голосованию
        result.progress = 0.95

        # Для каждого параметра берём значение, которое побеждало чаще
        final_params = {}
        for param in param_names:
            best_val = None
            best_votes = 0
            for k, votes in param_votes.items():
                if k.startswith(f"{param}="):
                    if votes > best_votes:
                        best_votes = votes
                        val_str = k.split("=", 1)[1]
                        # Пробуем привести к нужному типу
                        try:
                            best_val = int(val_str)
                        except ValueError:
                            try:
                                best_val = float(val_str)
                            except ValueError:
                                best_val = val_str
            if best_val is not None:
                final_params[param] = best_val

        result.best_params = final_params

        # Средние OOS метрики
        oos_scores = [w["test_score"] for w in result.windows]
        result.best_oos_score = round(sum(oos_scores) / len(oos_scores), 4) if oos_scores else 0

        train_scores = [w["train_score"] for w in result.windows]
        result.best_in_sample_score = round(
            sum(train_scores) / len(train_scores), 4) if train_scores else 0

        result.progress = 1.0
        result.status = "done"

        log.info(f"Optimizer done: best_params={final_params}, "
                 f"avg OOS score={result.best_oos_score:.4f}")
        return result

    def _evaluate(self, klines: list, params: dict, cfg: OptConfig,
                  start_offset: int = 0) -> float:
        """
        Запустить быстрый бэктест с данными параметрами.
        Возвращает score по выбранной метрике.
        """
        from core.backtest import BacktestConfig, BacktestEngine

        bt_cfg = BacktestConfig(
            pair=cfg.pair,
            timeframe=cfg.timeframe,
            kline_limit=len(klines),
            initial_balance=cfg.initial_balance,
            leverage=cfg.leverage,
            position_size_pct=cfg.position_size_pct,
            min_score=params.get("min_score", 60),
            sl_mult=params.get("sl_mult", 1.2),
            tp1_mult=params.get("tp1_mult", 1.5),
            tp2_mult=params.get("tp2_mult", 2.5),
            tp3_mult=params.get("tp3_mult", 4.0),
            tp1_close_pct=params.get("tp1_close_pct", 0.15),
            tp2_close_pct=params.get("tp2_close_pct", 0.20),
            trail_atr_mult=params.get("trail_atr_mult", 2.5),
        )

        # Создаём engine с подменёнными klines
        engine = BacktestEngine(self.exchange, bt_cfg, self.full_config)

        # Подменяем загрузку данных — передаём klines напрямую
        result = self._run_with_klines(engine, klines, bt_cfg, start_offset)

        # Выбор метрики
        if cfg.metric == "sharpe":
            return result.sharpe
        elif cfg.metric == "profit_factor":
            return result.profit_factor if result.profit_factor < 90 else 0
        elif cfg.metric == "avg_r":
            return result.avg_r
        else:  # pnl
            return result.total_pnl_pct

    def _run_with_klines(self, engine, klines: list, cfg, start_offset: int = 0):
        """Запустить бэктест с уже загруженными klines (без обращения к бирже)."""
        from core.backtest import BacktestResult
        from core.regime import RegimeDetector
        from data import indicators as ind
        import importlib

        result = BacktestResult()
        result.pair = cfg.pair
        result.timeframe = cfg.timeframe
        result.initial_balance = cfg.initial_balance
        result.klines_count = len(klines)

        if len(klines) < 100:
            result.status = "done"
            return result

        # Загружаем компоненты (кешированные)
        from core.backtest import _StubEngine
        regime_detector = RegimeDetector()
        stub_engine = _StubEngine(self.full_config)

        strategies = {}
        strategy_config = self.full_config.get("strategies", {})
        for name in cfg.strategies:
            strat_cfg = strategy_config.get(name, {})
            try:
                mod = importlib.import_module(f"strategies.{name}")
                cls_name = "".join(w.capitalize() for w in name.split("_")) + "Strategy"
                cls = getattr(mod, cls_name)
                strategies[name] = cls(stub_engine, strat_cfg)
            except Exception:
                pass

        if not strategies:
            result.status = "done"
            return result

        # Симуляция
        warmup = 60
        balance = cfg.initial_balance
        result.equity_curve = [balance]
        position = None
        trades = []

        for i in range(max(warmup, start_offset), len(klines)):
            window = klines[:i + 1]
            current = klines[i]

            # Update position
            if position:
                close_result = engine._update_position(position, current, cfg)
                if close_result:
                    pnl_pct = close_result["pnl_pct"]
                    balance += balance * pnl_pct / 100
                    result.equity_curve.append(balance)
                    trades.append(close_result)
                    position = None

            # New signal
            if position is None and len(window) >= 50:
                regime_info = regime_detector.detect(window)
                regime = regime_info["regime"]
                active = regime_info.get("active_strategies",
                                          regime_detector.get_active_strategies(regime))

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

                if best_signal and best_signal.get("score", 0) >= cfg.min_score:
                    entry = current.close
                    sl = best_signal.get("sl", 0)
                    if entry > 0 and sl > 0:
                        atr = best_signal.get("atr", 0)
                        qty_usd = balance * cfg.position_size_pct / 100 * cfg.leverage
                        position = {
                            "pair": cfg.pair,
                            "side": best_signal["side"],
                            "entry": entry,
                            "qty": qty_usd / entry,
                            "sl": sl,
                            "trail_sl": sl,
                            "initial_sl": sl,
                            "tp1": best_signal.get("tp1", 0),
                            "tp2": best_signal.get("tp2", 0),
                            "tp3": best_signal.get("tp3", 0),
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

        # Close remaining
        if position:
            close_result = engine._force_close(position, klines[-1], "END_OF_DATA")
            balance += balance * close_result["pnl_pct"] / 100
            result.equity_curve.append(balance)
            trades.append(close_result)

        result.trades = trades
        result.compute()
        return result
