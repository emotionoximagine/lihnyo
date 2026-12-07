# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Liquidity Sweep Strategy (Full Smart Money Implementation)
Вход после сбора ликвидности — цена выбила стопы и развернулась.

Smart Money Concepts:
- Liquidity Zones: где скоплены стопы
- Sweep Detection: цена пробила зону и вернулась
- Order Blocks: крупные игроки оставили следы (зоны повторного входа)
- Fair Value Gaps: дисбалансы для целей
- BOS/CHoCH: подтверждение смены структуры после sweep
- Liquidation data: подтверждение что стопы реально собрали
- Volume + Candle analysis: rejection candle с аномальным объёмом
"""

import logging
from exchanges.base import Kline
from data import indicators as ind

log = logging.getLogger("vortex.strategy.liquidity_sweep")


class LiquiditySweepStrategy:
    """
    Smart Money — Liquidity Sweep (полная реализация).

    Паттерн:
    1. Цена подходит к зоне ликвидности (локальный min/max, round numbers)
    2. Пробивает зону (sweep) — забирает стопы
    3. Сразу разворачивается (rejection candle)
    4. Подтверждение: ликвидации, BOS/CHoCH, volume spike
    5. Вход ПОСЛЕ разворота — вместе с крупными деньгами
    6. TP на Order Block / FVG / противоположная ликвидность
    """

    def __init__(self, engine, config: dict):
        self.engine = engine
        self.liq_threshold = config.get("liq_cluster_threshold", 100000)

    def analyze(self, pair: str, klines: list[Kline], regime_info: dict) -> dict | None:
        if len(klines) < 30:
            return None

        price = klines[-1].close
        current = klines[-1]
        atr_vals = ind.atr(klines, 14)
        atr_now = atr_vals[-1]

        # ═══════════════════════════════════════════════
        #  LIQUIDITY ZONES + SWEEP DETECTION
        # ═══════════════════════════════════════════════

        # Метод 1: Локальные экстремумы (классический)
        recent = klines[-20:]
        local_low = min(k.low for k in recent[:-1])
        local_high = max(k.high for k in recent[:-1])

        # Метод 2: Smart Money liquidity zones
        liq_zones = ind.find_liquidity_zones(klines, lookback=30)
        sm_liq_low = None
        sm_liq_high = None
        if liq_zones:
            for zone in liq_zones.get("below", []):
                z_price = zone.get("price", 0)
                if z_price < price:
                    if sm_liq_low is None or z_price > sm_liq_low:
                        sm_liq_low = z_price
            for zone in liq_zones.get("above", []):
                z_price = zone.get("price", 0)
                if z_price > price:
                    if sm_liq_high is None or z_price < sm_liq_high:
                        sm_liq_high = z_price

        # Используем лучший из двух методов
        sweep_low = sm_liq_low if sm_liq_low else local_low
        sweep_high = sm_liq_high if sm_liq_high else local_high

        # Sweep detection
        swept_low = current.low < sweep_low
        swept_high = current.high > sweep_high

        if not swept_low and not swept_high:
            return None  # нет sweep — нет сигнала

        # ═══════════════════════════════════════════════
        #  SMART MONEY DATA
        # ═══════════════════════════════════════════════

        # Order Blocks (для TP targeting)
        order_blocks = ind.find_order_blocks(klines, lookback=30)
        bullish_ob = None
        bearish_ob = None
        if order_blocks:
            for ob in order_blocks:
                ob_mid = (ob.get("high", 0) + ob.get("low", 0)) / 2
                if ob.get("type") == "bullish" and ob_mid > price:
                    if bullish_ob is None or ob_mid < bullish_ob:
                        bullish_ob = ob_mid
                elif ob.get("type") == "bearish" and ob_mid < price:
                    if bearish_ob is None or ob_mid > bearish_ob:
                        bearish_ob = ob_mid

        # Fair Value Gaps (для TP targeting)
        fvg_list = ind.find_fair_value_gaps(klines)
        fvg_above = None
        fvg_below = None
        if fvg_list:
            for fvg in fvg_list:
                fvg_mid = fvg.get("mid", 0)
                if fvg.get("type") == "bullish" and fvg_mid > price:
                    if fvg_above is None or fvg_mid < fvg_above:
                        fvg_above = fvg_mid
                elif fvg.get("type") == "bearish" and fvg_mid < price:
                    if fvg_below is None or fvg_mid > fvg_below:
                        fvg_below = fvg_mid

        # BOS/CHoCH
        bos_choch = ind.detect_bos_choch(klines, lookback=15)
        recent_choch_bull = False
        recent_choch_bear = False
        recent_bos_bull = False
        recent_bos_bear = False
        if bos_choch:
            for event in bos_choch[-3:]:
                etype = event.get("type", "")
                edir = event.get("direction", "")
                if etype == "CHoCH" and edir == "bullish":
                    recent_choch_bull = True
                elif etype == "CHoCH" and edir == "bearish":
                    recent_choch_bear = True
                elif etype == "BOS" and edir == "bullish":
                    recent_bos_bull = True
                elif etype == "BOS" and edir == "bearish":
                    recent_bos_bear = True

        # ═══════════════════════════════════════════════
        #  INDICATORS + DERIVATIVES
        # ═══════════════════════════════════════════════

        rsi_vals = ind.rsi(klines, 14)
        rsi_now = rsi_vals[-1]
        vol_ratio = ind.volume_ratio(klines, 20)
        vol_r = vol_ratio[-1]

        obi_data = self.engine.orderbook.get_imbalance(pair)
        obi = obi_data.get("obi", 0)
        obi_trend = obi_data.get("trend", "stable")

        liq_data = self.engine.derivatives.get_liquidations(pair)
        liq_long_vol = liq_data.get("long_liq_vol", 0)
        liq_short_vol = liq_data.get("short_liq_vol", 0)
        liq_dominant = liq_data.get("dominant_side", "balanced")
        liq_cascade = liq_data.get("cascade_risk", False)

        try:
            taker = self.engine.derivatives.get_taker_volume(pair)
            taker_pressure = taker.get("pressure", "neutral")
        except Exception:
            taker_pressure = "neutral"

        try:
            lsr = self.engine.derivatives.get_long_short_ratio(pair)
            lsr_contrarian = lsr.get("contrarian")
        except Exception:
            lsr_contrarian = None

        # Divergence
        divs = ind.detect_divergence(klines, rsi_vals, lookback=10)
        has_bull_div = any(d.get("type") == "bullish" for d in divs) if divs else False
        has_bear_div = any(d.get("type") == "bearish" for d in divs) if divs else False

        # Candle analysis
        body = abs(current.close - current.open)
        upper_wick = current.high - max(current.open, current.close)
        lower_wick = min(current.open, current.close) - current.low
        candle_range = current.high - current.low

        # ═══════════════════════════════════════════════
        #  LONG: sweep down + rejection → buy
        # ═══════════════════════════════════════════════

        long_score = 0
        long_reasons = []

        if swept_low:
            # Core: sweep detected
            long_score += 20
            long_reasons.append(f"Low sweep (below {sweep_low:.6g})")

            # Rejection: длинная нижняя тень + close выше sweep level
            if lower_wick > body * 1.5 and current.close > sweep_low:
                long_score += 18
                long_reasons.append("Strong rejection (hammer)")
            elif lower_wick > body and current.close > sweep_low:
                long_score += 10
                long_reasons.append("Rejection candle")

            # Close выше sweep level (вернулись обратно)
            if current.close > sweep_low:
                long_score += 8
                long_reasons.append("Reclaimed sweep level")

            # Bullish candle
            if current.close > current.open:
                long_score += 5
                long_reasons.append("Bullish close")

            # Ликвидации лонгов (стопы реально собраны)
            if liq_dominant == "long" and liq_long_vol > self.liq_threshold:
                long_score += 15
                long_reasons.append(f"Long liqs ${liq_long_vol:,.0f}")
            elif liq_long_vol > self.liq_threshold * 0.5:
                long_score += 8

            # CHoCH bullish после sweep = идеальный Smart Money паттерн
            if recent_choch_bull:
                long_score += 12
                long_reasons.append("Bullish CHoCH (structure change)")
            elif recent_bos_bull:
                long_score += 8
                long_reasons.append("Bullish BOS")

            # OBI reversal to bullish
            if obi > 0.15:
                long_score += 8
                long_reasons.append(f"OBI bullish={obi:.2f}")
            if obi_trend == "strengthening" and obi > 0:
                long_score += 5
                long_reasons.append("OBI strengthening")

            # Taker buy shift
            if taker_pressure == "buy_pressure":
                long_score += 8
                long_reasons.append("Taker buy shift")

            # Volume spike (sweep always high volume)
            if vol_r > 1.5:
                long_score += 8
                long_reasons.append(f"Vol spike={vol_r:.1f}x")

            # RSI oversold
            if rsi_now < 30:
                long_score += 10
                long_reasons.append(f"RSI extreme={rsi_now:.0f}")
            elif rsi_now < 40:
                long_score += 5

            # Bullish divergence
            if has_bull_div:
                long_score += 10
                long_reasons.append("Bullish divergence")

            # L/S contrarian
            if lsr_contrarian == "long":
                long_score += 6
                long_reasons.append("L/S contrarian long")

        # ═══════════════════════════════════════════════
        #  SHORT: sweep up + rejection → sell
        # ═══════════════════════════════════════════════

        short_score = 0
        short_reasons = []

        if swept_high:
            short_score += 20
            short_reasons.append(f"High sweep (above {sweep_high:.6g})")

            if upper_wick > body * 1.5 and current.close < sweep_high:
                short_score += 18
                short_reasons.append("Strong rejection (shooting star)")
            elif upper_wick > body and current.close < sweep_high:
                short_score += 10
                short_reasons.append("Rejection candle")

            if current.close < sweep_high:
                short_score += 8
                short_reasons.append("Reclaimed sweep level")

            if current.close < current.open:
                short_score += 5
                short_reasons.append("Bearish close")

            if liq_dominant == "short" and liq_short_vol > self.liq_threshold:
                short_score += 15
                short_reasons.append(f"Short liqs ${liq_short_vol:,.0f}")
            elif liq_short_vol > self.liq_threshold * 0.5:
                short_score += 8

            if recent_choch_bear:
                short_score += 12
                short_reasons.append("Bearish CHoCH (structure change)")
            elif recent_bos_bear:
                short_score += 8
                short_reasons.append("Bearish BOS")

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
                short_reasons.append(f"Vol spike={vol_r:.1f}x")

            if rsi_now > 70:
                short_score += 10
                short_reasons.append(f"RSI extreme={rsi_now:.0f}")
            elif rsi_now > 60:
                short_score += 5

            if has_bear_div:
                short_score += 10
                short_reasons.append("Bearish divergence")

            if lsr_contrarian == "short":
                short_score += 6
                short_reasons.append("L/S contrarian short")

        # ═══════════════════════════════════════════════
        #  SELECT
        # ═══════════════════════════════════════════════

        if long_score >= short_score and long_score >= 60:
            return self._build_signal("long", price, atr_now, sweep_low,
                                      bullish_ob, fvg_above,
                                      long_score, long_reasons, regime_info)

        if short_score > long_score and short_score >= 60:
            return self._build_signal("short", price, atr_now, sweep_high,
                                      bearish_ob, fvg_below,
                                      short_score, short_reasons, regime_info)

        return None

    def _build_signal(self, side: str, price: float, atr_val: float,
                      sweep_level: float, ob_target: float | None,
                      fvg_target: float | None,
                      score: int, reasons: list, regime_info: dict) -> dict:
        """
        Smart Money TP targeting:
        - TP1: первый Order Block или 1.5 ATR
        - TP2: FVG или 3 ATR
        - TP3: противоположная ликвидность или 5 ATR
        SL: за sweep level
        """
        if side == "long":
            sl = sweep_level - atr_val * 0.3  # tight SL за sweep

            # Smart TP с гарантией правильного порядка
            tp1 = price + atr_val * 1.5
            tp2 = price + atr_val * 3.0
            tp3 = price + atr_val * 5.0

            # OB target как TP1 (только если выше entry и ниже tp2)
            if ob_target and ob_target > price and ob_target < tp2:
                tp1 = ob_target
            # FVG target как TP2 (только если между tp1 и tp3)
            if fvg_target and fvg_target > tp1 and fvg_target < tp3:
                tp2 = fvg_target

        else:
            sl = sweep_level + atr_val * 0.3

            tp1 = price - atr_val * 1.5
            tp2 = price - atr_val * 3.0
            tp3 = price - atr_val * 5.0

            if ob_target and ob_target < price and ob_target > tp2:
                tp1 = ob_target
            if fvg_target and fvg_target < tp1 and fvg_target > tp3:
                tp2 = fvg_target

        return {
            "side": side,
            "entry": price,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp3,
            "score": min(100, score),
            "strategy": "liquidity_sweep",
            "regime": regime_info.get("regime", "unknown"),
            "atr": atr_val,
            "reasons": reasons,
        }
