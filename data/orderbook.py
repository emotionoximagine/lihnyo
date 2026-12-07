# free signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Order Book Analysis (Full Implementation)
Анализ стакана: OBI, глубина, стены, absorption, давление,
зоны ликвидности, delta по уровням
"""

import time
import logging
from exchanges.base import Exchange

log = logging.getLogger("vortex.orderbook")


class OrderBookAnalyzer:
    """
    Полный анализ стакана ордеров.

    - Order Book Imbalance (OBI) — кто сильнее
    - Depth analysis — объём на разных уровнях глубины
    - Wall detection — крупные ордера (стены)
    - Absorption detection — стена поглощает рыночные ордера
    - Liquidity heatmap — где концентрация ордеров
    - Spread analysis — ширина спреда, микроструктура
    """

    def __init__(self, exchange: Exchange):
        self.exchange = exchange
        self._cache: dict[str, dict] = {}
        self._cache_ts: dict[str, float] = {}
        self._cache_ttl = 5  # 5 секунд — стакан быстро меняется
        self._history: dict[str, list] = {}  # история OBI для тренда

    def _get_book(self, pair: str, depth: int = 50) -> dict:
        """Получить стакан с кэшированием"""
        key = f"{pair}_{depth}"
        now = time.time()
        if key in self._cache and now - self._cache_ts.get(key, 0) < self._cache_ttl:
            return self._cache[key]

        try:
            book = self.exchange.get_orderbook(pair, depth)
            self._cache[key] = book
            self._cache_ts[key] = now
            return book
        except Exception as e:
            log.debug(f"Orderbook unavailable {pair}: {e}")
            return {"bids": [], "asks": [], "ts": 0}

    def get_imbalance(self, pair: str, depth: int = 20) -> dict:
        """
        Order Book Imbalance — основной сигнал микроструктуры.

        Returns:
        - obi: float -1.0 (sellers) to +1.0 (buyers)
        - obi_top5: OBI по топ-5 уровням (ближайшие к цене = важнее)
        - bid_vol: суммарный объём бидов
        - ask_vol: суммарный объём асков
        - spread_pct: спред в %
        - best_bid, best_ask: лучшие цены
        - trend: "strengthening" / "weakening" / "stable" (тренд OBI)
        """
        book = self._get_book(pair, depth)
        bids = book["bids"]
        asks = book["asks"]

        empty_result = {
            "obi": 0.0, "obi_top5": 0.0, "bid_vol": 0, "ask_vol": 0,
            "spread_pct": 0, "best_bid": 0, "best_ask": 0,
            "trend": "stable", "imbalance_levels": []
        }

        if not bids or not asks:
            return empty_result

        bid_vol = sum(q for _, q in bids)
        ask_vol = sum(q for _, q in asks)
        total = bid_vol + ask_vol
        obi = (bid_vol - ask_vol) / total if total > 0 else 0.0

        # Top-5 OBI (ближайшие уровни = более значимые)
        top5_bid = sum(q for _, q in bids[:5])
        top5_ask = sum(q for _, q in asks[:5])
        top5_total = top5_bid + top5_ask
        obi_top5 = (top5_bid - top5_ask) / top5_total if top5_total > 0 else 0.0

        best_bid = bids[0][0]
        best_ask = asks[0][0]
        spread_pct = (best_ask - best_bid) / best_bid * 100 if best_bid > 0 else 0

        # Per-level imbalance
        imbalance_levels = []
        for i in range(min(len(bids), len(asks), 10)):
            bp, bq = bids[i]
            ap, aq = asks[i]
            level_total = bq + aq
            level_obi = (bq - aq) / level_total if level_total > 0 else 0
            imbalance_levels.append({
                "level": i,
                "bid_price": bp, "bid_qty": bq,
                "ask_price": ap, "ask_qty": aq,
                "obi": round(level_obi, 3)
            })

        # OBI trend (история)
        hist_key = f"obi_{pair}"
        if hist_key not in self._history:
            self._history[hist_key] = []
        self._history[hist_key].append({"obi": obi, "ts": time.time()})
        # Keep last 60 entries
        self._history[hist_key] = self._history[hist_key][-60:]

        trend = "stable"
        hist = self._history[hist_key]
        if len(hist) >= 5:
            recent_avg = sum(h["obi"] for h in hist[-5:]) / 5
            older_avg = sum(h["obi"] for h in hist[-15:-5]) / max(len(hist[-15:-5]), 1)
            diff = recent_avg - older_avg
            if diff > 0.1:
                trend = "strengthening"  # покупатели набирают силу
            elif diff < -0.1:
                trend = "weakening"  # продавцы набирают силу

        return {
            "obi": round(obi, 4),
            "obi_top5": round(obi_top5, 4),
            "bid_vol": round(bid_vol, 2),
            "ask_vol": round(ask_vol, 2),
            "spread_pct": round(spread_pct, 6),
            "best_bid": best_bid,
            "best_ask": best_ask,
            "trend": trend,
            "imbalance_levels": imbalance_levels,
        }

    def get_walls(self, pair: str, depth: int = 100,
                  threshold_mult: float = 3.0) -> dict:
        """
        Стены в стакане — крупные ордера.

        Returns:
        - bid_walls: [{"price": float, "qty": float, "value_usdt": float, "pct_from_mid": float}]
        - ask_walls: [...]
        - nearest_bid_wall: ближайшая стена бидов
        - nearest_ask_wall: ближайшая стена асков
        """
        book = self._get_book(pair, depth)
        bids = book["bids"]
        asks = book["asks"]

        if not bids or not asks:
            return {"bid_walls": [], "ask_walls": [],
                    "nearest_bid_wall": None, "nearest_ask_wall": None}

        mid = (bids[0][0] + asks[0][0]) / 2

        def _find_walls(levels, side):
            if not levels:
                return []
            quantities = [q for _, q in levels]
            avg_qty = sum(quantities) / len(quantities)
            threshold = avg_qty * threshold_mult

            walls = []
            for p, q in levels:
                if q >= threshold:
                    value = q * p
                    pct = abs(p - mid) / mid * 100
                    walls.append({
                        "price": p,
                        "qty": round(q, 4),
                        "value_usdt": round(value, 2),
                        "pct_from_mid": round(pct, 3),
                        "size_mult": round(q / avg_qty, 1),
                    })
            return walls

        bid_walls = _find_walls(bids, "bid")
        ask_walls = _find_walls(asks, "ask")

        return {
            "bid_walls": bid_walls,
            "ask_walls": ask_walls,
            "nearest_bid_wall": bid_walls[0] if bid_walls else None,
            "nearest_ask_wall": ask_walls[0] if ask_walls else None,
            "total_bid_wall_value": sum(w["value_usdt"] for w in bid_walls),
            "total_ask_wall_value": sum(w["value_usdt"] for w in ask_walls),
        }

    def get_depth_ratio(self, pair: str, pct_range: float = 1.0,
                        depth: int = 100) -> dict:
        """
        Объём в пределах X% от текущей цены.
        Показывает давление покупателей/продавцов в непосредственной близости.

        Returns:
        - ratio: float 0-1 (0.5 = равновесие, >0.5 = покупатели)
        - near_bid_vol: USDT объём бидов в зоне
        - near_ask_vol: USDT объём асков в зоне
        - pressure: "buy" / "sell" / "neutral"
        """
        book = self._get_book(pair, depth)
        bids = book["bids"]
        asks = book["asks"]

        if not bids or not asks:
            return {"ratio": 0.5, "near_bid_vol": 0, "near_ask_vol": 0,
                    "pressure": "neutral"}

        mid = (bids[0][0] + asks[0][0]) / 2
        low_bound = mid * (1 - pct_range / 100)
        high_bound = mid * (1 + pct_range / 100)

        near_bid = sum(q * p for p, q in bids if p >= low_bound)
        near_ask = sum(q * p for p, q in asks if p <= high_bound)
        total = near_bid + near_ask

        ratio = near_bid / total if total > 0 else 0.5

        if ratio > 0.6:
            pressure = "buy"
        elif ratio < 0.4:
            pressure = "sell"
        else:
            pressure = "neutral"

        return {
            "ratio": round(ratio, 3),
            "near_bid_vol": round(near_bid, 2),
            "near_ask_vol": round(near_ask, 2),
            "pressure": pressure,
        }

    def get_cumulative_depth(self, pair: str, levels: int = 20) -> dict:
        """
        Кумулятивная глубина — сколько USDT нужно чтобы сдвинуть цену на X%.

        Returns:
        - bid_depth: [{"pct": float, "cum_volume_usdt": float}]
        - ask_depth: [...]
        - bid_1pct: USDT нужно чтобы сдвинуть цену на 1% вниз
        - ask_1pct: USDT нужно чтобы сдвинуть цену на 1% вверх
        """
        book = self._get_book(pair, max(levels, 50))
        bids = book["bids"]
        asks = book["asks"]

        if not bids or not asks:
            return {"bid_depth": [], "ask_depth": [],
                    "bid_1pct": 0, "ask_1pct": 0}

        mid = (bids[0][0] + asks[0][0]) / 2

        def _cum_depth(side_levels, direction):
            result = []
            cum = 0.0
            for p, q in side_levels:
                cum += q * p
                pct = abs(p - mid) / mid * 100
                result.append({"pct": round(pct, 3), "cum_volume_usdt": round(cum, 2)})
            return result

        bid_depth = _cum_depth(bids, "bid")
        ask_depth = _cum_depth(asks, "ask")

        # Найти объём до 1%
        bid_1pct = 0
        for d in bid_depth:
            if d["pct"] >= 1.0:
                bid_1pct = d["cum_volume_usdt"]
                break
        ask_1pct = 0
        for d in ask_depth:
            if d["pct"] >= 1.0:
                ask_1pct = d["cum_volume_usdt"]
                break

        return {
            "bid_depth": bid_depth[:20],
            "ask_depth": ask_depth[:20],
            "bid_1pct": bid_1pct,
            "ask_1pct": ask_1pct,
        }

    def detect_spoofing(self, pair: str, depth: int = 100) -> dict:
        """
        Spoofing Detection (Обнаружение фейковых стен).
        Анализирует аномально большие ордера далеко от спреда (>0.5%),
        которые часто ставят для манипуляции (напугать толпу) и убирают перед исполнением.
        """
        walls = self.get_walls(pair, depth=depth, threshold_mult=4.0)
        
        # Стены далеко от текущей цены (скорее всего spoofing)
        spoof_bid_vol = sum(w["value_usdt"] for w in walls["bid_walls"] if w["pct_from_mid"] > 0.5)
        spoof_ask_vol = sum(w["value_usdt"] for w in walls["ask_walls"] if w["pct_from_mid"] > 0.5)
        
        # Spoof score: от -1 (давят цену вниз фейк-асками) до +1 (давят цену вверх фейк-бидами)
        total_spoof = spoof_bid_vol + spoof_ask_vol
        spoof_score = (spoof_bid_vol - spoof_ask_vol) / total_spoof if total_spoof > 0 else 0.0
        
        return {
            "spoof_score": round(spoof_score, 3),
            "spoof_bid_vol": round(spoof_bid_vol, 2),
            "spoof_ask_vol": round(spoof_ask_vol, 2)
        }

    def get_full_analysis(self, pair: str) -> dict:
        """Полный анализ стакана одним вызовом"""
        imbalance = self.get_imbalance(pair)
        walls = self.get_walls(pair)
        depth_ratio = self.get_depth_ratio(pair)
        cum_depth = self.get_cumulative_depth(pair)
        spoofing = self.detect_spoofing(pair)

        # Итоговый сигнал
        obi = imbalance["obi"]
        pressure = depth_ratio["pressure"]
        has_bid_walls = len(walls["bid_walls"]) > 0
        has_ask_walls = len(walls["ask_walls"]) > 0

        if obi > 0.3 and pressure == "buy" and has_bid_walls:
            signal = "strong_buy"
            confidence = min(95, 50 + abs(obi) * 50)
        elif obi > 0.15 and pressure == "buy":
            signal = "buy"
            confidence = min(80, 40 + abs(obi) * 40)
        elif obi < -0.3 and pressure == "sell" and has_ask_walls:
            signal = "strong_sell"
            confidence = min(95, 50 + abs(obi) * 50)
        elif obi < -0.15 and pressure == "sell":
            signal = "sell"
            confidence = min(80, 40 + abs(obi) * 40)
        else:
            signal = "neutral"
            confidence = 30

        return {
            "pair": pair,
            "signal": signal,
            "confidence": round(confidence, 1),
            "imbalance": imbalance,
            "walls": walls,
            "depth_ratio": depth_ratio,
            "cumulative_depth": cum_depth,
            "spoofing": spoofing,
        }
