# free signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Market Regime Detector (Full Implementation)
Определяет режим рынка через:
- Технику (ADX, BB width, EMA, структура)
- Volume Profile (POC, VAH/VAL)
- Order Flow (OBI, delta)
- Деривативы (funding, OI, liquidations)
- Volatility (ATR ratio, BB squeeze)
"""

import logging
from exchanges.base import Kline
from data import indicators as ind

log = logging.getLogger("vortex.regime")


# Режимы рынка
TREND_UP = "trend_up"
TREND_DOWN = "trend_down"
RANGING = "ranging"
VOLATILE = "volatile"
SQUEEZE = "squeeze"      # BB сжатие → скоро пробой


class RegimeDetector:
    """
    Мульти-факторный детектор режима рынка.

    Использует 5 групп данных:
    1. Техника: ADX, EMA slope, BB width, market structure
    2. Volume: volume profile, volume ratio, OBV тренд
    3. Orderbook: OBI, depth ratio
    4. Derivatives: funding, OI trend, liquidations
    5. Volatility: ATR ratio, Keltner vs BB squeeze

    Гистерезис: режим не переключается от одной свечи — нужно
    подтверждение 3 свечей подряд.
    """

    def __init__(self):
        self._prev_regime: dict[str, str] = {}  # pair → последний режим
        self._regime_count: dict[str, int] = {}  # сколько раз подряд тот же
        self._min_confirm = 2  # подтверждение перед переключением

    def detect(self, klines: list[Kline], orderbook_data: dict = None,
               derivatives_data: dict = None, pair: str = "") -> dict:
        """
        Определить текущий режим рынка.

        Args:
            klines: свечные данные (минимум 50)
            orderbook_data: данные OBI из OrderBookAnalyzer.get_imbalance()
            derivatives_data: данные из DerivativesData.get_full_picture()
            pair: символ пары (для гистерезиса)

        Returns:
        - regime: str
        - confidence: float 0-100
        - details: dict
        - sub_regime: str — уточнение ("strong_trend", "early_trend", etc.)
        - active_strategies: [str]
        """
        if len(klines) < 50:
            return self._default_result()

        # ═══════════════════════════════════════════════════
        #  1. ТЕХНИКА
        # ═══════════════════════════════════════════════════

        # ADX — сила тренда
        adx_vals = ind.adx(klines, 14)
        adx_now = adx_vals[-1] if adx_vals else 0
        adx_prev = adx_vals[-3] if len(adx_vals) >= 3 else adx_now
        adx_rising = adx_now > adx_prev  # тренд усиливается

        # EMA направление + slope
        ema9 = ind.ema(klines, 9)
        ema21 = ind.ema(klines, 21)
        ema50 = ind.ema(klines, 50)

        ema_bull = ema9[-1] > ema21[-1] if ema9 and ema21 else False
        ema_aligned_bull = (ema9[-1] > ema21[-1] > ema50[-1]) if (ema9 and ema21 and ema50) else False
        ema_aligned_bear = (ema9[-1] < ema21[-1] < ema50[-1]) if (ema9 and ema21 and ema50) else False

        ema_slope = 0.0
        if len(ema9) >= 5 and ema9[-5] > 0:
            ema_slope = (ema9[-1] - ema9[-5]) / ema9[-5] * 100

        # BB width — волатильность / сжатие
        bbw = ind.bb_width(klines, 20, 2.0)
        bbw_now = bbw[-1] if bbw else 0
        bbw_avg = sum(bbw[-20:]) / 20 if len(bbw) >= 20 else bbw_now

        # BB percentile (текущая ширина vs историческая)
        bbw_sorted = sorted(bbw[-100:]) if len(bbw) >= 100 else sorted(bbw)
        bbw_pctile = 0
        if bbw_sorted:
            below = sum(1 for x in bbw_sorted if x <= bbw_now)
            bbw_pctile = below / len(bbw_sorted) * 100

        # Структура рынка (HH/HL vs LH/LL)
        structure = ind.higher_highs_lower_lows(klines, 5)
        struct_type = structure.get("structure", "unknown")

        # RSI
        rsi_vals = ind.rsi(klines, 14)
        rsi_now = rsi_vals[-1] if rsi_vals else 50

        # ATR ratio — текущий ATR vs средний
        atr_vals = ind.atr(klines, 14)
        atr_now = atr_vals[-1] if atr_vals else 0
        atr_avg = sum(atr_vals[-20:]) / 20 if len(atr_vals) >= 20 else atr_now
        atr_ratio = atr_now / atr_avg if atr_avg > 0 else 1.0

        # MACD direction
        macd_line, sig_line, histogram = ind.macd(klines)
        macd_bull = histogram[-1] > 0 if histogram else False
        macd_rising = False
        if len(histogram) >= 3:
            macd_rising = histogram[-1] > histogram[-3]

        # Squeeze Momentum (BB inside Keltner)
        sq_on, sq_mom = ind.squeeze_momentum(klines)
        is_squeeze = sq_on[-1] if sq_on else False

        # ═══════════════════════════════════════════════════
        #  2. VOLUME ANALYSIS
        # ═══════════════════════════════════════════════════

        vol_ratio = ind.volume_ratio(klines, 20)
        vol_r = vol_ratio[-1] if vol_ratio else 1.0

        # OBV тренд
        obv = ind.obv(klines)
        obv_trend = "flat"
        if len(obv) >= 10:
            obv_ema = sum(obv[-5:]) / 5
            obv_ema_old = sum(obv[-10:-5]) / 5
            if obv_ema > obv_ema_old * 1.02:
                obv_trend = "rising"
            elif obv_ema < obv_ema_old * 0.98:
                obv_trend = "falling"

        # Volume Profile
        vp = ind.volume_profile(klines, bins=20)
        poc = vp.get("poc", 0)
        vah = vp.get("vah", 0)
        val_ = vp.get("val", 0)
        price_now = klines[-1].close

        # Цена относительно VP
        vp_position = "at_poc"
        if poc > 0:
            if price_now > vah:
                vp_position = "above_vah"   # выше Value Area → тренд вверх
            elif price_now < val_:
                vp_position = "below_val"   # ниже Value Area → тренд вниз
            elif abs(price_now - poc) / poc < 0.005:
                vp_position = "at_poc"      # у POC → баланс / накопление
            elif price_now > poc:
                vp_position = "upper_va"
            else:
                vp_position = "lower_va"

        # ═══════════════════════════════════════════════════
        #  3. ORDERBOOK
        # ═══════════════════════════════════════════════════

        obi = 0.0
        obi_trend = "stable"
        ob_pressure = "neutral"
        if orderbook_data:
            obi = orderbook_data.get("obi", 0)
            obi_trend = orderbook_data.get("trend", "stable")
            # Инферируем давление из OBI
            if obi > 0.3:
                ob_pressure = "strong_buy"
            elif obi > 0.15:
                ob_pressure = "buy"
            elif obi < -0.3:
                ob_pressure = "strong_sell"
            elif obi < -0.15:
                ob_pressure = "sell"

        # ═══════════════════════════════════════════════════
        #  4. DERIVATIVES
        # ═══════════════════════════════════════════════════

        funding_signal = "neutral"
        oi_signal = "flat"
        liq_cascade = False
        composite_score = 0
        taker_pressure = "neutral"

        if derivatives_data:
            funding_info = derivatives_data.get("funding", {})
            funding_signal = funding_info.get("signal", "neutral")

            oi_info = derivatives_data.get("oi", {})
            oi_signal = oi_info.get("oi_signal", "flat")

            liq_info = derivatives_data.get("liquidations", {})
            liq_cascade = liq_info.get("cascade_risk", False)

            composite_score = derivatives_data.get("composite_score", 0)

            taker_info = derivatives_data.get("taker_volume", {})
            taker_pressure = taker_info.get("pressure", "neutral")

        # ═══════════════════════════════════════════════════
        #  SCORING — каждый фактор голосует
        # ═══════════════════════════════════════════════════

        scores = {
            TREND_UP: 0,
            TREND_DOWN: 0,
            RANGING: 0,
            VOLATILE: 0,
            SQUEEZE: 0,
        }

        # ── Техника ──────────────────────────────────────

        # ADX
        if adx_now > 35:
            if ema_bull:
                scores[TREND_UP] += 25
            else:
                scores[TREND_DOWN] += 25
        elif adx_now > 25:
            if ema_bull:
                scores[TREND_UP] += 15
            else:
                scores[TREND_DOWN] += 15
        else:
            scores[RANGING] += 15 + (25 - adx_now)

        # ADX rising → тренд усиливается
        if adx_rising and adx_now > 20:
            if ema_bull:
                scores[TREND_UP] += 10
            else:
                scores[TREND_DOWN] += 10

        # EMA alignment (тройное выравнивание = сильный тренд)
        if ema_aligned_bull:
            scores[TREND_UP] += 20
        elif ema_aligned_bear:
            scores[TREND_DOWN] += 20

        # EMA slope
        if abs(ema_slope) > 0.5:
            if ema_slope > 0:
                scores[TREND_UP] += 10
            else:
                scores[TREND_DOWN] += 10
        else:
            scores[RANGING] += 5

        # Structure
        if struct_type == "bullish":
            scores[TREND_UP] += 15
        elif struct_type == "bearish":
            scores[TREND_DOWN] += 15
        else:
            scores[RANGING] += 10

        # BB width
        if bbw_pctile < 15:
            scores[SQUEEZE] += 30
        elif bbw_pctile < 30:
            scores[SQUEEZE] += 15
            scores[RANGING] += 5
        elif bbw_pctile > 85:
            scores[VOLATILE] += 25
        elif bbw_pctile > 70:
            scores[VOLATILE] += 10

        # Squeeze Momentum
        if is_squeeze:
            scores[SQUEEZE] += 20

        # ATR ratio
        if atr_ratio > 2.0:
            scores[VOLATILE] += 20
        elif atr_ratio > 1.5:
            scores[VOLATILE] += 10
        elif atr_ratio < 0.6:
            scores[SQUEEZE] += 10
            scores[RANGING] += 5

        # MACD confirmation
        if macd_bull and macd_rising:
            scores[TREND_UP] += 10
        elif not macd_bull and not macd_rising:
            scores[TREND_DOWN] += 10

        # ── Volume ───────────────────────────────────────

        # High volume + trend = confirms trend
        if vol_r > 1.5:
            if scores[TREND_UP] > scores[TREND_DOWN]:
                scores[TREND_UP] += 10
            elif scores[TREND_DOWN] > scores[TREND_UP]:
                scores[TREND_DOWN] += 10
            else:
                scores[VOLATILE] += 10
        elif vol_r < 0.7:
            scores[RANGING] += 10

        # OBV
        if obv_trend == "rising":
            scores[TREND_UP] += 5
        elif obv_trend == "falling":
            scores[TREND_DOWN] += 5

        # VP position
        if vp_position == "above_vah":
            scores[TREND_UP] += 10
        elif vp_position == "below_val":
            scores[TREND_DOWN] += 10
        elif vp_position == "at_poc":
            scores[RANGING] += 10

        # ── Orderbook ────────────────────────────────────

        if ob_pressure == "strong_buy":
            scores[TREND_UP] += 10
        elif ob_pressure == "strong_sell":
            scores[TREND_DOWN] += 10
        elif ob_pressure in ("buy", "sell"):
            if ob_pressure == "buy":
                scores[TREND_UP] += 5
            else:
                scores[TREND_DOWN] += 5

        # ── Derivatives ──────────────────────────────────

        # OI rising + trend = confirms trend
        if oi_signal in ("rising", "spike_up"):
            if scores[TREND_UP] > scores[TREND_DOWN]:
                scores[TREND_UP] += 5
            elif scores[TREND_DOWN] > scores[TREND_UP]:
                scores[TREND_DOWN] += 5
        elif oi_signal in ("falling", "spike_down"):
            scores[RANGING] += 5

        # Liquidation cascade
        if liq_cascade:
            scores[VOLATILE] += 20

        # Taker pressure
        if taker_pressure == "buy_pressure":
            scores[TREND_UP] += 5
        elif taker_pressure == "sell_pressure":
            scores[TREND_DOWN] += 5

        # ═══════════════════════════════════════════════════
        #  DETERMINE REGIME
        # ═══════════════════════════════════════════════════

        # Победитель
        regime = max(scores, key=scores.get)
        confidence = scores[regime]

        # Нормализация confidence (0-100)
        max_possible = 120  # примерный максимум по всем факторам
        confidence = min(95, confidence / max_possible * 100)

        # Sub-regime — уточнение
        sub_regime = self._classify_sub_regime(
            regime, adx_now, adx_rising, ema_aligned_bull, ema_aligned_bear,
            bbw_pctile, atr_ratio, vol_r
        )

        # ═══════════════════════════════════════════════════
        #  HYSTERESIS — не прыгаем между режимами
        # ═══════════════════════════════════════════════════

        if pair:
            prev = self._prev_regime.get(pair, regime)
            if regime == prev:
                self._regime_count[pair] = self._regime_count.get(pair, 0) + 1
            else:
                count = self._regime_count.get(pair, 0)
                if count < self._min_confirm:
                    # Ещё не подтверждено — остаёмся в предыдущем
                    regime = prev
                    confidence *= 0.8  # снижаем уверенность
                else:
                    # Переключаемся
                    self._regime_count[pair] = 1

            self._prev_regime[pair] = regime

        details = {
            "adx": round(adx_now, 1),
            "adx_rising": adx_rising,
            "rsi": round(rsi_now, 1),
            "ema_bull": ema_bull,
            "ema_aligned_bull": ema_aligned_bull,
            "ema_aligned_bear": ema_aligned_bear,
            "ema_slope": round(ema_slope, 3),
            "bb_width": round(bbw_now, 5),
            "bb_pctile": round(bbw_pctile, 1),
            "is_squeeze": is_squeeze,
            "atr_ratio": round(atr_ratio, 2),
            "structure": struct_type,
            "vol_ratio": round(vol_r, 2),
            "obv_trend": obv_trend,
            "vp_position": vp_position,
            "obi": round(obi, 3),
            "ob_pressure": ob_pressure,
            "funding_signal": funding_signal,
            "oi_signal": oi_signal,
            "taker_pressure": taker_pressure,
            "liq_cascade": liq_cascade,
            "scores": {k: round(v, 1) for k, v in scores.items()},
        }

        return {
            "regime": regime,
            "confidence": round(confidence, 1),
            "sub_regime": sub_regime,
            "details": details,
            "active_strategies": self.get_active_strategies(regime, sub_regime),
        }

    def _classify_sub_regime(self, regime: str, adx: float, adx_rising: bool,
                             aligned_bull: bool, aligned_bear: bool,
                             bbw_pctile: float, atr_ratio: float,
                             vol_r: float) -> str:
        """Уточнение режима"""
        if regime in (TREND_UP, TREND_DOWN):
            if adx > 40 and (aligned_bull or aligned_bear):
                return "strong_trend"    # сильный тренд, все подтверждают
            elif adx_rising and adx > 20:
                return "early_trend"     # тренд зарождается
            elif not adx_rising and adx > 25:
                return "weakening_trend" # тренд затухает
            else:
                return "moderate_trend"

        elif regime == RANGING:
            if vol_r < 0.5:
                return "dead_range"      # мёртвый боковик, низкий объём
            elif atr_ratio < 0.7:
                return "tight_range"     # узкий коридор
            else:
                return "active_range"    # живой боковик с объёмами

        elif regime == SQUEEZE:
            if bbw_pctile < 5:
                return "extreme_squeeze" # экстремальное сжатие
            else:
                return "building_squeeze"

        elif regime == VOLATILE:
            if atr_ratio > 2.5:
                return "extreme_volatile"
            else:
                return "elevated_volatile"

        return "standard"

    def get_active_strategies(self, regime: str, sub_regime: str = "") -> list[str]:
        """
        Какие стратегии активны для данного режима + sub-regime.
        Учитывает не только режим, но и его характер.
        """
        strategies = []

        if regime == TREND_UP:
            strategies.append("momentum")
            strategies.append("liquidity_sweep")
            if sub_regime == "early_trend":
                strategies.append("breakout")  # в начале тренда = пробои
            elif sub_regime == "weakening_trend":
                strategies.append("mean_reversion")  # тренд слабеет → можно контр

        elif regime == TREND_DOWN:
            strategies.append("momentum")
            strategies.append("liquidity_sweep")
            if sub_regime == "early_trend":
                strategies.append("breakout")
            elif sub_regime == "weakening_trend":
                strategies.append("mean_reversion")

        elif regime == RANGING:
            strategies.append("mean_reversion")
            strategies.append("grid")
            if sub_regime == "active_range":
                strategies.append("scalping")  # живой боковик = скальпинг

        elif regime == VOLATILE:
            strategies.append("scalping")
            strategies.append("liquidity_sweep")
            if sub_regime == "extreme_volatile":
                strategies.append("mean_reversion")  # экстремальная вола = отскоки

        elif regime == SQUEEZE:
            strategies.append("breakout")      # ждём пробой
            if sub_regime == "extreme_squeeze":
                strategies.append("scalping")  # экстрим = потенциальный резкий пробой

        # Funding arb — всегда активен (он сам фильтрует)
        strategies.append("funding_arb")

        return strategies

    def _default_result(self) -> dict:
        return {
            "regime": RANGING,
            "confidence": 0,
            "sub_regime": "unknown",
            "details": {},
            "active_strategies": ["mean_reversion", "funding_arb"],
        }
