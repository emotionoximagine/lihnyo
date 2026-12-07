# free signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Derivatives Data (Full Implementation)
Funding Rate (текущий + история), Open Interest (+ API history),
Long/Short Ratio, Taker Buy/Sell Volume, Liquidations,
комплексный анализ деривативов для принятия решений
"""

import time
import logging
from exchanges.base import Exchange

log = logging.getLogger("vortex.derivatives")


class DerivativesData:
    """
    Полный анализ деривативных данных.

    - Funding Rate: текущий + история → тренд + экстремумы
    - Open Interest: текущий + API history → rising/falling/divergence
    - Long/Short Ratio: кто перевес → контртренд
    - Taker Buy/Sell Volume: реальное давление покупок/продаж
    - Liquidations: каскады, доминация стороны
    - Composite: агрегированный сигнал из всех данных
    """

    def __init__(self, exchange: Exchange):
        self.exchange = exchange
        self._cache: dict = {}
        self._cache_ts: dict[str, float] = {}
        self._cache_ttl = 30  # секунд

        # Внутренняя история (между API запросами)
        self._oi_snapshots: dict[str, list] = {}  # pair → [{oi, ts}]
        self._funding_snapshots: dict[str, list] = {}
        self._liq_history: dict[str, list] = {}

    def _is_fresh(self, key: str) -> bool:
        return time.time() - self._cache_ts.get(key, 0) < self._cache_ttl

    def _set_cache(self, key: str, data: dict) -> dict:
        self._cache[key] = data
        self._cache_ts[key] = time.time()
        return data

    # ══════════════════════════════════════════════════════════
    #  FUNDING RATE
    # ══════════════════════════════════════════════════════════

    def get_funding(self, pair: str) -> dict:
        """
        Funding Rate — текущий + история + анализ.

        Returns:
        - rate: текущий funding rate (десятичный, 0.0001 = 0.01%)
        - rate_pct: в процентах
        - annualized: годовая доходность от сбора funding
        - signal: "extreme_long" / "extreme_short" / "high_long" / "high_short" / "neutral"
        - mark_price: текущая mark price
        - countdown_h: часов до следующего settlement
        - history: последние 10 значений funding
        - avg_8h: средний funding за 8 периодов (64 часа)
        - trend: "increasing" / "decreasing" / "stable"
        - consecutive_positive: сколько подряд положительных
        - consecutive_negative: сколько подряд отрицательных
        """
        key = f"funding_{pair}"
        if self._is_fresh(key):
            return self._cache[key]

        # Текущий funding
        try:
            data = self.exchange.get_funding_rate(pair)
        except Exception as e:
            log.debug(f"Funding rate failed {pair}: {e}")
            return self._empty_funding()

        rate = data.get("rate", 0)
        rate_pct = rate * 100
        annualized = rate_pct * 3 * 365  # 3 раза/день × 365

        # История funding с API
        history = []
        try:
            hist_raw = self.exchange.get_funding_rate_history(pair, limit=30)
            if hist_raw:
                history = hist_raw
        except Exception as e:
            log.debug(f"Funding history failed {pair}: {e}")

        # Сохраняем snapshot
        snap_key = pair
        if snap_key not in self._funding_snapshots:
            self._funding_snapshots[snap_key] = []
        self._funding_snapshots[snap_key].append({"rate": rate, "ts": time.time()})
        self._funding_snapshots[snap_key] = self._funding_snapshots[snap_key][-100:]

        # Анализ истории
        hist_rates = [h.get("rate", 0) for h in history] if history else []

        # Средний funding за 8 периодов
        avg_8h = 0.0
        if len(hist_rates) >= 8:
            avg_8h = sum(hist_rates[:8]) / 8
        elif hist_rates:
            avg_8h = sum(hist_rates) / len(hist_rates)

        # Тренд (последние 5 vs предыдущие 5)
        trend = "stable"
        if len(hist_rates) >= 10:
            recent_avg = sum(hist_rates[:5]) / 5
            older_avg = sum(hist_rates[5:10]) / 5
            diff = recent_avg - older_avg
            if diff > 0.0001:  # funding растёт
                trend = "increasing"
            elif diff < -0.0001:
                trend = "decreasing"

        # Подряд положительные/отрицательные
        consec_pos = 0
        consec_neg = 0
        for r in hist_rates:
            if r > 0:
                consec_pos += 1
            else:
                break
        for r in hist_rates:
            if r < 0:
                consec_neg += 1
            else:
                break

        # Сигнал — многоуровневый
        if rate_pct > 0.1:
            signal = "extreme_long"     # лонги ОЧЕНЬ перегреты
        elif rate_pct > 0.05:
            signal = "high_long"        # лонги перегреты
        elif rate_pct < -0.1:
            signal = "extreme_short"    # шорты ОЧЕНЬ перегреты
        elif rate_pct < -0.05:
            signal = "high_short"       # шорты перегреты
        else:
            signal = "neutral"

        # Усиление сигнала если тренд в ту же сторону
        if signal in ("high_long", "extreme_long") and trend == "increasing":
            signal = "extreme_long"  # усиливаем
        if signal in ("high_short", "extreme_short") and trend == "decreasing":
            signal = "extreme_short"

        # Countdown до следующего settlement
        now_h = time.gmtime().tm_hour
        next_settle = 8 * ((now_h // 8) + 1)  # 0, 8, 16 UTC
        countdown_h = (next_settle - now_h) % 24

        result = {
            "rate": rate,
            "rate_pct": round(rate_pct, 4),
            "annualized": round(annualized, 2),
            "signal": signal,
            "mark_price": data.get("mark_price", 0),
            "countdown_h": countdown_h,
            "history": history[:10],
            "avg_8h": round(avg_8h * 100, 4),  # в %
            "trend": trend,
            "consecutive_positive": consec_pos,
            "consecutive_negative": consec_neg,
        }
        return self._set_cache(key, result)

    def _empty_funding(self) -> dict:
        return {
            "rate": 0, "rate_pct": 0, "annualized": 0, "signal": "neutral",
            "mark_price": 0, "countdown_h": 0, "history": [],
            "avg_8h": 0, "trend": "stable",
            "consecutive_positive": 0, "consecutive_negative": 0,
        }

    # ══════════════════════════════════════════════════════════
    #  OPEN INTEREST
    # ══════════════════════════════════════════════════════════

    def get_oi(self, pair: str) -> dict:
        """
        Open Interest — текущий + API history + анализ.

        Returns:
        - oi_usdt: текущий OI в USDT
        - oi_signal: "rising" / "falling" / "flat" / "spike_up" / "spike_down"
        - change_1h_pct: изменение OI за ~1 час (%)
        - change_4h_pct: изменение за ~4 часа
        - change_24h_pct: изменение за 24 часа
        - history: последние 20 точек OI
        - divergence: "bullish_div" / "bearish_div" / None — OI vs цена
        """
        key = f"oi_{pair}"
        if self._is_fresh(key):
            return self._cache[key]

        # Текущий OI
        try:
            oi_now = self.exchange.get_open_interest(pair)
        except Exception as e:
            log.debug(f"OI failed {pair}: {e}")
            return self._set_cache(key, self._empty_oi())

        # OI история с API (5m interval)
        oi_history = []
        try:
            oi_hist_raw = self.exchange.get_oi_history(pair, period="5m", limit=100)
            if oi_hist_raw:
                oi_history = oi_hist_raw  # [{oi, ts}, ...]
        except Exception as e:
            log.debug(f"OI history API failed {pair}: {e}")

        # Snapshot для внутреннего трекинга
        snap_key = pair
        if snap_key not in self._oi_snapshots:
            self._oi_snapshots[snap_key] = []
        self._oi_snapshots[snap_key].append({"oi": oi_now, "ts": time.time()})
        self._oi_snapshots[snap_key] = self._oi_snapshots[snap_key][-200:]

        # Рассчитываем изменения через API историю или snapshots
        hist_values = [h.get("oi", 0) for h in oi_history] if oi_history else []

        change_1h = 0.0
        change_4h = 0.0
        change_24h = 0.0

        if hist_values:
            # API history (5m interval): 12 = 1h, 48 = 4h, 288 = 24h
            if len(hist_values) >= 12:
                old = hist_values[-12]
                change_1h = (oi_now - old) / old * 100 if old > 0 else 0
            if len(hist_values) >= 48:
                old = hist_values[-48]
                change_4h = (oi_now - old) / old * 100 if old > 0 else 0
            if len(hist_values) >= 100:
                old = hist_values[-1]  # самый старый
                change_24h = (oi_now - old) / old * 100 if old > 0 else 0
        else:
            # Fallback на внутренние snapshots
            snaps = self._oi_snapshots.get(snap_key, [])
            now_ts = time.time()
            for target_sec, attr_name in [(3600, "1h"), (14400, "4h"), (86400, "24h")]:
                closest = None
                for s in reversed(snaps):
                    age = now_ts - s["ts"]
                    if age >= target_sec * 0.8:
                        closest = s
                        break
                if closest and closest["oi"] > 0:
                    change = (oi_now - closest["oi"]) / closest["oi"] * 100
                    if attr_name == "1h":
                        change_1h = change
                    elif attr_name == "4h":
                        change_4h = change
                    else:
                        change_24h = change

        # Определяем сигнал
        if change_1h > 5:
            oi_signal = "spike_up"      # резкий рост OI
        elif change_1h < -5:
            oi_signal = "spike_down"    # резкое падение OI
        elif change_4h > 3:
            oi_signal = "rising"
        elif change_4h < -3:
            oi_signal = "falling"
        else:
            oi_signal = "flat"

        result = {
            "oi_usdt": oi_now,
            "oi_signal": oi_signal,
            "change_1h_pct": round(change_1h, 2),
            "change_4h_pct": round(change_4h, 2),
            "change_24h_pct": round(change_24h, 2),
            "history": oi_history[-20:] if oi_history else [],
        }
        return self._set_cache(key, result)

    def _empty_oi(self) -> dict:
        return {
            "oi_usdt": 0, "oi_signal": "flat",
            "change_1h_pct": 0, "change_4h_pct": 0, "change_24h_pct": 0,
            "history": [],
        }

    # ══════════════════════════════════════════════════════════
    #  OI DIVERGENCE (OI vs Price)
    # ══════════════════════════════════════════════════════════

    def get_oi_divergence(self, pair: str, price_now: float,
                          price_prev: float) -> str | None:
        """
        OI-Price дивергенция — мощный сигнал разворота.

        - Цена растёт + OI падает = bearish divergence (ликвидности уходят)
        - Цена падает + OI растёт = bullish divergence (новые позиции contra)
        - Цена растёт + OI растёт = подтверждение тренда (healthy)
        - Цена падает + OI падает = капитуляция
        """
        oi_data = self.get_oi(pair)
        oi_change = oi_data.get("change_1h_pct", 0)

        if price_prev <= 0:
            return None

        price_change = (price_now - price_prev) / price_prev * 100

        # Дивергенции
        if price_change > 1.0 and oi_change < -2.0:
            return "bearish_divergence"  # цена вверх, OI падает — слабый рост
        elif price_change < -1.0 and oi_change > 2.0:
            return "bullish_divergence"  # цена вниз, OI растёт — набирают позиции
        elif price_change > 1.0 and oi_change > 2.0:
            return "trend_confirmed"     # и цена и OI растут — здоровый тренд
        elif price_change < -1.0 and oi_change < -2.0:
            return "capitulation"        # всё падает — капитуляция, скоро дно?

        return None

    # ══════════════════════════════════════════════════════════
    #  LONG/SHORT RATIO
    # ══════════════════════════════════════════════════════════

    def get_long_short_ratio(self, pair: str) -> dict:
        """
        Long/Short Ratio — перевес позиций.

        Returns:
        - long_pct: % лонгов
        - short_pct: % шортов
        - ratio: long/short (>1 = больше лонгов)
        - signal: "crowded_long" / "crowded_short" / "balanced"
        - contrarian: "short" / "long" / None — контртрендовый сигнал
        """
        key = f"lsr_{pair}"
        if self._is_fresh(key):
            return self._cache[key]

        try:
            data = self.exchange.get_long_short_ratio(pair)
        except Exception as e:
            log.debug(f"L/S ratio failed {pair}: {e}")
            return self._set_cache(key, {
                "long_pct": 50, "short_pct": 50, "ratio": 1.0,
                "signal": "balanced", "contrarian": None
            })

        long_pct = data.get("long_account", 50)
        short_pct = data.get("short_account", 50)
        ratio = long_pct / short_pct if short_pct > 0 else 1.0

        # Сигналы
        if ratio > 2.0:
            signal = "crowded_long"
            contrarian = "short"    # все в лонгах → скоро squeeze вниз
        elif ratio > 1.5:
            signal = "leaning_long"
            contrarian = None
        elif ratio < 0.5:
            signal = "crowded_short"
            contrarian = "long"     # все в шортах → скоро squeeze вверх
        elif ratio < 0.67:
            signal = "leaning_short"
            contrarian = None
        else:
            signal = "balanced"
            contrarian = None

        result = {
            "long_pct": round(long_pct, 1),
            "short_pct": round(short_pct, 1),
            "ratio": round(ratio, 3),
            "signal": signal,
            "contrarian": contrarian,
        }
        return self._set_cache(key, result)

    # ══════════════════════════════════════════════════════════
    #  TAKER BUY/SELL VOLUME
    # ══════════════════════════════════════════════════════════

    def get_taker_volume(self, pair: str) -> dict:
        """
        Taker Buy/Sell Volume — реальное давление на рынке.
        Taker buy = маркет-ордера на покупку = агрессивные покупатели.

        Returns:
        - buy_vol: объём taker buy (USDT)
        - sell_vol: объём taker sell (USDT)
        - ratio: buy/sell (>1 = покупатели агрессивнее)
        - delta: buy - sell
        - pressure: "buy_pressure" / "sell_pressure" / "neutral"
        - intensity: "strong" / "moderate" / "weak"
        """
        key = f"taker_{pair}"
        if self._is_fresh(key):
            return self._cache[key]

        try:
            data = self.exchange.get_taker_buy_sell_volume(pair, period="5m", limit=12)
        except Exception as e:
            log.debug(f"Taker volume failed {pair}: {e}")
            return self._set_cache(key, self._empty_taker())

        if not data:
            return self._set_cache(key, self._empty_taker())

        # Суммируем за последний час (12 × 5m)
        buy_vol = sum(d.get("buy_vol", 0) for d in data)
        sell_vol = sum(d.get("sell_vol", 0) for d in data)
        total = buy_vol + sell_vol

        ratio = buy_vol / sell_vol if sell_vol > 0 else 1.0
        delta = buy_vol - sell_vol

        # Pressure
        if ratio > 1.3:
            pressure = "buy_pressure"
        elif ratio < 0.77:
            pressure = "sell_pressure"
        else:
            pressure = "neutral"

        # Intensity — смотрим на последние 3 периода vs предыдущие 9
        if len(data) >= 12:
            recent_buy = sum(d.get("buy_vol", 0) for d in data[:3])
            recent_sell = sum(d.get("sell_vol", 0) for d in data[:3])
            older_buy = sum(d.get("buy_vol", 0) for d in data[3:]) / 3  # avg per 3 periods
            older_sell = sum(d.get("sell_vol", 0) for d in data[3:]) / 3
            recent_total = recent_buy + recent_sell
            older_total = older_buy + older_sell

            if older_total > 0 and recent_total / older_total > 2.0:
                intensity = "strong"    # резкий всплеск активности
            elif older_total > 0 and recent_total / older_total > 1.3:
                intensity = "moderate"
            else:
                intensity = "weak"
        else:
            intensity = "weak"

        result = {
            "buy_vol": round(buy_vol, 2),
            "sell_vol": round(sell_vol, 2),
            "ratio": round(ratio, 3),
            "delta": round(delta, 2),
            "pressure": pressure,
            "intensity": intensity,
        }
        return self._set_cache(key, result)

    def _empty_taker(self) -> dict:
        return {
            "buy_vol": 0, "sell_vol": 0, "ratio": 1.0, "delta": 0,
            "pressure": "neutral", "intensity": "weak",
        }

    # ══════════════════════════════════════════════════════════
    #  LIQUIDATIONS
    # ══════════════════════════════════════════════════════════

    def get_liquidations(self, pair: str) -> dict:
        """
        Ликвидации — каскады, доминация стороны.

        Returns:
        - recent: список последних ликвидаций
        - long_liq_vol: объём ликвидаций лонгов (USDT)
        - short_liq_vol: объём ликвидаций шортов (USDT)
        - total_vol: общий объём
        - dominant_side: "long" / "short" / "balanced"
        - cascade_risk: bool — риск каскадных ликвидаций
        - cascade_direction: "down" / "up" / None — если каскад, в какую сторону
        - largest_liq: самая крупная ликвидация
        - liq_density: кол-во ликвидаций / минуту (интенсивность)
        """
        key = f"liq_{pair}"
        if self._is_fresh(key):
            return self._cache[key]

        try:
            liqs = self.exchange.get_liquidations(pair)
        except Exception as e:
            log.debug(f"Liquidations failed {pair}: {e}")
            return self._set_cache(key, self._empty_liqs())

        if not liqs:
            return self._set_cache(key, self._empty_liqs())

        # Объёмы по сторонам
        long_vol = sum(l["qty"] * l["price"] for l in liqs if l.get("side") == "sell")
        short_vol = sum(l["qty"] * l["price"] for l in liqs if l.get("side") == "buy")
        total = long_vol + short_vol

        # Доминация
        if total > 0:
            if long_vol > short_vol * 2:
                dominant = "long"
            elif short_vol > long_vol * 2:
                dominant = "short"
            else:
                dominant = "balanced"
        else:
            dominant = "balanced"

        # Каскадный риск
        cascade = False
        cascade_dir = None

        if total > 500_000:
            cascade = True
            cascade_dir = "down" if dominant == "long" else "up" if dominant == "short" else None

        # Усиление: если ликвидации ускоряются
        if len(liqs) >= 10:
            ts_list = [l.get("ts", 0) for l in liqs if l.get("ts", 0) > 0]
            if len(ts_list) >= 2:
                time_span = (max(ts_list) - min(ts_list)) / 1000  # ms → sec
                if time_span > 0:
                    density = len(liqs) / (time_span / 60)  # ликвидаций/мин
                else:
                    density = 0
                if density > 5:
                    cascade = True
            else:
                density = 0
        else:
            density = 0

        # Крупнейшая ликвидация
        largest = None
        if liqs:
            largest_item = max(liqs, key=lambda l: l.get("qty", 0) * l.get("price", 0))
            largest = {
                "price": largest_item.get("price", 0),
                "qty": largest_item.get("qty", 0),
                "value_usdt": round(largest_item.get("qty", 0) * largest_item.get("price", 0), 2),
                "side": "long" if largest_item.get("side") == "sell" else "short",
            }

        # Сохраняем для истории
        hist_key = pair
        if hist_key not in self._liq_history:
            self._liq_history[hist_key] = []
        self._liq_history[hist_key].append({
            "long_vol": long_vol, "short_vol": short_vol,
            "total": total, "ts": time.time()
        })
        self._liq_history[hist_key] = self._liq_history[hist_key][-50:]

        result = {
            "recent": liqs[-10:],
            "long_liq_vol": round(long_vol, 2),
            "short_liq_vol": round(short_vol, 2),
            "total_vol": round(total, 2),
            "dominant_side": dominant,
            "cascade_risk": cascade,
            "cascade_direction": cascade_dir,
            "largest_liq": largest,
            "liq_density": round(density, 1),
        }
        return self._set_cache(key, result)

    def _empty_liqs(self) -> dict:
        return {
            "recent": [], "long_liq_vol": 0, "short_liq_vol": 0,
            "total_vol": 0, "dominant_side": "balanced",
            "cascade_risk": False, "cascade_direction": None,
            "largest_liq": None, "liq_density": 0,
        }

    # ══════════════════════════════════════════════════════════
    #  COMPOSITE ANALYSIS
    # ══════════════════════════════════════════════════════════

    def get_full_picture(self, pair: str) -> dict:
        """
        Полная картина деривативов + агрегированный сигнал.

        Returns всё из отдельных методов +
        - composite_signal: "bullish" / "bearish" / "neutral"
        - composite_score: -100 to +100
        - composite_reasons: [str]
        """
        funding = self.get_funding(pair)
        oi = self.get_oi(pair)
        lsr = self.get_long_short_ratio(pair)
        taker = self.get_taker_volume(pair)
        liqs = self.get_liquidations(pair)

        # ── Composite scoring ────────────────────────────
        score = 0
        reasons = []

        # Funding — контртрендовый
        f_signal = funding.get("signal", "neutral")
        if f_signal == "extreme_long":
            score -= 20  # перегрет лонг → bearish
            reasons.append("Funding extreme long (-20)")
        elif f_signal == "extreme_short":
            score += 20  # перегрет шорт → bullish
            reasons.append("Funding extreme short (+20)")
        elif f_signal == "high_long":
            score -= 10
            reasons.append("Funding high long (-10)")
        elif f_signal == "high_short":
            score += 10
            reasons.append("Funding high short (+10)")

        # OI — тренд
        oi_sig = oi.get("oi_signal", "flat")
        if oi_sig == "spike_up":
            score += 10  # новые позиции = подтверждение
            reasons.append("OI spike up (+10)")
        elif oi_sig == "spike_down":
            score -= 10  # позиции закрываются = ослабление
            reasons.append("OI spike down (-10)")
        elif oi_sig == "rising":
            score += 5
            reasons.append("OI rising (+5)")
        elif oi_sig == "falling":
            score -= 5
            reasons.append("OI falling (-5)")

        # Long/Short Ratio — контртрендовый
        lsr_sig = lsr.get("signal", "balanced")
        if lsr_sig == "crowded_long":
            score -= 15  # все в лонгах → bearish
            reasons.append("Crowded long (-15)")
        elif lsr_sig == "crowded_short":
            score += 15
            reasons.append("Crowded short (+15)")

        # Taker Volume
        t_pressure = taker.get("pressure", "neutral")
        t_intensity = taker.get("intensity", "weak")
        if t_pressure == "buy_pressure":
            pts = 15 if t_intensity == "strong" else 10 if t_intensity == "moderate" else 5
            score += pts
            reasons.append(f"Taker buy pressure +{pts}")
        elif t_pressure == "sell_pressure":
            pts = 15 if t_intensity == "strong" else 10 if t_intensity == "moderate" else 5
            score -= pts
            reasons.append(f"Taker sell pressure -{pts}")

        # Ликвидации — каскадный эффект
        if liqs.get("cascade_risk"):
            cascade_dir = liqs.get("cascade_direction")
            if cascade_dir == "down":
                score -= 20  # каскад ликвидаций лонгов → bearish
                reasons.append("Liq cascade down (-20)")
            elif cascade_dir == "up":
                score += 20
                reasons.append("Liq cascade up (+20)")
        else:
            dom = liqs.get("dominant_side", "balanced")
            if dom == "long":
                score -= 10
                reasons.append("Long liqs dominant (-10)")
            elif dom == "short":
                score += 10
                reasons.append("Short liqs dominant (+10)")

        # Определяем сигнал
        if score >= 25:
            composite_signal = "bullish"
        elif score <= -25:
            composite_signal = "bearish"
        else:
            composite_signal = "neutral"

        return {
            "pair": pair,
            "funding": funding,
            "oi": oi,
            "long_short_ratio": lsr,
            "taker_volume": taker,
            "liquidations": liqs,
            "composite_signal": composite_signal,
            "composite_score": score,
            "composite_reasons": reasons,
        }

    # ══════════════════════════════════════════════════════════
    #  FUNDING ARB HELPER
    # ══════════════════════════════════════════════════════════

    def get_top_funding_pairs(self, pairs: list[str], min_rate_pct: float = 0.03) -> list[dict]:
        """
        Найти пары с самым высоким funding для арбитража.
        Сортировка по абсолютному значению funding rate.

        Returns: [{pair, rate_pct, annualized, signal, direction}]
        direction: "short" (для положительного funding) / "long" (для отрицательного)
        """
        results = []
        for pair in pairs:
            f = self.get_funding(pair)
            rate_pct = abs(f.get("rate_pct", 0))
            if rate_pct >= min_rate_pct:
                results.append({
                    "pair": pair,
                    "rate_pct": f["rate_pct"],
                    "annualized": f["annualized"],
                    "signal": f["signal"],
                    "direction": "short" if f["rate_pct"] > 0 else "long",
                })

        results.sort(key=lambda x: abs(x["rate_pct"]), reverse=True)
        return results
