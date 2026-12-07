# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Risk Manager (Full Implementation)
Размер позиции, лимиты, защита депозита, daily loss limit,
drawdown protection, correlation guard, exposure limits
"""

import time
import logging
import threading
from exchanges.base import Exchange

log = logging.getLogger("vortex.risk")


class RiskManager:
    """
    Полное управление рисками.

    - Position sizing: Kelly-inspired или фиксированный %
    - Daily loss limit: стоп торговли если потеряли > X% за день
    - Max drawdown protection: снижаем размер позиции при просадке
    - Max open positions
    - Max exposure per pair
    - Symbol info cache для округления qty
    - Cooldown после серии убытков
    """

    def __init__(self, exchange: Exchange, config: dict):
        self.exchange = exchange
        self.max_positions = config.get("max_positions", 10)
        self.position_size_pct = config.get("position_size_pct", 2.0)
        self.leverage = config.get("leverage", 5)
        self.paper_mode = config.get("paper_mode", True)
        self.paper_balance = config.get("paper_balance", 10000.0)

        # Daily loss limit (% от баланса) и лимит сделок
        self.daily_loss_limit_pct = config.get("daily_loss_limit_pct", 5.0)
        self.max_daily_trades = config.get("max_daily_trades", 30)
        self._daily_pnl = 0.0
        self._daily_trades = 0
        self._daily_reset_ts = time.time()
        self._daily_stopped = False

        # Drawdown scaling: уменьшаем размер при просадке
        self._peak_balance = self.paper_balance
        self._drawdown_scale = 1.0  # 1.0 = normal, 0.5 = half size

        # Cooldown после N убытков подряд
        self.max_consecutive_losses = config.get("max_consec_losses_cooldown", 5)
        self._consec_losses = 0
        self._cooldown_until = 0.0
        self._cooldown_minutes = config.get("cooldown_minutes", 30)

        # Thread safety
        self._lock = threading.Lock()

        # Symbol info cache
        self._symbol_info: dict[str, dict] = {}
        self._symbol_info_ts: dict[str, float] = {}

    def calculate_qty(self, pair: str, price: float, sl_price: float,
                       brain_mult: float = 1.0, vol_percentile: float = 0.5) -> float:
        """
        Рассчитать размер позиции.

        Логика:
        1. Берём доступный баланс
        2. risk_usdt = баланс × position_size_pct%
        3. Применяем drawdown scaling + brain multiplier
        4. qty = risk_usdt / расстояние_до_SL / price
        5. Проверяем что не превышаем 90% баланса
        6. Округляем по правилам биржи

        brain_mult: множитель от AdaptiveBrain (0.5..1.5)
        """
        # Daily stop check
        if self._daily_stopped:
            log.warning("Daily loss limit reached — no new positions")
            return 0.0

        # Cooldown check
        if time.time() < self._cooldown_until:
            remaining = (self._cooldown_until - time.time()) / 60
            log.info(f"Cooldown active: {remaining:.1f} min remaining")
            return 0.0

        # Баланс
        available = self._get_available_balance()
        if available <= 0:
            return 0.0

        # Обновляем peak balance
        if available > self._peak_balance:
            self._peak_balance = available

        # Drawdown scaling
        self._update_drawdown_scale(available)

        # Сколько рискуем в USDT (с учётом drawdown scaling + brain + volatility)
        brain_mult = max(0.5, min(1.5, brain_mult))
        
        # Volatility regime sizing: высокая волатильность -> меньше риск
        # vol_percentile = 0.0 (низкая вола) -> mult = 1.5
        # vol_percentile = 1.0 (высокая вола) -> mult = 0.5
        vol_mult = max(0.5, min(1.5, 1.5 - vol_percentile))
        
        risk_pct = self.position_size_pct * self._drawdown_scale * brain_mult * vol_mult
        risk_usdt = available * (risk_pct / 100.0)

        # Расстояние до SL
        sl_dist = abs(price - sl_price) / price
        if sl_dist < 0.001:
            sl_dist = 0.01  # минимум 1%

        # Размер позиции
        notional = risk_usdt / sl_dist
        qty = notional / price

        # Проверка маржи
        margin_needed = notional / self.leverage
        max_margin = available * 0.9
        if margin_needed > max_margin:
            qty = (max_margin * self.leverage) / price

        # Округляем
        qty = self._round_qty(pair, qty, price)

        return qty

    def can_open(self, current_positions: int) -> bool:
        """Можно ли открыть ещё позицию"""
        with self._lock:
            self._check_daily_reset()
            if self._daily_stopped:
                return False
            if time.time() < self._cooldown_until:
                return False
            return current_positions < self.max_positions

    def set_leverage_for_pair(self, pair: str) -> bool:
        """Установить плечо для пары"""
        try:
            return self.exchange.set_leverage(pair, self.leverage)
        except Exception as e:
            log.error(f"Set leverage failed {pair}: {e}")
            return False

    # ══════════════════════════════════════════════════════════
    #  PORTFOLIO RISK (Institutional Grade)
    # ══════════════════════════════════════════════════════════

    def get_portfolio_delta(self, positions: dict) -> dict:
        """
        Рассчитать чистую дельту портфеля.
        Delta = сумма USDT exposure (лонги +, шорты -).
        Если дельта сильно перекошена — портфель уязвим.

        Returns:
        - net_delta_usdt: чистая экспозиция в USDT
        - gross_exposure: суммарный объём всех позиций (|long| + |short|)
        - delta_ratio: -1..+1 (0 = perfect hedge)
        - long_exposure / short_exposure
        - is_balanced: True если |delta_ratio| < 0.4
        """
        long_exp = 0.0
        short_exp = 0.0

        for pair, pos in positions.items():
            notional = pos.get("qty", 0) * pos.get("entry", 0)
            if pos.get("side") == "long":
                long_exp += notional
            else:
                short_exp += notional

        gross = long_exp + short_exp
        net = long_exp - short_exp
        ratio = net / gross if gross > 0 else 0.0

        return {
            "net_delta_usdt": round(net, 2),
            "long_exposure": round(long_exp, 2),
            "short_exposure": round(short_exp, 2),
            "gross_exposure": round(gross, 2),
            "delta_ratio": round(ratio, 3),
            "is_balanced": abs(ratio) < 0.4,
        }

    def check_correlation_guard(self, positions: dict, new_signal: dict) -> bool:
        """
        Correlation Guard — не открывать позицию, если она сильно
        увеличит перекос портфеля.

        Returns True если безопасно открывать, False если перекос станет опасным.
        """
        delta_info = self.get_portfolio_delta(positions)
        new_side = new_signal.get("side", "long")
        new_entry = new_signal.get("entry", 0)
        # Примерная оценка нового notional
        est_notional = self._get_available_balance() * (self.position_size_pct / 100.0) / 0.01 * 0.5

        if new_side == "long":
            new_net = delta_info["net_delta_usdt"] + est_notional
        else:
            new_net = delta_info["net_delta_usdt"] - est_notional

        new_gross = delta_info["gross_exposure"] + est_notional
        new_ratio = new_net / new_gross if new_gross > 0 else 0.0

        # Разрешить первую сделку (когда портфель пуст, gross_exposure = 0, ratio всегда 1.0)
        if delta_info["gross_exposure"] == 0:
            return True

        # Порог: не допускаем delta_ratio > 0.7 (70% в одну сторону)
        if abs(new_ratio) > 0.7:
            log.warning(
                f"CORRELATION GUARD: blocked {new_signal.get('pair')} {new_side} — "
                f"portfolio delta would reach {new_ratio:.2f} (limit 0.7)"
            )
            return False

        return True

    def suggest_hedge(self, positions: dict) -> dict | None:
        """
        Если портфель перекошен (delta_ratio > 0.5), предложить
        хеджирующую позицию.

        Returns dict с рекомендацией или None если портфель сбалансирован.
        """
        delta = self.get_portfolio_delta(positions)
        ratio = delta["delta_ratio"]

        if abs(ratio) < 0.5:
            return None  # Портфель в норме

        if ratio > 0:
            # Слишком много лонгов → нужен шорт для хеджа
            hedge_side = "short"
            hedge_size_usdt = delta["net_delta_usdt"] * 0.5  # Хеджируем 50% дельты
        else:
            hedge_side = "long"
            hedge_size_usdt = abs(delta["net_delta_usdt"]) * 0.5

        return {
            "action": "hedge",
            "side": hedge_side,
            "recommended_pair": "BTCUSDT",  # BTC — самый ликвидный инструмент для хеджа
            "size_usdt": round(hedge_size_usdt, 2),
            "reason": f"Portfolio delta={ratio:.2f}, need {hedge_side} hedge",
            "current_delta": delta,
        }


    # ══════════════════════════════════════════════════════════
    #  TRADE RESULT TRACKING
    # ══════════════════════════════════════════════════════════

    def on_trade_closed(self, pnl_pct: float) -> None:
        """
        Вызывается после закрытия сделки.
        Обновляет daily PnL, cooldown, drawdown.
        """
        with self._lock:
            # Daily PnL
            self._check_daily_reset()
            self._daily_pnl += pnl_pct
            self._daily_trades += 1

            if self._daily_pnl <= -self.daily_loss_limit_pct:
                self._daily_stopped = True
                log.warning(f"DAILY LOSS LIMIT: {self._daily_pnl:.2f}% — stopping for today")
                
            if self._daily_trades >= self.max_daily_trades:
                self._daily_stopped = True
                log.warning(f"MAX DAILY TRADES: {self._daily_trades} reached — stopping for today (overtrading protection)")

            # Consecutive losses (breakeven = не считается ни выигрышем ни проигрышем)
            if pnl_pct < -0.1:  # реальный убыток, не просто breakeven
                self._consec_losses += 1
                if self._consec_losses >= self.max_consecutive_losses:
                    self._cooldown_until = time.time() + self._cooldown_minutes * 60
                    self._consec_losses = 0
                    log.warning(f"COOLDOWN: {self.max_consecutive_losses} consecutive losses — "
                                f"pausing {self._cooldown_minutes} min")
            elif pnl_pct > 0.1:  # реальный выигрыш
                self._consec_losses = 0
            # Breakeven (-0.1..+0.1) не сбрасывает счётчик

    def _check_daily_reset(self) -> None:
        """Сбросить daily PnL если новый день (UTC)"""
        now = time.time()
        # Сбрасываем каждые 24 часа
        if now - self._daily_reset_ts > 86400:
            self._daily_pnl = 0.0
            self._daily_trades = 0
            self._daily_stopped = False
            self._daily_reset_ts = now
            log.info("Daily PnL/trades counter reset")

    def _update_drawdown_scale(self, balance: float) -> None:
        """
        Уменьшаем размер позиции при просадке.
        0-5% DD = normal (1.0)
        5-10% DD = 0.7
        10-15% DD = 0.5
        15%+ DD = 0.3
        """
        if self._peak_balance <= 0:
            self._drawdown_scale = 1.0
            return

        dd_pct = (self._peak_balance - balance) / self._peak_balance * 100

        if dd_pct < 5:
            self._drawdown_scale = 1.0
        elif dd_pct < 10:
            self._drawdown_scale = 0.7
        elif dd_pct < 15:
            self._drawdown_scale = 0.5
        else:
            self._drawdown_scale = 0.3

        if self._drawdown_scale < 1.0:
            log.info(f"Drawdown scaling: {dd_pct:.1f}% DD -> "
                     f"size multiplier = {self._drawdown_scale}")

    # ══════════════════════════════════════════════════════════
    #  HELPERS
    # ══════════════════════════════════════════════════════════

    def _get_available_balance(self) -> float:
        """Получить доступный баланс"""
        try:
            balance = self.exchange.get_balance()
            return balance.available
        except Exception as e:
            if self.paper_mode:
                return self.paper_balance
            log.error(f"Cannot get balance for position sizing: {e}")
            return 0.0

    def _round_qty(self, pair: str, qty: float, price: float) -> float:
        """Округлить qty по правилам биржи"""
        info = self._get_symbol_info(pair)
        precision = info.get("qty_precision", 3)
        min_qty = info.get("min_qty", 0.001)
        min_notional = info.get("min_notional", 5.0)

        qty = round(qty, precision)

        if qty < min_qty:
            return 0.0

        # Проверка минимального notional
        if qty * price < min_notional:
            return 0.0

        return qty

    def _get_symbol_info(self, pair: str) -> dict:
        """Получить инфо о символе с кэшированием"""
        now = time.time()
        if pair in self._symbol_info and now - self._symbol_info_ts.get(pair, 0) < 3600:
            return self._symbol_info[pair]

        try:
            info = self.exchange.get_symbol_info(pair)
            self._symbol_info[pair] = info
            self._symbol_info_ts[pair] = now
            return info
        except Exception:
            return {"qty_precision": 3, "min_qty": 0.001, "min_notional": 5.0}

    def get_risk_status(self) -> dict:
        """Статус risk manager"""
        with self._lock:
            return {
                "daily_pnl": round(self._daily_pnl, 2),
                "daily_limit": self.daily_loss_limit_pct,
                "daily_stopped": self._daily_stopped,
                "drawdown_scale": self._drawdown_scale,
                "peak_balance": round(self._peak_balance, 2),
                "consec_losses": self._consec_losses,
                "cooldown_active": time.time() < self._cooldown_until,
                "cooldown_remaining_min": max(0, round(
                    (self._cooldown_until - time.time()) / 60, 1)),
            }

