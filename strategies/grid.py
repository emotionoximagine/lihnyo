# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Grid Strategy (Full Implementation)
Сетка ордеров для бокового рынка.

Логика:
1. Определяем границы рейнджа (BB bands / support-resistance / VP VAH-VAL)
2. Строим сетку уровней внутри рейнджа
3. При приближении цены к уровню — вход в направлении отскока
4. Быстрые TP (0.3-0.5% от входа), SL за границей рейнджа
5. Работает ТОЛЬКО в режиме RANGING — иначе молчит

Не ставит лимитные ордера (это опасно без контроля).
Вместо этого — определяет что цена на уровне сетки и даёт сигнал.
"""

import logging
from exchanges.base import Kline
from data import indicators as ind

log = logging.getLogger("vortex.strategy.grid")


class GridStrategy:
    """
    Grid — торговля отскоков от уровней сетки в боковике.

    Сигналы:
    - Цена на нижней линии сетки → LONG (отскок вверх)
    - Цена на верхней линии сетки → SHORT (отскок вниз)

    Фильтры:
    - BB width < среднего (подтверждение боковика)
    - RSI не в экстремуме (не перекуплен/перепродан)
    - OBI не сильно в одну сторону (нет давления на пробой)
    - Volume Profile: цена в Value Area (не выход из зоны)
    - Свеча отскочная (тень больше тела)
    """

    def __init__(self, engine, config: dict):
        self.engine = engine
        self.grid_levels = config.get("grid_levels", 10)
        self.grid_spacing_pct = config.get("grid_spacing_pct", 0.5)

    def analyze(self, pair: str, klines: list[Kline], regime_info: dict) -> dict | None:
        """Анализ пары для grid стратегии"""
        regime = regime_info.get("regime", "")

        # Grid работает ТОЛЬКО в ranging
        if regime not in ("ranging",):
            return None

        if len(klines) < 50:
            return None

        price = klines[-1].close
        hi = klines[-1].high
        lo = klines[-1].low

        # ═══════════════════════════════════════════════
        #  1. Определяем границы рейнджа
        # ═══════════════════════════════════════════════

        # Метод 1: Bollinger Bands
        upper_bb, mid_bb, lower_bb = ind.bollinger_bands(klines, 20, 2.0)
        if not upper_bb or not lower_bb:
            return None

        bb_upper = upper_bb[-1]
        bb_lower = lower_bb[-1]
        bb_mid = mid_bb[-1]

        # Метод 2: Volume Profile VAH/VAL
        vp = ind.volume_profile(klines, bins=20)
        vah = vp.get("vah", bb_upper)
        val_ = vp.get("val", bb_lower)
        poc = vp.get("poc", bb_mid)

        # Используем среднее из BB и VP для границ
        range_high = (bb_upper + vah) / 2
        range_low = (bb_lower + val_) / 2
        range_mid = (range_high + range_low) / 2
        range_size = range_high - range_low

        if range_size <= 0 or range_size / range_mid < 0.005:
            return None  # рейндж слишком узкий

        # ═══════════════════════════════════════════════
        #  2. Строим сетку
        # ═══════════════════════════════════════════════

        step = range_size / self.grid_levels
        grid_lines = []
        for i in range(self.grid_levels + 1):
            level_price = range_low + step * i
            grid_lines.append(level_price)

        # Находим ближайший уровень к текущей цене
        closest_level = min(grid_lines, key=lambda g: abs(price - g))
        dist_to_level = abs(price - closest_level) / price * 100
        level_index = grid_lines.index(closest_level)

        # Цена должна быть близко к уровню (< 0.15%)
        if dist_to_level > 0.15:
            return None

        # ═══════════════════════════════════════════════
        #  3. Определяем направление
        # ═══════════════════════════════════════════════

        # Нижняя половина сетки → LONG, верхняя → SHORT
        mid_index = self.grid_levels // 2

        if level_index <= mid_index - 1:
            side = "long"
        elif level_index >= mid_index + 1:
            side = "short"
        else:
            return None  # середина — не торгуем

        # ═══════════════════════════════════════════════
        #  4. Scoring
        # ═══════════════════════════════════════════════

        score = 0
        reasons = []

        # Базовый скор — цена на уровне сетки
        score += 20
        reasons.append(f"Grid level {level_index}/{self.grid_levels}")

        # BB width подтверждает боковик
        bbw = ind.bb_width(klines, 20, 2.0)
        bbw_now = bbw[-1] if bbw else 0
        bbw_avg = sum(bbw[-20:]) / 20 if len(bbw) >= 20 else bbw_now

        if bbw_now < bbw_avg:
            score += 15
            reasons.append("BB narrow (ranging confirmed)")
        elif bbw_now < bbw_avg * 1.2:
            score += 5
            reasons.append("BB moderate")
        else:
            score -= 10  # расширяющийся BB = может пробить

        # RSI
        rsi_vals = ind.rsi(klines, 14)
        rsi_now = rsi_vals[-1] if rsi_vals else 50

        if side == "long":
            if rsi_now < 35:
                score += 15
                reasons.append(f"RSI oversold ({rsi_now:.0f})")
            elif rsi_now < 45:
                score += 10
                reasons.append(f"RSI low ({rsi_now:.0f})")
            elif rsi_now > 65:
                score -= 10  # перекуплен для лонга
        else:
            if rsi_now > 65:
                score += 15
                reasons.append(f"RSI overbought ({rsi_now:.0f})")
            elif rsi_now > 55:
                score += 10
                reasons.append(f"RSI high ({rsi_now:.0f})")
            elif rsi_now < 35:
                score -= 10

        # Stochastic RSI (для точного входа в боковике)
        stoch_k_vals, stoch_d_vals = ind.stoch_rsi(klines, 14, 14, 3)
        if stoch_k_vals:
            stoch_k = stoch_k_vals[-1]
            if side == "long" and stoch_k < 20:
                score += 10
                reasons.append(f"StochRSI oversold ({stoch_k:.0f})")
            elif side == "short" and stoch_k > 80:
                score += 10
                reasons.append(f"StochRSI overbought ({stoch_k:.0f})")

        # OBI — нет сильного давления на пробой
        try:
            obi_data = self.engine.orderbook.get_imbalance(pair)
            obi = obi_data.get("obi", 0)

            if side == "long" and obi > 0.1:
                score += 10
                reasons.append(f"OBI supports long ({obi:.2f})")
            elif side == "short" and obi < -0.1:
                score += 10
                reasons.append(f"OBI supports short ({obi:.2f})")
            elif abs(obi) > 0.35:
                score -= 10
                reasons.append(f"Strong OBI may break range ({obi:.2f})")
        except Exception:
            pass

        # Свеча-отскок (rejection candle)
        candle = klines[-1]
        body = abs(candle.close - candle.open)
        total_range = candle.high - candle.low
        if total_range > 0:
            body_ratio = body / total_range
            if body_ratio < 0.3:  # маленькое тело, большие тени = отскок
                score += 10
                reasons.append("Rejection candle")
            elif body_ratio < 0.5:
                score += 5

        # Volume Profile: цена около POC = зона баланса
        if poc > 0 and abs(price - poc) / poc < 0.01:
            score += 5
            reasons.append("Near POC")

        # Funding rate: нейтральный funding подтверждает боковик
        try:
            funding = self.engine.derivatives.get_funding(pair)
            if abs(funding.get("rate_pct", 0)) < 0.01:
                score += 5
                reasons.append("Funding neutral")
        except Exception:
            pass

        # ═══════════════════════════════════════════════
        #  5. Уровни TP/SL
        # ═══════════════════════════════════════════════

        atr_vals = ind.atr(klines, 14)
        atr_now = atr_vals[-1] if atr_vals else 0

        if score < 60:
            return None

        # Grid TP — маленький, до следующего уровня или до середины рейнджа
        if side == "long":
            sl = range_low - atr_now * 0.5   # за нижней границей
            tp1 = price + step               # следующий уровень
            tp2 = range_mid                  # середина рейнджа
            tp3 = range_high - step * 0.5    # почти верх, но не граница
        else:
            sl = range_high + atr_now * 0.5
            tp1 = price - step
            tp2 = range_mid
            tp3 = range_low + step * 0.5

        return {
            "side": side,
            "entry": price,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp3,
            "score": min(100, score),
            "strategy": "grid",
            "regime": regime,
            "atr": atr_now,
            "reasons": reasons,
        }
