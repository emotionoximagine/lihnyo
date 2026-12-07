# free signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Scalping Strategy (Full Implementation)
Быстрые микро-сделки на основе Order Flow и микроструктуры.

Логика:
1. OBI сильный (>0.3) → направление определено стаканом
2. VWAP deviation — цена отклонилась от VWAP → отскок
3. Micro-momentum — последние 3 свечи в одном направлении
4. Taker volume — агрессивные покупатели/продавцы
5. Маленькие TP (0.1-0.3%), жёсткие SL

Работает в VOLATILE и RANGING режимах с хорошей ликвидностью.
"""

import logging
from exchanges.base import Kline
from data import indicators as ind

log = logging.getLogger("vortex.strategy.scalping")


class ScalpingStrategy:
    """
    Scalping — микро-сделки на order flow.

    Преимущества:
    - Не зависит от тренда — работает на микроструктуре
    - Быстрый вход/выход = меньше рисков от неожиданных движений
    - Высокая частота = статистическое преимущество

    Риски:
    - Нужен маленький спред (проверяем)
    - Комиссия съедает профит если TP слишком маленький
    - Slippage на малоликвидных парах
    """

    def __init__(self, engine, config: dict):
        self.engine = engine
        self.obi_threshold = config.get("obi_threshold", 0.3)
        self.target_pct = config.get("target_pct", 0.15)

    def analyze(self, pair: str, klines: list[Kline], regime_info: dict) -> dict | None:
        """Анализ пары для скальпинга"""
        if len(klines) < 30:
            return None

        price = klines[-1].close

        # ═══════════════════════════════════════════════
        #  1. Спред — если слишком широкий, не скальпим
        # ═══════════════════════════════════════════════

        try:
            obi_data = self.engine.orderbook.get_imbalance(pair)
        except Exception:
            return None

        spread_pct = obi_data.get("spread_pct", 0)
        if spread_pct > 0.05:  # спред > 0.05% — слишком дорого скальпить
            return None

        obi = obi_data.get("obi", 0)
        obi_top5 = obi_data.get("obi_top5", 0)
        obi_trend = obi_data.get("trend", "stable")

        # ═══════════════════════════════════════════════
        #  2. Scoring
        # ═══════════════════════════════════════════════

        long_score = 0
        short_score = 0
        long_reasons = []
        short_reasons = []

        # ── OBI (основной сигнал) ────────────────────

        if obi > self.obi_threshold:
            long_score += 25
            long_reasons.append(f"OBI={obi:.2f}")
        elif obi > 0.15:
            long_score += 10
            long_reasons.append(f"OBI mild={obi:.2f}")

        if obi < -self.obi_threshold:
            short_score += 25
            short_reasons.append(f"OBI={obi:.2f}")
        elif obi < -0.15:
            short_score += 10
            short_reasons.append(f"OBI mild={obi:.2f}")

        # OBI Top-5 (ближайшие уровни = более надёжные)
        if obi_top5 > 0.4:
            long_score += 15
            long_reasons.append(f"OBI_top5={obi_top5:.2f}")
        elif obi_top5 < -0.4:
            short_score += 15
            short_reasons.append(f"OBI_top5={obi_top5:.2f}")

        # OBI trend
        if obi_trend == "strengthening" and obi > 0:
            long_score += 10
            long_reasons.append("OBI strengthening")
        elif obi_trend == "strengthening" and obi < 0:
            short_score += 10
            short_reasons.append("OBI strengthening")

        # ── VWAP deviation ───────────────────────────

        vwap_vals = ind.vwap(klines)
        if vwap_vals:
            vwap_now = vwap_vals[-1]
            vwap_dev = (price - vwap_now) / vwap_now * 100 if vwap_now > 0 else 0

            # Цена ниже VWAP → лонг (возврат к VWAP)
            if -0.5 < vwap_dev < -0.1:
                long_score += 15
                long_reasons.append(f"Below VWAP ({vwap_dev:.2f}%)")
            elif vwap_dev < -0.5:
                long_score += 10
                long_reasons.append(f"Far below VWAP ({vwap_dev:.2f}%)")

            # Цена выше VWAP → шорт (возврат к VWAP)
            if 0.1 < vwap_dev < 0.5:
                short_score += 15
                short_reasons.append(f"Above VWAP ({vwap_dev:.2f}%)")
            elif vwap_dev > 0.5:
                short_score += 10
                short_reasons.append(f"Far above VWAP ({vwap_dev:.2f}%)")

        # ── Micro-momentum (последние 3 свечи) ──────

        if len(klines) >= 4:
            last3 = klines[-3:]
            bull_count = sum(1 for k in last3 if k.close > k.open)
            bear_count = sum(1 for k in last3 if k.close < k.open)

            # 3 бычьих свечи подряд + OBI бычий = сильный momentum
            if bull_count == 3:
                long_score += 10
                long_reasons.append("3 bull candles")
            elif bear_count == 3:
                short_score += 10
                short_reasons.append("3 bear candles")

            # Ускорение: каждая свеча больше предыдущей
            bodies = [abs(k.close - k.open) for k in last3]
            if len(bodies) == 3 and bodies[2] > bodies[1] > bodies[0]:
                if last3[-1].close > last3[-1].open:
                    long_score += 5
                    long_reasons.append("Accelerating bull")
                else:
                    short_score += 5
                    short_reasons.append("Accelerating bear")

        # ── Taker volume ─────────────────────────────

        try:
            taker = self.engine.derivatives.get_taker_volume(pair)
            taker_ratio = taker.get("ratio", 1.0)
            taker_intensity = taker.get("intensity", "weak")

            if taker_ratio > 1.3:
                long_score += 10
                long_reasons.append(f"Taker buy {taker_ratio:.2f}")
            elif taker_ratio < 0.77:
                short_score += 10
                short_reasons.append(f"Taker sell {taker_ratio:.2f}")

            if taker_intensity == "strong":
                if taker_ratio > 1:
                    long_score += 5
                    long_reasons.append("Strong taker buy")
                else:
                    short_score += 5
                    short_reasons.append("Strong taker sell")
        except Exception:
            pass

        # ── Depth ratio (давление в стакане) ─────────

        try:
            depth = self.engine.orderbook.get_depth_ratio(pair, pct_range=0.3)
            ratio = depth.get("ratio", 0.5)
            if ratio > 0.6:
                long_score += 10
                long_reasons.append(f"Depth buy pressure ({ratio:.2f})")
            elif ratio < 0.4:
                short_score += 10
                short_reasons.append(f"Depth sell pressure ({ratio:.2f})")
        except Exception:
            pass

        # ── Trade flow (реалтайм trades) ─────────────

        try:
            flow = self.engine.market_data.get_trade_flow(pair, seconds=30)
            if flow["total_trades"] > 10:
                flow_delta = flow["delta"]
                if flow_delta > 0 and flow["big_buy"] > flow["big_sell"]:
                    long_score += 10
                    long_reasons.append(f"Flow delta +{flow_delta:.0f}")
                elif flow_delta < 0 and flow["big_sell"] > flow["big_buy"]:
                    short_score += 10
                    short_reasons.append(f"Flow delta {flow_delta:.0f}")
        except Exception:
            pass

        # ── Walls в стакане ──────────────────────────

        try:
            walls = self.engine.orderbook.get_walls(pair, depth=50)
            nearest_bid_wall = walls.get("nearest_bid_wall")
            nearest_ask_wall = walls.get("nearest_ask_wall")

            # Стена бидов близко = поддержка → лонг
            if nearest_bid_wall and nearest_bid_wall.get("pct_from_mid", 100) < 0.3:
                long_score += 5
                long_reasons.append("Bid wall near")

            # Стена асков близко = сопротивление → шорт
            if nearest_ask_wall and nearest_ask_wall.get("pct_from_mid", 100) < 0.3:
                short_score += 5
                short_reasons.append("Ask wall near")
        except Exception:
            pass

        # ═══════════════════════════════════════════════
        #  3. Определяем лучшую сторону
        # ═══════════════════════════════════════════════

        atr_vals = ind.atr(klines, 14)
        atr_now = atr_vals[-1] if atr_vals else 0

        if long_score >= short_score and long_score >= 60:
            return self._build_signal("long", price, atr_now, long_score,
                                      long_reasons, regime_info)

        if short_score > long_score and short_score >= 60:
            return self._build_signal("short", price, atr_now, short_score,
                                      short_reasons, regime_info)

        return None

    def _build_signal(self, side: str, price: float, atr_val: float,
                      score: int, reasons: list, regime_info: dict) -> dict:
        """Скальпинг сигнал с маленькими TP/SL"""

        # Скальпинг: маленькие TP, жёсткий SL
        target = price * (self.target_pct / 100)

        if side == "long":
            sl = price - atr_val * 0.5   # жёсткий SL = 0.5 ATR
            tp1 = price + target         # основной TP
            tp2 = price + target * 1.5   # расширенный
            tp3 = price + target * 2.5   # максимальный
        else:
            sl = price + atr_val * 0.5
            tp1 = price - target
            tp2 = price - target * 1.5
            tp3 = price - target * 2.5

        return {
            "side": side,
            "entry": price,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp3,
            "score": min(100, score),
            "strategy": "scalping",
            "regime": regime_info.get("regime", "unknown"),
            "atr": atr_val,
            "reasons": reasons,
        }
