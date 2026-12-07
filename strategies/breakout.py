# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Breakout Strategy (Full Implementation)
Пробой уровней после сжатия с многофакторным подтверждением.

Факторы:
- Squeeze: BB width + Keltner squeeze → готовность к пробою
- Breakout: пробой BB / Support-Resistance / Liquidity zone
- Volume: spike подтверждает реальный пробой
- Smart Money: BOS/CHoCH, FVG как цели, OB как поддержка
- OI rising = новые позиции = реальный пробой (не фейк)
- Liquidation cascade = ускорение движения
- False breakout filter: OI falling + weak close = ловушка
"""

import logging
from exchanges.base import Kline
from data import indicators as ind

log = logging.getLogger("vortex.strategy.breakout")


class BreakoutStrategy:
    """
    Breakout — вход на пробое после сжатия / консолидации.

    Ключевое отличие от фейков:
    - Реальный пробой: OI растёт, volume spike, BOS подтверждён
    - Фейк: OI падает, слабый close, wick rejection
    """

    def __init__(self, engine, config: dict):
        self.engine = engine
        self.squeeze_bb_width = config.get("squeeze_bb_width", 0.03)
        self.volume_confirm = config.get("volume_confirm_mult", 2.0)

    def analyze(self, pair: str, klines: list[Kline], regime_info: dict) -> dict | None:
        if len(klines) < 50:
            return None

        price = klines[-1].close
        current = klines[-1]
        prev_close = klines[-2].close

        # ═══════════════════════════════════════════════
        #  INDICATORS
        # ═══════════════════════════════════════════════

        upper, middle, lower = ind.bollinger_bands(klines, 20, 2.0)
        bbw = ind.bb_width(klines, 20, 2.0)
        atr_vals = ind.atr(klines, 14)
        vol_ratio = ind.volume_ratio(klines, 20)
        adx_vals = ind.adx(klines, 14)
        rsi_vals = ind.rsi(klines, 14)

        atr_now = atr_vals[-1]
        vol_r = vol_ratio[-1]
        adx_now = adx_vals[-1]
        rsi_now = rsi_vals[-1]

        # Squeeze detection
        recent_bbw = bbw[-10:] if len(bbw) >= 10 else bbw
        was_squeeze = any(w < self.squeeze_bb_width for w in recent_bbw[:-1])
        current_expanding = bbw[-1] > bbw[-2] if len(bbw) >= 2 else False

        # Squeeze Momentum (BB inside Keltner)
        sq_on, sq_mom = ind.squeeze_momentum(klines)
        is_squeeze_release = False
        if sq_on:
            is_squeeze_release = not sq_on[-1] and was_squeeze

        # Support/Resistance levels
        sr_data = ind.support_resistance(klines, lookback=50)
        nearest_resistance = None
        nearest_support = None
        if isinstance(sr_data, dict):
            for lvl_price in sr_data.get("resistance", []):
                if lvl_price > price and (nearest_resistance is None or lvl_price < nearest_resistance):
                    nearest_resistance = lvl_price
            for lvl_price in sr_data.get("support", []):
                if lvl_price < price and (nearest_support is None or lvl_price > nearest_support):
                    nearest_support = lvl_price

        # Smart Money: BOS/CHoCH
        bos_choch = ind.detect_bos_choch(klines, lookback=20)
        recent_bos_bull = False
        recent_bos_bear = False
        recent_choch_bull = False
        recent_choch_bear = False
        if bos_choch:
            for event in bos_choch[-3:]:
                etype = event.get("type", "")
                edir = event.get("direction", "")
                if etype == "BOS" and edir == "bullish":
                    recent_bos_bull = True
                elif etype == "BOS" and edir == "bearish":
                    recent_bos_bear = True
                elif etype == "CHoCH" and edir == "bullish":
                    recent_choch_bull = True
                elif etype == "CHoCH" and edir == "bearish":
                    recent_choch_bear = True

        # FVG as target zones
        fvg_list = ind.find_fair_value_gaps(klines)
        bullish_fvg_above = False
        bearish_fvg_below = False
        if fvg_list:
            for fvg in fvg_list[-5:]:
                fvg_mid = fvg.get("mid", 0)
                if fvg.get("type") == "bullish" and fvg_mid > price:
                    bullish_fvg_above = True
                elif fvg.get("type") == "bearish" and fvg_mid < price:
                    bearish_fvg_below = True

        # Structure
        structure = ind.higher_highs_lower_lows(klines, 5)
        struct_type = structure.get("structure", "unknown")

        # Cumulative delta
        cum_delta = ind.cumulative_delta(klines)
        delta_rising = False
        delta_falling = False
        if len(cum_delta) >= 5:
            delta_rising = cum_delta[-1] > cum_delta[-5]
            delta_falling = cum_delta[-1] < cum_delta[-5]

        # ═══════════════════════════════════════════════
        #  DERIVATIVES
        # ═══════════════════════════════════════════════

        obi_data = self.engine.orderbook.get_imbalance(pair)
        obi = obi_data.get("obi", 0)

        oi_data = self.engine.derivatives.get_oi(pair)
        oi_signal = oi_data.get("oi_signal", "flat")
        oi_change_1h = oi_data.get("change_1h_pct", 0)

        liq_data = self.engine.derivatives.get_liquidations(pair)
        liq_cascade = liq_data.get("cascade_risk", False)
        liq_dominant = liq_data.get("dominant_side", "balanced")

        try:
            taker = self.engine.derivatives.get_taker_volume(pair)
            taker_pressure = taker.get("pressure", "neutral")
            taker_intensity = taker.get("intensity", "weak")
        except Exception:
            taker_pressure = "neutral"
            taker_intensity = "weak"

        try:
            lsr = self.engine.derivatives.get_long_short_ratio(pair)
            lsr_signal = lsr.get("signal", "balanced")
        except Exception:
            lsr_signal = "balanced"

        # Candle analysis for false breakout detection
        body = abs(current.close - current.open)
        candle_range = current.high - current.low
        body_ratio = body / candle_range if candle_range > 0 else 0

        # ═══════════════════════════════════════════════
        #  FALSE BREAKOUT FILTER
        # ═══════════════════════════════════════════════

        false_breakout_risk = 0
        if oi_signal in ("falling", "spike_down"):
            false_breakout_risk += 2  # OI падает = не реальный пробой
        if vol_r < 1.0:
            false_breakout_risk += 1  # нет объёма
        if body_ratio < 0.3:
            false_breakout_risk += 1  # слабое тело (wick rejection)

        # ═══════════════════════════════════════════════
        #  LONG BREAKOUT
        # ═══════════════════════════════════════════════

        long_score = 0
        long_reasons = []

        # BB upper breakout
        if price > upper[-1] and prev_close <= upper[-2]:
            long_score += 20
            long_reasons.append("BB upper breakout")
        elif price > upper[-1]:
            long_score += 12
            long_reasons.append("Above BB upper")

        # S/R breakout
        if nearest_resistance and price > nearest_resistance:
            long_score += 10
            long_reasons.append("Resistance broken")

        # Squeeze → breakout
        if was_squeeze and current_expanding:
            long_score += 18
            long_reasons.append("Squeeze breakout")
        if is_squeeze_release:
            long_score += 8
            long_reasons.append("Keltner squeeze release")

        # Volume confirms
        if vol_r > self.volume_confirm:
            long_score += 12
            long_reasons.append(f"Vol={vol_r:.1f}x")
        elif vol_r > 1.3:
            long_score += 6

        # OI rising = real breakout
        if oi_signal in ("rising", "spike_up"):
            long_score += 12
            long_reasons.append(f"OI {oi_signal} (real)")
        elif oi_change_1h > 2:
            long_score += 6
            long_reasons.append(f"OI +{oi_change_1h:.1f}%")

        # OBI bullish
        if obi > 0.25:
            long_score += 10
            long_reasons.append(f"OBI={obi:.2f}")
        elif obi > 0.1:
            long_score += 5

        # Taker buy pressure
        if taker_pressure == "buy_pressure":
            pts = 10 if taker_intensity == "strong" else 6
            long_score += pts
            long_reasons.append(f"Taker buy ({taker_intensity})")

        # Delta rising
        if delta_rising:
            long_score += 6
            long_reasons.append("Delta rising")

        # Short liquidations = cascade up
        if liq_dominant == "short":
            long_score += 8
            long_reasons.append("Short liquidations")
        if liq_cascade and liq_data.get("cascade_direction") == "up":
            long_score += 10
            long_reasons.append("Liquidation cascade UP")

        # BOS/CHoCH confirms
        if recent_bos_bull:
            long_score += 10
            long_reasons.append("Bullish BOS")
        if recent_choch_bull:
            long_score += 8
            long_reasons.append("Bullish CHoCH")

        # Structure
        if struct_type == "bullish":
            long_score += 6
            long_reasons.append("HH/HL structure")

        # ADX rising
        if adx_now > 20 and len(adx_vals) >= 3 and adx_now > adx_vals[-3]:
            long_score += 6
            long_reasons.append(f"ADX rising ({adx_now:.0f})")

        # Strong body (conviction)
        if body_ratio > 0.7 and current.close > current.open:
            long_score += 6
            long_reasons.append("Strong bull body")

        # Crowded short = fuel for squeeze up
        if lsr_signal == "crowded_short":
            long_score += 8
            long_reasons.append("Crowded short (fuel)")

        # False breakout penalty
        long_score -= false_breakout_risk * 5
        if false_breakout_risk >= 3:
            long_reasons.append(f"FALSE BREAKOUT RISK ({false_breakout_risk})")

        # ═══════════════════════════════════════════════
        #  SHORT BREAKOUT
        # ═══════════════════════════════════════════════

        short_score = 0
        short_reasons = []

        if price < lower[-1] and prev_close >= lower[-2]:
            short_score += 20
            short_reasons.append("BB lower breakout")
        elif price < lower[-1]:
            short_score += 12
            short_reasons.append("Below BB lower")

        if nearest_support and price < nearest_support:
            short_score += 10
            short_reasons.append("Support broken")

        if was_squeeze and current_expanding:
            short_score += 18
            short_reasons.append("Squeeze breakout")
        if is_squeeze_release:
            short_score += 8
            short_reasons.append("Keltner squeeze release")

        if vol_r > self.volume_confirm:
            short_score += 12
            short_reasons.append(f"Vol={vol_r:.1f}x")
        elif vol_r > 1.3:
            short_score += 6

        if oi_signal in ("rising", "spike_up"):
            short_score += 12
            short_reasons.append(f"OI {oi_signal} (real)")
        elif oi_change_1h > 2:
            short_score += 6

        if obi < -0.25:
            short_score += 10
            short_reasons.append(f"OBI={obi:.2f}")
        elif obi < -0.1:
            short_score += 5

        if taker_pressure == "sell_pressure":
            pts = 10 if taker_intensity == "strong" else 6
            short_score += pts
            short_reasons.append(f"Taker sell ({taker_intensity})")

        if delta_falling:
            short_score += 6
            short_reasons.append("Delta falling")

        if liq_dominant == "long":
            short_score += 8
            short_reasons.append("Long liquidations")
        if liq_cascade and liq_data.get("cascade_direction") == "down":
            short_score += 10
            short_reasons.append("Liquidation cascade DOWN")

        if recent_bos_bear:
            short_score += 10
            short_reasons.append("Bearish BOS")
        if recent_choch_bear:
            short_score += 8
            short_reasons.append("Bearish CHoCH")

        if struct_type == "bearish":
            short_score += 6
            short_reasons.append("LH/LL structure")

        if adx_now > 20 and len(adx_vals) >= 3 and adx_now > adx_vals[-3]:
            short_score += 6
            short_reasons.append(f"ADX rising ({adx_now:.0f})")

        if body_ratio > 0.7 and current.close < current.open:
            short_score += 6
            short_reasons.append("Strong bear body")

        if lsr_signal == "crowded_long":
            short_score += 8
            short_reasons.append("Crowded long (fuel)")

        short_score -= false_breakout_risk * 5
        if false_breakout_risk >= 3:
            short_reasons.append(f"FALSE BREAKOUT RISK ({false_breakout_risk})")

        # ═══════════════════════════════════════════════
        #  SELECT
        # ═══════════════════════════════════════════════

        if long_score >= short_score and long_score >= 60:
            return self._build_signal("long", price, atr_now, long_score,
                                      long_reasons, regime_info)

        if short_score > long_score and short_score >= 60:
            return self._build_signal("short", price, atr_now, short_score,
                                      short_reasons, regime_info)

        return None

    def _build_signal(self, side: str, price: float, atr_val: float,
                      score: int, reasons: list, regime_info: dict) -> dict:
        """Breakout: широкие TP (пробой = сильное движение), тесный SL"""
        if side == "long":
            sl = price - atr_val * 1.0    # тесный SL — пробой должен держаться
            tp1 = price + atr_val * 2.0
            tp2 = price + atr_val * 3.5
            tp3 = price + atr_val * 5.0
        else:
            sl = price + atr_val * 1.0
            tp1 = price - atr_val * 2.0
            tp2 = price - atr_val * 3.5
            tp3 = price - atr_val * 5.0

        return {
            "side": side,
            "entry": price,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp3,
            "score": min(100, score),
            "strategy": "breakout",
            "regime": regime_info.get("regime", "unknown"),
            "atr": atr_val,
            "reasons": reasons,
        }
