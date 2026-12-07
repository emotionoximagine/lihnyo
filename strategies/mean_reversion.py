# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Mean Reversion Strategy (Full Implementation)
Зарабатываем на откатах к среднему в боковике.

Мульти-факторный анализ:
- BB extremes + Keltner Channel
- RSI / StochRSI oversold/overbought
- Volume Profile (цена у VAH/VAL → отскок к POC)
- Smart Money: Order Blocks, Fair Value Gaps
- Divergence: RSI/MACD vs Price
- Order Flow: OBI разворот, taker volume shift
- Derivatives: funding extreme (контртренд), L/S crowded
- Candle patterns: hammer, shooting star, engulfing
"""

import logging
from exchanges.base import Kline
from data import indicators as ind

log = logging.getLogger("vortex.strategy.mean_reversion")


class MeanReversionStrategy:
    """
    Mean Reversion — вход на экстремумах с подтверждением разворота.

    Лучше всего работает в RANGING и VOLATILE (extreme_volatile) режимах.
    """

    def __init__(self, engine, config: dict):
        self.engine = engine
        self.bb_period = config.get("bb_period", 20)
        self.bb_std = config.get("bb_std", 2.0)
        self.rsi_oversold = config.get("rsi_oversold", 30)
        self.rsi_overbought = config.get("rsi_overbought", 70)

    def analyze(self, pair: str, klines: list[Kline], regime_info: dict) -> dict | None:
        if len(klines) < 50:
            return None

        price = klines[-1].close
        current = klines[-1]

        # ═══════════════════════════════════════════════
        #  INDICATORS
        # ═══════════════════════════════════════════════

        upper, middle, lower = ind.bollinger_bands(klines, self.bb_period, self.bb_std)
        if not upper or not lower:
            return None

        rsi_vals = ind.rsi(klines, 14)
        atr_vals = ind.atr(klines, 14)
        vol_ratio = ind.volume_ratio(klines, 20)

        rsi_now = rsi_vals[-1]
        atr_now = atr_vals[-1]
        vol_r = vol_ratio[-1]
        bb_upper = upper[-1]
        bb_lower = lower[-1]
        bb_mid = middle[-1]

        # Stochastic RSI
        stoch_k_vals, stoch_d_vals = ind.stoch_rsi(klines, 14, 14, 3)
        stoch_k = stoch_k_vals[-1] if stoch_k_vals else 50
        stoch_d = stoch_d_vals[-1] if stoch_d_vals else 50
        stoch_cross_up = False
        stoch_cross_down = False
        if len(stoch_k_vals) >= 2 and len(stoch_d_vals) >= 2:
            stoch_cross_up = stoch_k_vals[-1] > stoch_d_vals[-1] and stoch_k_vals[-2] <= stoch_d_vals[-2]
            stoch_cross_down = stoch_k_vals[-1] < stoch_d_vals[-1] and stoch_k_vals[-2] >= stoch_d_vals[-2]

        # MACD
        macd_line, sig_line, histogram = ind.macd(klines)
        macd_cross_up = False
        macd_cross_down = False
        if len(histogram) >= 2:
            macd_cross_up = histogram[-1] > 0 and histogram[-2] <= 0
            macd_cross_down = histogram[-1] < 0 and histogram[-2] >= 0

        # CCI
        cci_vals = ind.cci(klines, 20)
        cci_now = cci_vals[-1] if cci_vals else 0

        # Volume Profile
        vp = ind.volume_profile(klines, bins=20)
        poc = vp.get("poc", bb_mid)
        vah = vp.get("vah", bb_upper)
        val_ = vp.get("val", bb_lower)

        # Smart Money: Order Blocks
        order_blocks = ind.find_order_blocks(klines, lookback=30)
        bullish_ob_near = False
        bearish_ob_near = False
        if order_blocks:
            for ob in order_blocks[-5:]:
                ob_mid = (ob.get("high", 0) + ob.get("low", 0)) / 2
                dist_pct = abs(price - ob_mid) / price * 100
                if dist_pct < 0.5:  # в пределах 0.5%
                    if ob.get("type") == "bullish":
                        bullish_ob_near = True
                    elif ob.get("type") == "bearish":
                        bearish_ob_near = True

        # Smart Money: Fair Value Gaps
        fvg_list = ind.find_fair_value_gaps(klines)
        bullish_fvg_near = False
        bearish_fvg_near = False
        if fvg_list:
            for fvg in fvg_list[-5:]:
                fvg_mid = fvg.get("mid", 0)
                dist_pct = abs(price - fvg_mid) / price * 100 if price > 0 else 100
                if dist_pct < 0.3:
                    if fvg.get("type") == "bullish":
                        bullish_fvg_near = True
                    elif fvg.get("type") == "bearish":
                        bearish_fvg_near = True

        # Divergence
        divs = ind.detect_divergence(klines, rsi_vals, lookback=10)
        has_bull_div = any(d.get("type") == "bullish" for d in divs) if divs else False
        has_bear_div = any(d.get("type") == "bearish" for d in divs) if divs else False

        # Candle patterns
        patterns = ind.candle_patterns(klines)
        last_pattern = patterns[-1] if patterns else {}

        # ═══════════════════════════════════════════════
        #  DERIVATIVES
        # ═══════════════════════════════════════════════

        obi_data = self.engine.orderbook.get_imbalance(pair)
        obi = obi_data.get("obi", 0)
        obi_trend = obi_data.get("trend", "stable")

        funding_data = self.engine.derivatives.get_funding(pair)
        funding_signal = funding_data.get("signal", "neutral")

        try:
            lsr = self.engine.derivatives.get_long_short_ratio(pair)
            lsr_contrarian = lsr.get("contrarian")
        except Exception:
            lsr_contrarian = None

        try:
            taker = self.engine.derivatives.get_taker_volume(pair)
            taker_pressure = taker.get("pressure", "neutral")
        except Exception:
            taker_pressure = "neutral"

        # Candle analysis
        body = abs(current.close - current.open)
        lower_wick = min(current.open, current.close) - current.low
        upper_wick = current.high - max(current.open, current.close)
        candle_range = current.high - current.low

        # ═══════════════════════════════════════════════
        #  LONG: цена у нижнего экстремума
        # ═══════════════════════════════════════════════

        long_score = 0
        long_reasons = []

        # BB position
        bb_range = bb_upper - bb_lower
        bb_dist_low = (price - bb_lower) / bb_range if bb_range > 0 else 0.5

        if bb_dist_low < 0.05:
            long_score += 20
            long_reasons.append(f"BB lower pierce ({bb_dist_low:.2f})")
        elif bb_dist_low < 0.15:
            long_score += 15
            long_reasons.append(f"BB lower zone ({bb_dist_low:.2f})")

        # VP: цена у VAL → отскок к POC
        if val_ > 0 and price < val_ * 1.003:
            long_score += 12
            long_reasons.append("At VP VAL")

        # RSI oversold
        if rsi_now < self.rsi_oversold:
            long_score += 15
            long_reasons.append(f"RSI oversold={rsi_now:.0f}")
        elif rsi_now < 40:
            long_score += 8

        # StochRSI oversold + cross
        if stoch_k < 20:
            long_score += 10
            long_reasons.append(f"StochRSI={stoch_k:.0f}")
        if stoch_cross_up and stoch_k < 30:
            long_score += 8
            long_reasons.append("StochRSI cross up")

        # CCI extreme
        if cci_now < -150:
            long_score += 8
            long_reasons.append(f"CCI extreme={cci_now:.0f}")

        # MACD cross up
        if macd_cross_up:
            long_score += 8
            long_reasons.append("MACD cross up")

        # Bullish divergence
        if has_bull_div:
            long_score += 12
            long_reasons.append("Bullish RSI divergence")

        # Order Block support
        if bullish_ob_near:
            long_score += 10
            long_reasons.append("Bullish OB near")

        # FVG fill
        if bullish_fvg_near:
            long_score += 8
            long_reasons.append("Bullish FVG fill")

        # OBI showing buyers
        if obi > 0.15:
            long_score += 8
            long_reasons.append(f"OBI bullish={obi:.2f}")
        if obi_trend == "strengthening" and obi > 0:
            long_score += 5

        # Taker shift to buy
        if taker_pressure == "buy_pressure":
            long_score += 8
            long_reasons.append("Taker buy shift")

        # Volume spike (selling climax)
        if vol_r > 1.5:
            long_score += 8
            long_reasons.append(f"Vol climax={vol_r:.1f}x")

        # Funding extreme short → long profitable
        if funding_signal in ("extreme_short", "high_short"):
            long_score += 10
            long_reasons.append(f"Funding {funding_signal}")

        # L/S crowded short → contrarian long
        if lsr_contrarian == "long":
            long_score += 8
            long_reasons.append("L/S contrarian long")

        # Candle patterns
        if lower_wick > body * 2 and current.close > current.open:
            long_score += 10
            long_reasons.append("Hammer candle")
        elif candle_range > 0 and lower_wick / candle_range > 0.6:
            long_score += 8
            long_reasons.append("Long lower wick")

        if last_pattern.get("pattern") in ("hammer", "bullish_engulfing", "morning_star"):
            long_score += 8
            long_reasons.append(f"Pattern: {last_pattern['pattern']}")

        # ═══════════════════════════════════════════════
        #  SHORT: цена у верхнего экстремума
        # ═══════════════════════════════════════════════

        short_score = 0
        short_reasons = []

        bb_dist_high = (bb_upper - price) / bb_range if bb_range > 0 else 0.5

        if bb_dist_high < 0.05:
            short_score += 20
            short_reasons.append(f"BB upper pierce ({bb_dist_high:.2f})")
        elif bb_dist_high < 0.15:
            short_score += 15
            short_reasons.append(f"BB upper zone ({bb_dist_high:.2f})")

        if vah > 0 and price > vah * 0.997:
            short_score += 12
            short_reasons.append("At VP VAH")

        if rsi_now > self.rsi_overbought:
            short_score += 15
            short_reasons.append(f"RSI overbought={rsi_now:.0f}")
        elif rsi_now > 60:
            short_score += 8

        if stoch_k > 80:
            short_score += 10
            short_reasons.append(f"StochRSI={stoch_k:.0f}")
        if stoch_cross_down and stoch_k > 70:
            short_score += 8
            short_reasons.append("StochRSI cross down")

        if cci_now > 150:
            short_score += 8
            short_reasons.append(f"CCI extreme={cci_now:.0f}")

        if macd_cross_down:
            short_score += 8
            short_reasons.append("MACD cross down")

        if has_bear_div:
            short_score += 12
            short_reasons.append("Bearish RSI divergence")

        if bearish_ob_near:
            short_score += 10
            short_reasons.append("Bearish OB near")

        if bearish_fvg_near:
            short_score += 8
            short_reasons.append("Bearish FVG fill")

        if obi < -0.15:
            short_score += 8
            short_reasons.append(f"OBI bearish={obi:.2f}")
        if obi_trend == "strengthening" and obi < 0:
            short_score += 5

        if taker_pressure == "sell_pressure":
            short_score += 8
            short_reasons.append("Taker sell shift")

        if vol_r > 1.5:
            short_score += 8
            short_reasons.append(f"Vol climax={vol_r:.1f}x")

        if funding_signal in ("extreme_long", "high_long"):
            short_score += 10
            short_reasons.append(f"Funding {funding_signal}")

        if lsr_contrarian == "short":
            short_score += 8
            short_reasons.append("L/S contrarian short")

        if upper_wick > body * 2 and current.close < current.open:
            short_score += 10
            short_reasons.append("Shooting star")
        elif candle_range > 0 and upper_wick / candle_range > 0.6:
            short_score += 8
            short_reasons.append("Long upper wick")

        if last_pattern.get("pattern") in ("shooting_star", "bearish_engulfing", "evening_star"):
            short_score += 8
            short_reasons.append(f"Pattern: {last_pattern['pattern']}")

        # ═══════════════════════════════════════════════
        #  SELECT
        # ═══════════════════════════════════════════════

        if long_score >= short_score and long_score >= 60:
            return self._build_signal("long", price, atr_now, bb_mid, poc,
                                      long_score, long_reasons, regime_info)

        if short_score > long_score and short_score >= 60:
            return self._build_signal("short", price, atr_now, bb_mid, poc,
                                      short_score, short_reasons, regime_info)

        return None

    def _build_signal(self, side: str, price: float, atr_val: float,
                      bb_mid: float, poc: float, score: int, reasons: list,
                      regime_info: dict) -> dict:
        """
        Mean reversion targets:
        - TP1: полпути до POC/BB mid
        - TP2: POC (центр Value Area)
        - TP3: противоположная сторона

        Safety: если target на неправильной стороне от price,
        используем ATR-based targets (fallback).
        """
        cfg = self.engine.config
        sl_mult = cfg.get("sl_mult", 1.8)
        target = poc if poc > 0 else bb_mid

        if side == "long":
            sl = price - atr_val * sl_mult

            # Target должен быть ВЫШЕ price для long
            if target > price * 1.001:
                dist = target - price
                tp1 = price + dist * 0.5
                tp2 = target
                tp3 = target + dist * 0.5
            else:
                # Fallback: ATR-based targets
                tp1 = price + atr_val * 1.5
                tp2 = price + atr_val * 2.5
                tp3 = price + atr_val * 4.0
        else:
            sl = price + atr_val * sl_mult

            # Target должен быть НИЖЕ price для short
            if target < price * 0.999:
                dist = price - target
                tp1 = price - dist * 0.5
                tp2 = target
                tp3 = target - dist * 0.5
            else:
                # Fallback: ATR-based targets
                tp1 = price - atr_val * 1.5
                tp2 = price - atr_val * 2.5
                tp3 = price - atr_val * 4.0

        # Final safety: TP1 должен быть в правильном направлении
        if side == "long" and tp1 <= price:
            tp1 = price + atr_val * 1.5
            tp2 = price + atr_val * 2.5
            tp3 = price + atr_val * 4.0
        elif side == "short" and tp1 >= price:
            tp1 = price - atr_val * 1.5
            tp2 = price - atr_val * 2.5
            tp3 = price - atr_val * 4.0

        return {
            "side": side,
            "entry": price,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp3,
            "score": min(100, score),
            "strategy": "mean_reversion",
            "regime": regime_info.get("regime", "unknown"),
            "atr": atr_val,
            "reasons": reasons,
        }
