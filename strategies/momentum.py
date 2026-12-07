# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Momentum Strategy (Full Implementation)
Ловим сильные направленные движения с подтверждением:
- Техника: EMA, ADX, MACD, RSI, Supertrend
- Volume: объём, OBV, cumulative delta
- Order Flow: OBI, depth ratio, taker volume
- Smart Money: BOS/CHoCH, структура рынка
- Деривативы: funding, OI, long/short ratio, liquidations
"""

import logging
from exchanges.base import Kline
from data import indicators as ind

log = logging.getLogger("vortex.strategy.momentum")


class MomentumStrategy:
    """
    Momentum — вход в направлении сильного тренда.

    Многофакторная оценка:
    - Тренд (EMA alignment, ADX, structure)
    - Momentum (MACD, RSI direction, Supertrend)
    - Volume (ratio, OBV, cumulative delta)
    - Order Flow (OBI, taker, depth)
    - Derivatives (funding, OI, L/S ratio)
    - Smart Money (BOS/CHoCH confirmation)

    Max score = ~130 → capped at 100.
    """

    def __init__(self, engine, config: dict):
        self.engine = engine
        self.adx_min = config.get("adx_min", 25)
        self.ema_fast = config.get("ema_fast", 9)
        self.ema_slow = config.get("ema_slow", 21)
        self.volume_mult = config.get("volume_mult", 1.5)

    def analyze(self, pair: str, klines: list[Kline], regime_info: dict) -> dict | None:
        if len(klines) < 50:
            return None

        # Momentum не работает в ranging — пропускаем
        regime = regime_info.get("regime", "")
        if regime == "ranging":
            return None

        # ═══════════════════════════════════════════════
        #  INDICATORS
        # ═══════════════════════════════════════════════

        price = klines[-1].close

        ema_f = ind.ema(klines, self.ema_fast)
        ema_s = ind.ema(klines, self.ema_slow)
        ema50 = ind.ema(klines, 50)
        adx_vals = ind.adx(klines, 14)
        rsi_vals = ind.rsi(klines, 14)
        atr_vals = ind.atr(klines, 14)
        vol_ratio = ind.volume_ratio(klines, 20)
        macd_line, sig_line, histogram = ind.macd(klines)
        cum_delta = ind.cumulative_delta(klines)
        obv = ind.obv(klines)

        adx_now = adx_vals[-1]
        adx_prev = adx_vals[-3] if len(adx_vals) >= 3 else adx_now
        adx_rising = adx_now > adx_prev
        rsi_now = rsi_vals[-1]
        atr_now = atr_vals[-1]
        vol_r = vol_ratio[-1]
        hist_now = histogram[-1]
        hist_prev = histogram[-2] if len(histogram) > 1 else 0
        ema_f_now = ema_f[-1]
        ema_s_now = ema_s[-1]
        ema50_now = ema50[-1] if ema50 else ema_s_now

        # Delta тренд
        delta_recent = cum_delta[-1] - cum_delta[-6] if len(cum_delta) >= 6 else 0

        # OBV тренд
        obv_bull = False
        obv_bear = False
        if len(obv) >= 10:
            obv_ema5 = sum(obv[-5:]) / 5
            obv_ema10 = sum(obv[-10:]) / 10
            obv_bull = obv_ema5 > obv_ema10
            obv_bear = obv_ema5 < obv_ema10

        # Supertrend
        st_vals, st_dirs = ind.supertrend(klines, 10, 3.0)
        st_bull = st_dirs[-1] > 0 if st_dirs else False

        # Smart Money: BOS/CHoCH
        bos_choch = ind.detect_bos_choch(klines, lookback=20)
        has_bullish_bos = False
        has_bearish_bos = False
        if bos_choch:
            for event in bos_choch[-3:]:  # последние 3 события
                if event.get("type") == "BOS" and event.get("direction") == "bullish":
                    has_bullish_bos = True
                elif event.get("type") == "BOS" and event.get("direction") == "bearish":
                    has_bearish_bos = True

        # Market structure
        structure = ind.higher_highs_lower_lows(klines, 5)
        struct_type = structure.get("structure", "unknown")

        # Trend strength
        trend_data = ind.trend_strength(klines)
        trend_score_val = trend_data.get("score", 0) if trend_data else 0

        # ═══════════════════════════════════════════════
        #  DERIVATIVES DATA
        # ═══════════════════════════════════════════════

        obi_data = self.engine.orderbook.get_imbalance(pair)
        obi = obi_data.get("obi", 0)

        funding_data = self.engine.derivatives.get_funding(pair)
        funding_signal = funding_data.get("signal", "neutral")

        oi_data = self.engine.derivatives.get_oi(pair)
        oi_signal = oi_data.get("oi_signal", "flat")

        # Long/Short ratio
        try:
            lsr = self.engine.derivatives.get_long_short_ratio(pair)
            lsr_signal = lsr.get("signal", "balanced")
        except Exception:
            lsr_signal = "balanced"

        # Taker volume
        try:
            taker = self.engine.derivatives.get_taker_volume(pair)
            taker_pressure = taker.get("pressure", "neutral")
        except Exception:
            taker_pressure = "neutral"

        # Depth ratio
        try:
            depth = self.engine.orderbook.get_depth_ratio(pair)
            depth_pressure = depth.get("pressure", "neutral")
        except Exception:
            depth_pressure = "neutral"

        # ═══════════════════════════════════════════════
        #  LONG SCORING
        # ═══════════════════════════════════════════════

        long_score = 0
        long_reasons = []

        # EMA alignment
        if ema_f_now > ema_s_now > ema50_now:
            long_score += 15
            long_reasons.append("EMA triple aligned")
        elif ema_f_now > ema_s_now:
            long_score += 10
            long_reasons.append("EMA bullish")

        # ADX strong
        if adx_now > self.adx_min:
            pts = 15 if adx_rising else 10
            long_score += pts
            long_reasons.append(f"ADX={adx_now:.0f}{'(rising)' if adx_rising else ''}")

        # Volume
        if vol_r > self.volume_mult:
            long_score += 10
            long_reasons.append(f"Vol={vol_r:.1f}x")

        # RSI not overbought, ideally in momentum zone
        if 50 < rsi_now < 75:
            long_score += 8
            long_reasons.append(f"RSI momentum={rsi_now:.0f}")
        elif 40 < rsi_now <= 50:
            long_score += 5

        # MACD growing
        if hist_now > 0 and hist_now > hist_prev:
            long_score += 8
            long_reasons.append("MACD growing")

        # Supertrend bullish
        if st_bull:
            long_score += 8
            long_reasons.append("Supertrend bull")

        # OBI bullish
        if obi > 0.2:
            long_score += 10
            long_reasons.append(f"OBI={obi:.2f}")
        elif obi > 0.1:
            long_score += 5

        # Delta volume bullish
        if delta_recent > 0:
            long_score += 8
            long_reasons.append("Delta bullish")

        # OBV confirms
        if obv_bull:
            long_score += 5
            long_reasons.append("OBV rising")

        # OI rising
        if oi_signal in ("rising", "spike_up"):
            long_score += 8
            long_reasons.append(f"OI {oi_signal}")

        # Funding not extreme long
        if funding_signal not in ("extreme_long", "high_long"):
            long_score += 5
            long_reasons.append("Funding OK")
        else:
            long_score -= 10  # funding contra

        # Taker buy pressure
        if taker_pressure == "buy_pressure":
            long_score += 8
            long_reasons.append("Taker buy")

        # Depth ratio buy
        if depth_pressure == "buy":
            long_score += 5
            long_reasons.append("Depth buy")

        # Smart Money BOS
        if has_bullish_bos:
            long_score += 10
            long_reasons.append("Bullish BOS")

        # Structure bullish
        if struct_type == "bullish":
            long_score += 8
            long_reasons.append("HH/HL structure")

        # L/S ratio crowded short = contrarian bullish
        if lsr_signal == "crowded_short":
            long_score += 8
            long_reasons.append("Crowded short (contrarian)")

        # ═══════════════════════════════════════════════
        #  SHORT SCORING
        # ═══════════════════════════════════════════════

        short_score = 0
        short_reasons = []

        if ema_f_now < ema_s_now < ema50_now:
            short_score += 15
            short_reasons.append("EMA triple aligned bear")
        elif ema_f_now < ema_s_now:
            short_score += 10
            short_reasons.append("EMA bearish")

        if adx_now > self.adx_min:
            pts = 15 if adx_rising else 10
            short_score += pts
            short_reasons.append(f"ADX={adx_now:.0f}{'(rising)' if adx_rising else ''}")

        if vol_r > self.volume_mult:
            short_score += 10
            short_reasons.append(f"Vol={vol_r:.1f}x")

        if 25 < rsi_now < 50:
            short_score += 8
            short_reasons.append(f"RSI momentum={rsi_now:.0f}")
        elif 50 <= rsi_now < 60:
            short_score += 5

        if hist_now < 0 and hist_now < hist_prev:
            short_score += 8
            short_reasons.append("MACD falling")

        if not st_bull:
            short_score += 8
            short_reasons.append("Supertrend bear")

        if obi < -0.2:
            short_score += 10
            short_reasons.append(f"OBI={obi:.2f}")
        elif obi < -0.1:
            short_score += 5

        if delta_recent < 0:
            short_score += 8
            short_reasons.append("Delta bearish")

        if obv_bear:
            short_score += 5
            short_reasons.append("OBV falling")

        if oi_signal in ("rising", "spike_up"):
            short_score += 8
            short_reasons.append(f"OI {oi_signal}")

        if funding_signal not in ("extreme_short", "high_short"):
            short_score += 5
            short_reasons.append("Funding OK")
        else:
            short_score -= 10

        if taker_pressure == "sell_pressure":
            short_score += 8
            short_reasons.append("Taker sell")

        if depth_pressure == "sell":
            short_score += 5
            short_reasons.append("Depth sell")

        if has_bearish_bos:
            short_score += 10
            short_reasons.append("Bearish BOS")

        if struct_type == "bearish":
            short_score += 8
            short_reasons.append("LH/LL structure")

        if lsr_signal == "crowded_long":
            short_score += 8
            short_reasons.append("Crowded long (contrarian)")

        # ═══════════════════════════════════════════════
        #  SELECT BEST
        # ═══════════════════════════════════════════════

        # ═══════════════════════════════════════════════
        #  QUALITY FILTER — минимум подтверждений
        # ═══════════════════════════════════════════════

        # Требуем минимум 4 причины (отсеиваем слабые сигналы)
        min_reasons = 4

        if long_score >= short_score and long_score >= 60:
            if len(long_reasons) < min_reasons:
                return None
            return self._build_signal("long", price, atr_now, long_score,
                                      long_reasons, regime_info)

        if short_score > long_score and short_score >= 60:
            if len(short_reasons) < min_reasons:
                return None
            return self._build_signal("short", price, atr_now, short_score,
                                      short_reasons, regime_info)

        return None

    def _build_signal(self, side: str, price: float, atr_val: float,
                      score: int, reasons: list, regime_info: dict) -> dict:
        cfg = self.engine.config
        sl_mult = cfg.get("sl_mult", 1.2)
        tp1_mult = cfg.get("tp1_mult", 1.5)
        tp2_mult = cfg.get("tp2_mult", 2.5)
        tp3_mult = cfg.get("tp3_mult", 4.0)

        if side == "long":
            sl = price - atr_val * sl_mult
            tp1 = price + atr_val * tp1_mult
            tp2 = price + atr_val * tp2_mult
            tp3 = price + atr_val * tp3_mult
        else:
            sl = price + atr_val * sl_mult
            tp1 = price - atr_val * tp1_mult
            tp2 = price - atr_val * tp2_mult
            tp3 = price - atr_val * tp3_mult

        return {
            "side": side,
            "entry": price,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp3,
            "score": min(100, score),
            "strategy": "momentum",
            "regime": regime_info.get("regime", "unknown"),
            "atr": atr_val,
            "reasons": reasons,
        }
