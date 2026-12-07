# free signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX Feature Store — Память AI.

Хранит контекст рынка за скользящее окно (до 30 дней):
- Свечные данные (OHLCV) с индикаторами
- Режимы рынка (с transitions)
- Деривативы (OI, Funding, LSR)
- Результаты сделок (с полным контекстом)
- Cross-asset корреляции

AI использует эти данные чтобы ПОНИМАТЬ контекст,
а не просто реагировать на текущую свечу.

Persistence: всё сохраняется в d:\\VORTEX\\data_save\\features\\
"""

import os
import json
import time
import threading
import logging
from collections import defaultdict, deque
from typing import Optional

log = logging.getLogger("vortex.feature_store")


class FeatureStore:
    """
    Долгосрочная память бота.

    Хранит:
    1. Market snapshots — снимки рынка каждые N минут
    2. Regime history — переходы между режимами
    3. Trade context — полный контекст каждой сделки
    4. Performance windows — rolling performance по стратегиям
    5. Volatility regimes — исторические уровни волатильности

    Всё персистится на диск. При рестарте — загружается.
    """

    MAX_SNAPSHOTS = 4320      # 30 дней × 24h × 6 (каждые 10 минут)
    MAX_REGIME_HISTORY = 2000
    MAX_TRADE_CONTEXTS = 500
    SNAPSHOT_INTERVAL = 600   # 10 минут между снимками
    SAVE_INTERVAL = 300       # сохранять каждые 5 минут

    def __init__(self, data_dir: str = None):
        if data_dir is None:
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            data_dir = os.path.join(base, "data_save", "features")
        self._data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)

        self._lock = threading.RLock()

        # ── 1. Market Snapshots ──────────────────────────
        # Каждый snapshot: {ts, pair, price, atr, bbw, adx, rsi, vol_ratio,
        #                   obi, funding, oi_change, regime, ...}
        self._snapshots: dict[str, deque] = defaultdict(
            lambda: deque(maxlen=self.MAX_SNAPSHOTS))

        # ── 2. Regime History ────────────────────────────
        # {ts, pair, from_regime, to_regime, confidence, duration_in_prev}
        self._regime_history: deque = deque(maxlen=self.MAX_REGIME_HISTORY)
        self._current_regimes: dict[str, dict] = {}  # pair → {regime, since_ts}

        # ── 3. Trade Contexts ────────────────────────────
        # Полный контекст сделки: сигнал + рыночные условия при входе + при выходе
        self._trade_contexts: deque = deque(maxlen=self.MAX_TRADE_CONTEXTS)

        # ── 4. Performance Windows ───────────────────────
        # Rolling performance: strategy × regime → последние N сделок
        self._perf_windows: dict[str, list] = defaultdict(list)

        # ── 5. Volatility History ────────────────────────
        # ATR percentiles за 30 дней для адаптивного sizing
        self._vol_history: dict[str, deque] = defaultdict(
            lambda: deque(maxlen=self.MAX_SNAPSHOTS))

        # ── 6. Correlation Matrix ────────────────────────
        # Rolling correlation между парами (для portfolio risk)
        self._price_series: dict[str, deque] = defaultdict(
            lambda: deque(maxlen=500))

        # Timing
        self._last_snapshot_ts: dict[str, float] = {}
        self._last_save_ts = 0.0

        # Load from disk
        self._load()
        log.info(f"FeatureStore loaded: "
                 f"{sum(len(v) for v in self._snapshots.values())} snapshots, "
                 f"{len(self._trade_contexts)} trade contexts")

    # ══════════════════════════════════════════════════════════
    #  RECORD: вызывается из Engine на каждом скане
    # ══════════════════════════════════════════════════════════

    def record_snapshot(self, pair: str, data: dict) -> None:
        """
        Записать снимок рынка. Вызывается из Engine каждый скан.

        data должен содержать:
        - price, atr, bbw, adx, rsi, ema_slope, vol_ratio
        - obi, funding_rate, oi_change_1h, deriv_score
        - regime, regime_confidence
        - spoof_score
        """
        now = time.time()

        # Throttle: не чаще чем раз в SNAPSHOT_INTERVAL
        last = self._last_snapshot_ts.get(pair, 0)
        if now - last < self.SNAPSHOT_INTERVAL:
            return

        snapshot = {
            "ts": now,
            "pair": pair,
            **{k: v for k, v in data.items() if isinstance(v, (int, float, str, bool))}
        }

        with self._lock:
            self._snapshots[pair].append(snapshot)
            self._last_snapshot_ts[pair] = now

            # Обновить volatility history
            atr = data.get("atr", 0)
            price = data.get("price", 1)
            if atr > 0 and price > 0:
                self._vol_history[pair].append({
                    "ts": now,
                    "atr_pct": atr / price * 100
                })

            # Обновить price series для корреляций
            if price > 0:
                self._price_series[pair].append({
                    "ts": now, "price": price
                })

            # Track regime transitions
            self._track_regime(pair, data.get("regime", "unknown"), now,
                               data.get("regime_confidence", 0))

        # Auto-save
        if now - self._last_save_ts > self.SAVE_INTERVAL:
            self._save_async()

    def record_trade_context(self, trade: dict, market_context: dict) -> None:
        """
        Записать полный контекст сделки: что происходило при входе и выходе.

        trade: стандартный trade record из PositionTracker
        market_context: {
            entry_snapshot: {price, atr, regime, obi, ...},
            exit_snapshot: {price, atr, regime, obi, ...},
            market_before_24h: [...],  # snapshots за 24h до входа
        }
        """
        context = {
            "ts": time.time(),
            "trade": trade,
            "market": market_context,
        }

        with self._lock:
            self._trade_contexts.append(context)

            # Update performance window
            strategy = trade.get("strategy", "unknown")
            regime = trade.get("regime", "unknown")
            key = f"{strategy}|{regime}"
            self._perf_windows[key].append({
                "pnl": trade.get("pnl_pct", 0),
                "r": trade.get("r_multiple", 0),
                "score": trade.get("score", 0),
                "ts": time.time(),
            })
            # Keep last 50
            if len(self._perf_windows[key]) > 50:
                self._perf_windows[key] = self._perf_windows[key][-50:]

    # ══════════════════════════════════════════════════════════
    #  QUERY: AI использует для принятия решений
    # ══════════════════════════════════════════════════════════

    def get_recent_snapshots(self, pair: str, hours: float = 24) -> list[dict]:
        """Получить снимки за последние N часов."""
        cutoff = time.time() - hours * 3600
        with self._lock:
            snaps = self._snapshots.get(pair, deque())
            return [s for s in snaps if s.get("ts", 0) > cutoff]

    def get_regime_context(self, pair: str) -> dict:
        """
        Полный контекст текущего режима.

        Returns:
        - current_regime: str
        - duration_minutes: сколько минут в текущем режиме
        - prev_regime: предыдущий режим
        - regime_stability: 0-1 (как часто менялся за 24h)
        - regime_distribution_24h: {regime: pct} за 24h
        """
        with self._lock:
            current = self._current_regimes.get(pair, {})
            if not current:
                return {
                    "current_regime": "unknown",
                    "duration_minutes": 0,
                    "prev_regime": "unknown",
                    "regime_stability": 0.5,
                    "regime_distribution_24h": {},
                }

            now = time.time()
            duration = (now - current.get("since_ts", now)) / 60

            # Distribution за 24h
            cutoff_24h = now - 86400
            recent_transitions = [r for r in self._regime_history
                                  if r.get("pair") == pair and r.get("ts", 0) > cutoff_24h]

            # Stability: меньше переключений = больше stability
            transitions_24h = len(recent_transitions)
            stability = max(0.0, min(1.0, 1.0 - transitions_24h / 20))

            # Distribution: какой % времени в каждом режиме
            dist = {}
            snaps_24h = self.get_recent_snapshots(pair, 24)
            total = len(snaps_24h)
            if total > 0:
                for s in snaps_24h:
                    r = s.get("regime", "unknown")
                    dist[r] = dist.get(r, 0) + 1
                dist = {k: round(v / total * 100, 1) for k, v in dist.items()}

            prev_regime = "unknown"
            if recent_transitions:
                prev_regime = recent_transitions[-1].get("from_regime", "unknown")

            return {
                "current_regime": current.get("regime", "unknown"),
                "duration_minutes": round(duration, 1),
                "prev_regime": prev_regime,
                "regime_stability": round(stability, 2),
                "regime_distribution_24h": dist,
            }

    def get_volatility_percentile(self, pair: str) -> float:
        """
        Текущий ATR как percentile от 30-дневного диапазона.
        0.1 = очень низкая вола (10-й percentile)
        0.9 = очень высокая вола (90-й percentile)
        """
        with self._lock:
            vol_hist = list(self._vol_history.get(pair, []))

        if len(vol_hist) < 10:
            return 0.5  # недостаточно данных

        atrs = [v["atr_pct"] for v in vol_hist]
        current = atrs[-1]
        sorted_atrs = sorted(atrs)
        below = sum(1 for a in sorted_atrs if a <= current)
        return round(below / len(sorted_atrs), 3)

    def get_strategy_performance(self, strategy: str, regime: str,
                                  hours: float = 168) -> dict:
        """
        Rolling performance стратегии в режиме за последние N часов.

        Returns:
        - trades: кол-во сделок
        - winrate: %
        - avg_pnl: средний PnL
        - avg_r: средний R-multiple
        - is_hot: True если winrate > 55% и avg_r > 0.5
        - is_cold: True если winrate < 40% или avg_r < -0.3
        """
        key = f"{strategy}|{regime}"
        cutoff = time.time() - hours * 3600

        with self._lock:
            trades = [t for t in self._perf_windows.get(key, [])
                      if t.get("ts", 0) > cutoff]

        if not trades:
            return {
                "trades": 0, "winrate": 50.0, "avg_pnl": 0,
                "avg_r": 0, "is_hot": False, "is_cold": False,
            }

        wins = sum(1 for t in trades if t["pnl"] > 0)
        wr = wins / len(trades) * 100
        avg_pnl = sum(t["pnl"] for t in trades) / len(trades)
        avg_r = sum(t["r"] for t in trades) / len(trades)

        return {
            "trades": len(trades),
            "winrate": round(wr, 1),
            "avg_pnl": round(avg_pnl, 2),
            "avg_r": round(avg_r, 2),
            "is_hot": wr > 55 and avg_r > 0.5,
            "is_cold": wr < 40 or avg_r < -0.3,
        }

    def get_market_memory(self, pair: str, current_conditions: dict) -> dict:
        """
        Найти в памяти похожие рыночные условия и что было дальше.

        Ищет по: regime + vol_percentile + obi_direction + adx_range

        Returns:
        - similar_count: сколько похожих ситуаций найдено
        - outcomes: {"bullish": %, "bearish": %, "neutral": %}
        - avg_next_move_pct: средний ход цены после похожих условий
        - confidence: 0-1 (больше данных = больше уверенности)
        """
        regime = current_conditions.get("regime", "unknown")
        vol_pct = current_conditions.get("vol_percentile", 0.5)
        obi = current_conditions.get("obi", 0)
        adx = current_conditions.get("adx", 20)

        with self._lock:
            snaps = list(self._snapshots.get(pair, deque()))

        if len(snaps) < 50:
            return {
                "similar_count": 0,
                "outcomes": {},
                "avg_next_move_pct": 0,
                "confidence": 0,
            }

        # Ищем похожие условия
        similar_indices = []
        for i, s in enumerate(snaps[:-10]):  # не берём последние 10 (нет outcome)
            s_regime = s.get("regime", "?")
            s_adx = s.get("adx", 0)
            s_obi = s.get("obi", 0)

            # Match criteria
            if s_regime != regime:
                continue
            if abs(s_adx - adx) > 10:
                continue
            if abs(s_obi - obi) > 0.3:
                continue

            similar_indices.append(i)

        if not similar_indices:
            return {
                "similar_count": 0,
                "outcomes": {},
                "avg_next_move_pct": 0,
                "confidence": 0,
            }

        # Что было через 5-10 snapshots после?
        moves = []
        for idx in similar_indices:
            look_ahead = min(idx + 8, len(snaps) - 1)
            price_at = snaps[idx].get("price", 0)
            price_after = snaps[look_ahead].get("price", 0)
            if price_at > 0 and price_after > 0:
                move = (price_after - price_at) / price_at * 100
                moves.append(move)

        if not moves:
            return {
                "similar_count": len(similar_indices),
                "outcomes": {},
                "avg_next_move_pct": 0,
                "confidence": 0,
            }

        bullish = sum(1 for m in moves if m > 0.5)
        bearish = sum(1 for m in moves if m < -0.5)
        neutral = len(moves) - bullish - bearish
        total = len(moves)

        return {
            "similar_count": total,
            "outcomes": {
                "bullish": round(bullish / total * 100, 1),
                "bearish": round(bearish / total * 100, 1),
                "neutral": round(neutral / total * 100, 1),
            },
            "avg_next_move_pct": round(sum(moves) / total, 3),
            "confidence": min(1.0, round(total / 30, 2)),
        }

    def get_cross_asset_correlation(self, pair_a: str, pair_b: str,
                                     window: int = 100) -> float:
        """
        Корреляция между двумя парами по последним N price points.
        Используется для portfolio risk (не перегружать correlated assets).
        """
        with self._lock:
            series_a = list(self._price_series.get(pair_a, deque()))
            series_b = list(self._price_series.get(pair_b, deque()))

        if len(series_a) < window or len(series_b) < window:
            return 0.0  # недостаточно данных

        prices_a = [s["price"] for s in series_a[-window:]]
        prices_b = [s["price"] for s in series_b[-window:]]

        # Returns
        returns_a = [(prices_a[i] - prices_a[i-1]) / prices_a[i-1]
                     for i in range(1, len(prices_a))]
        returns_b = [(prices_b[i] - prices_b[i-1]) / prices_b[i-1]
                     for i in range(1, len(prices_b))]

        n = min(len(returns_a), len(returns_b))
        if n < 10:
            return 0.0

        ra = returns_a[-n:]
        rb = returns_b[-n:]

        mean_a = sum(ra) / n
        mean_b = sum(rb) / n

        cov = sum((ra[i] - mean_a) * (rb[i] - mean_b) for i in range(n)) / n
        std_a = (sum((x - mean_a) ** 2 for x in ra) / n) ** 0.5
        std_b = (sum((x - mean_b) ** 2 for x in rb) / n) ** 0.5

        if std_a == 0 or std_b == 0:
            return 0.0

        return round(cov / (std_a * std_b), 3)

    def get_status(self) -> dict:
        """Status для GUI."""
        with self._lock:
            total_snaps = sum(len(v) for v in self._snapshots.values())
            pairs_tracked = len(self._snapshots)
            oldest_ts = float("inf")
            for pair_snaps in self._snapshots.values():
                if pair_snaps:
                    oldest_ts = min(oldest_ts, pair_snaps[0].get("ts", float("inf")))

        age_days = (time.time() - oldest_ts) / 86400 if oldest_ts < float("inf") else 0

        return {
            "total_snapshots": total_snaps,
            "pairs_tracked": pairs_tracked,
            "trade_contexts": len(self._trade_contexts),
            "regime_transitions": len(self._regime_history),
            "data_age_days": round(age_days, 1),
            "perf_windows": len(self._perf_windows),
        }

    # ══════════════════════════════════════════════════════════
    #  INTERNAL
    # ══════════════════════════════════════════════════════════

    def _track_regime(self, pair: str, regime: str, ts: float,
                      confidence: float) -> None:
        """Отслеживать переходы режимов."""
        prev = self._current_regimes.get(pair, {})
        prev_regime = prev.get("regime", "unknown")

        if prev_regime != regime and prev_regime != "unknown":
            duration = (ts - prev.get("since_ts", ts)) / 60
            self._regime_history.append({
                "ts": ts,
                "pair": pair,
                "from_regime": prev_regime,
                "to_regime": regime,
                "confidence": confidence,
                "duration_min": round(duration, 1),
            })

        self._current_regimes[pair] = {
            "regime": regime,
            "since_ts": prev.get("since_ts", ts) if prev_regime == regime else ts,
            "confidence": confidence,
        }

    # ══════════════════════════════════════════════════════════
    #  PERSISTENCE
    # ══════════════════════════════════════════════════════════

    def _save_async(self) -> None:
        """Сохранить в отдельном потоке (не блокировать основной цикл)."""
        self._last_save_ts = time.time()
        t = threading.Thread(target=self._save, daemon=True)
        t.start()

    def save(self) -> None:
        """Синхронное сохранение (для shutdown)."""
        self._save()

    def _save(self) -> None:
        """Сохранить все данные на диск."""
        try:
            with self._lock:
                state = {
                    "snapshots": {
                        pair: list(snaps)
                        for pair, snaps in self._snapshots.items()
                    },
                    "regime_history": list(self._regime_history),
                    "current_regimes": dict(self._current_regimes),
                    "trade_contexts": list(self._trade_contexts),
                    "perf_windows": dict(self._perf_windows),
                    "vol_history": {
                        pair: list(vol)
                        for pair, vol in self._vol_history.items()
                    },
                    "price_series": {
                        pair: list(ps)[-200:]  # последние 200 для экономии
                        for pair, ps in self._price_series.items()
                    },
                    "saved_at": time.time(),
                }

            path = os.path.join(self._data_dir, "feature_store.json")
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False)
            os.replace(tmp, path)
            log.debug("FeatureStore saved to disk")

        except Exception as e:
            log.error(f"FeatureStore save error: {e}")

    def _load(self) -> None:
        """Загрузить с диска."""
        path = os.path.join(self._data_dir, "feature_store.json")
        if not os.path.exists(path):
            return

        try:
            with open(path, "r", encoding="utf-8") as f:
                state = json.load(f)

            # Snapshots
            for pair, snaps in state.get("snapshots", {}).items():
                for s in snaps:
                    self._snapshots[pair].append(s)

            # Regime
            for r in state.get("regime_history", []):
                self._regime_history.append(r)
            self._current_regimes = state.get("current_regimes", {})

            # Trade contexts
            for tc in state.get("trade_contexts", []):
                self._trade_contexts.append(tc)

            # Performance
            self._perf_windows = defaultdict(list, state.get("perf_windows", {}))

            # Volatility
            for pair, vol in state.get("vol_history", {}).items():
                for v in vol:
                    self._vol_history[pair].append(v)

            # Price series
            for pair, ps in state.get("price_series", {}).items():
                for p in ps:
                    self._price_series[pair].append(p)

            log.info("FeatureStore loaded from disk")

        except Exception as e:
            log.error(f"FeatureStore load error: {e}")
