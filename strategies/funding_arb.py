# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Funding Rate Arbitrage Strategy (Full Implementation)
Собираем funding rate при экстремальных значениях.

Расширенная логика:
- Funding rate extreme + history (устойчивый тренд)
- Long/Short ratio crowded → усиление сигнала
- Taker volume shift → подтверждение разворота
- Countdown timing → лучше входить ближе к settlement
- RSI/OBI confirmation → направление совпадает
- Annualized APY калькулятор
- Anti-trap: проверка что funding не только что развернулся
"""

import logging
from exchanges.base import Kline
from data import indicators as ind

log = logging.getLogger("vortex.strategy.funding_arb")


class FundingArbStrategy:
    """
    Funding Arbitrage — зарабатываем на экстремальном funding rate.

    Когда funding > threshold (лонги платят шортам):
    → SHORT (собираем funding + цена вероятно пойдёт вниз)

    Когда funding < -threshold (шорты платят лонгам):
    → LONG (собираем funding + цена вероятно пойдёт вверх)

    Лучшее время входа: 1-3 часа до settlement (0/8/16 UTC)
    """

    def __init__(self, engine, config: dict):
        self.engine = engine
        self.min_funding = config.get("min_funding_rate", 0.04)  # чуть ниже порог
        self.extreme_funding = config.get("extreme_funding_rate", 0.1)

    def analyze(self, pair: str, klines: list[Kline], regime_info: dict) -> dict | None:
        if len(klines) < 30:
            return None

        # ═══════════════════════════════════════════════
        #  FUNDING DATA
        # ═══════════════════════════════════════════════

        funding_data = self.engine.derivatives.get_funding(pair)
        rate_pct = funding_data.get("rate_pct", 0)
        signal = funding_data.get("signal", "neutral")
        countdown_h = funding_data.get("countdown_h", 99)
        avg_8h = funding_data.get("avg_8h", 0)
        trend = funding_data.get("trend", "stable")
        consec_pos = funding_data.get("consecutive_positive", 0)
        consec_neg = funding_data.get("consecutive_negative", 0)
        annualized = funding_data.get("annualized", 0)

        if signal == "neutral":
            return None

        abs_rate = abs(rate_pct)
        if abs_rate < self.min_funding:
            return None

        price = klines[-1].close
        atr_vals = ind.atr(klines, 14)
        rsi_vals = ind.rsi(klines, 14)
        atr_now = atr_vals[-1]
        rsi_now = rsi_vals[-1]

        # ═══════════════════════════════════════════════
        #  DERIVATIVES
        # ═══════════════════════════════════════════════

        obi_data = self.engine.orderbook.get_imbalance(pair)
        obi = obi_data.get("obi", 0)

        try:
            lsr = self.engine.derivatives.get_long_short_ratio(pair)
            lsr_signal = lsr.get("signal", "balanced")
            lsr_contrarian = lsr.get("contrarian")
            lsr_ratio = lsr.get("ratio", 1.0)
        except Exception:
            lsr_signal = "balanced"
            lsr_contrarian = None
            lsr_ratio = 1.0

        try:
            taker = self.engine.derivatives.get_taker_volume(pair)
            taker_pressure = taker.get("pressure", "neutral")
        except Exception:
            taker_pressure = "neutral"

        oi_data = self.engine.derivatives.get_oi(pair)
        oi_signal = oi_data.get("oi_signal", "flat")

        # Candle patterns
        bb_upper, bb_mid, bb_lower = ind.bollinger_bands(klines, 20, 2.0)
        bb_mid_val = bb_mid[-1] if bb_mid else price

        # ═══════════════════════════════════════════════
        #  EXTREME LONG FUNDING → SHORT
        # ═══════════════════════════════════════════════

        if rate_pct > 0 and signal in ("extreme_long", "high_long"):
            score = 0
            reasons = []

            # Base: funding level
            if abs_rate >= self.extreme_funding:
                score += 30
                reasons.append(f"Extreme funding +{rate_pct:.3f}%")
            elif abs_rate >= self.min_funding:
                score += 20
                reasons.append(f"High funding +{rate_pct:.3f}%")

            # Funding trend: если устойчиво растёт — ещё лучше
            if trend == "increasing":
                score += 10
                reasons.append("Funding trend increasing")

            # Consecutive positive = устойчивый перекос
            if consec_pos >= 5:
                score += 10
                reasons.append(f"Funding positive {consec_pos}x in a row")
            elif consec_pos >= 3:
                score += 5

            # Annualized APY
            if abs(annualized) > 100:
                score += 10
                reasons.append(f"APY={annualized:.0f}%")
            elif abs(annualized) > 50:
                score += 5
                reasons.append(f"APY={annualized:.0f}%")

            # Countdown: ближе к settlement = лучше
            if countdown_h <= 2:
                score += 10
                reasons.append(f"Settlement in {countdown_h}h (optimal)")
            elif countdown_h <= 4:
                score += 5
                reasons.append(f"Settlement in {countdown_h}h")

            # L/S ratio crowded long → усиление (все в лонгах, squeeze вниз)
            if lsr_signal in ("crowded_long", "leaning_long"):
                score += 12
                reasons.append(f"L/S crowded long ({lsr_ratio:.2f})")

            # RSI overbought
            if rsi_now > 70:
                score += 12
                reasons.append(f"RSI overbought={rsi_now:.0f}")
            elif rsi_now > 60:
                score += 6
                reasons.append(f"RSI high={rsi_now:.0f}")

            # OBI bearish
            if obi < -0.1:
                score += 8
                reasons.append(f"OBI bearish={obi:.2f}")

            # Taker sell
            if taker_pressure == "sell_pressure":
                score += 8
                reasons.append("Taker sell pressure")

            # OI rising = рынок перенагружен → будет разрядка
            if oi_signal in ("rising", "spike_up"):
                score += 5
                reasons.append("OI high (overloaded)")

            # Anti-trap: если funding ТОЛЬКО ЧТО стал позитивным (1 период)
            # и раньше был отрицательным — это может быть ловушка
            if consec_pos <= 1 and trend == "decreasing":
                score -= 15
                reasons.append("TRAP RISK: fresh funding flip")

            if score >= 55:
                return self._build_signal("short", price, atr_now, bb_mid_val,
                                          score, reasons, regime_info)

        # ═══════════════════════════════════════════════
        #  EXTREME SHORT FUNDING → LONG
        # ═══════════════════════════════════════════════

        if rate_pct < 0 and signal in ("extreme_short", "high_short"):
            score = 0
            reasons = []

            if abs_rate >= self.extreme_funding:
                score += 30
                reasons.append(f"Extreme funding {rate_pct:.3f}%")
            elif abs_rate >= self.min_funding:
                score += 20
                reasons.append(f"High funding {rate_pct:.3f}%")

            if trend == "decreasing":
                score += 10
                reasons.append("Funding trend decreasing")

            if consec_neg >= 5:
                score += 10
                reasons.append(f"Funding negative {consec_neg}x in a row")
            elif consec_neg >= 3:
                score += 5

            if abs(annualized) > 100:
                score += 10
                reasons.append(f"APY={abs(annualized):.0f}%")
            elif abs(annualized) > 50:
                score += 5

            if countdown_h <= 2:
                score += 10
                reasons.append(f"Settlement in {countdown_h}h (optimal)")
            elif countdown_h <= 4:
                score += 5

            if lsr_signal in ("crowded_short", "leaning_short"):
                score += 12
                reasons.append(f"L/S crowded short ({lsr_ratio:.2f})")

            if rsi_now < 30:
                score += 12
                reasons.append(f"RSI oversold={rsi_now:.0f}")
            elif rsi_now < 40:
                score += 6

            if obi > 0.1:
                score += 8
                reasons.append(f"OBI bullish={obi:.2f}")

            if taker_pressure == "buy_pressure":
                score += 8
                reasons.append("Taker buy pressure")

            if oi_signal in ("rising", "spike_up"):
                score += 5
                reasons.append("OI high (overloaded)")

            if consec_neg <= 1 and trend == "increasing":
                score -= 15
                reasons.append("TRAP RISK: fresh funding flip")

            if score >= 55:
                return self._build_signal("long", price, atr_now, bb_mid_val,
                                          score, reasons, regime_info)

        return None

    def _build_signal(self, side: str, price: float, atr_val: float,
                      bb_mid: float, score: int, reasons: list,
                      regime_info: dict) -> dict:
        """
        Funding arb: широкий SL (позиция может держаться несколько sessions),
        TP ориентирован на возврат к BB середине.
        """
        # Цель — возврат к среднему (funding extreme = перекос = откат)
        if side == "long":
            sl = price - atr_val * 2.0
            tp1 = price + atr_val * 1.5
            tp2 = price + atr_val * 2.5
            tp3 = price + atr_val * 4.0
            # BB mid как альтернативный TP2 (только если между tp1 и tp3)
            if bb_mid > tp1 and bb_mid < tp3:
                tp2 = bb_mid
        else:
            sl = price + atr_val * 2.0
            tp1 = price - atr_val * 1.5
            tp2 = price - atr_val * 2.5
            tp3 = price - atr_val * 4.0
            if bb_mid < tp1 and bb_mid > tp3:
                tp2 = bb_mid

        return {
            "side": side,
            "entry": price,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp3,
            "score": min(100, score),
            "strategy": "funding_arb",
            "regime": regime_info.get("regime", "unknown"),
            "atr": atr_val,
            "reasons": reasons,
        }
