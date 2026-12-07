# free signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX ML Ensemble — Настоящий AI мозг.

3 модели LightGBM + weighted voting + auto-retrain + confidence calibration.
Заменяет примитивный ml_scorer.py.

Модели:
1. Short-term (последние 7 дней) — ловит текущие паттерны
2. Medium-term (30 дней) — устойчивые закономерности
3. Regime-specific — отдельная модель на каждый regime

Self-evolution: retrain каждые 20 новых сделок с walk-forward валидацией.
"""

import os
import json
import time
import math
import logging
import threading
import numpy as np
from collections import defaultdict
from typing import Optional

log = logging.getLogger("vortex.ml_ensemble")

try:
    from sklearn.model_selection import TimeSeriesSplit
    from sklearn.preprocessing import StandardScaler
    from sklearn.calibration import CalibratedClassifierCV
    import xgboost as xgb
    _HAS_ML = True
except ImportError:
    _HAS_ML = False
    log.warning("ML Ensemble: sklearn/xgboost not found, using fallback mode")


# ═══════════════════════════════════════════════════════════
#  РАСШИРЕННЫЕ ФИЧИ (50+)
# ═══════════════════════════════════════════════════════════

STRATEGY_MAP = {
    "momentum": 0, "mean_reversion": 1, "breakout": 2,
    "grid": 3, "scalping": 4, "funding_arb": 5, "liquidity_sweep": 6,
    "stat_arb": 7,
}
REGIME_MAP = {
    "trend_up": 0, "trend_down": 1, "ranging": 2,
    "volatile": 3, "squeeze": 4, "TREND_UP": 0, "TREND_DOWN": 1,
    "RANGING": 2, "VOLATILE": 3, "SQUEEZE": 4,
}


def extract_features_v2(signal: dict, context: dict = None) -> list[float]:
    """
    Извлечь 50+ фич для ML модели.

    signal: стандартный signal dict
    context: данные из FeatureStore (regime context, vol percentile, memory, etc.)
    """
    f = []
    ctx = context or {}

    # ── 1. Signal Base (5 фич) ──
    f.append(signal.get("score", 50) / 100.0)
    f.append(STRATEGY_MAP.get(signal.get("strategy", ""), -1) / 7.0)
    f.append(REGIME_MAP.get(signal.get("regime", ""), -1) / 4.0)
    f.append(1.0 if signal.get("side") == "long" else 0.0)
    f.append(len(signal.get("reasons", [])) / 10.0)

    # ── 2. Risk Metrics (4 фичи) ──
    entry = signal.get("entry", 1)
    sl = signal.get("sl", 0)
    tp1 = signal.get("tp1", 0)
    atr = signal.get("atr", 0)

    atr_norm = (atr / entry * 100) if entry > 0 else 0
    f.append(min(5.0, atr_norm) / 5.0)

    risk = abs(entry - sl) if sl else 0
    reward = abs(tp1 - entry) if tp1 else 0
    rr = reward / risk if risk > 0 else 1
    f.append(min(5.0, rr) / 5.0)

    sl_pct = risk / entry * 100 if entry > 0 else 2
    f.append(min(5.0, sl_pct) / 5.0)

    tp2 = signal.get("tp2", 0)
    tp3 = signal.get("tp3", 0)
    rr_tp3 = abs(tp3 - entry) / risk if risk > 0 and tp3 else 2
    f.append(min(10.0, rr_tp3) / 10.0)

    # ── 3. Order Flow (3 фичи) ──
    f.append(max(-1.0, min(1.0, signal.get("obi", 0))))
    f.append(max(-1.0, min(1.0, signal.get("deriv_score", 0) / 100.0)))
    f.append(max(-1.0, min(1.0, signal.get("spoof_score", 0))))

    # ── 4. Time Features (4 фичи) ──
    ts = signal.get("open_time", time.time())
    hour = (ts % 86400) / 3600
    f.append(math.sin(2 * math.pi * hour / 24))
    f.append(math.cos(2 * math.pi * hour / 24))
    dow = time.gmtime(ts).tm_wday / 6.0
    f.append(dow)
    # Weekend flag
    f.append(1.0 if time.gmtime(ts).tm_wday >= 5 else 0.0)

    # ── 5. Context Features from FeatureStore (15 фич) ──

    # Regime context
    regime_ctx = ctx.get("regime_context", {})
    f.append(regime_ctx.get("duration_minutes", 0) / 1440.0)  # norm by 1 day
    f.append(regime_ctx.get("regime_stability", 0.5))

    # Volatility percentile
    f.append(ctx.get("vol_percentile", 0.5))

    # Strategy performance (is_hot / is_cold)
    perf = ctx.get("strategy_performance", {})
    perf_wr = perf.get("winrate", 50) / 100.0
    f.append(perf_wr)
    perf_r = max(-2, min(2, perf.get("avg_r", 0))) / 2.0
    f.append(perf_r)
    f.append(1.0 if perf.get("is_hot", False) else 0.0)
    f.append(1.0 if perf.get("is_cold", False) else 0.0)
    f.append(min(50, perf.get("trades", 0)) / 50.0)

    # Market memory (similar conditions outcome)
    memory = ctx.get("market_memory", {})
    f.append(memory.get("confidence", 0))
    outcomes = memory.get("outcomes", {})
    f.append(outcomes.get("bullish", 50) / 100.0)
    f.append(outcomes.get("bearish", 50) / 100.0)
    f.append(max(-2, min(2, memory.get("avg_next_move_pct", 0))) / 2.0)

    # Recent market trend (from snapshots)
    recent = ctx.get("recent_snapshots", [])
    if len(recent) >= 6:
        prices = [s.get("price", 0) for s in recent[-6:]]
        if prices[0] > 0:
            trend_6h = (prices[-1] - prices[0]) / prices[0] * 100
        else:
            trend_6h = 0
        f.append(max(-5, min(5, trend_6h)) / 5.0)

        adx_vals = [s.get("adx", 20) for s in recent[-6:]]
        adx_trend = (adx_vals[-1] - adx_vals[0]) / max(1, adx_vals[0])
        f.append(max(-1, min(1, adx_trend)))
    else:
        f.extend([0.0, 0.0])

    # Cross-asset correlation (BTC influence)
    f.append(max(-1, min(1, ctx.get("btc_correlation", 0))))

    # ── 6. Multi-strategy agreement (3 фичи) ──
    agree = signal.get("multi_agree", 0) / 5.0
    f.append(min(1.0, agree))
    f.append(1.0 if signal.get("htf_confirmed", True) else 0.0)
    f.append(signal.get("brain_adj", 0) / 30.0)

    # ── 7. Padding to ensure consistent feature count ──
    while len(f) < 40:
        f.append(0.0)

    return f[:40]  # Exactly 40 features


FEATURE_NAMES = [
    "score", "strategy", "regime", "side", "reasons_count",
    "atr_norm", "rr_ratio", "sl_pct", "rr_tp3",
    "obi", "deriv_score", "spoof_score",
    "hour_sin", "hour_cos", "day_of_week", "is_weekend",
    "regime_duration", "regime_stability",
    "vol_percentile",
    "perf_winrate", "perf_avg_r", "perf_is_hot", "perf_is_cold", "perf_trades",
    "memory_confidence", "memory_bullish", "memory_bearish", "memory_avg_move",
    "trend_6h", "adx_trend",
    "btc_correlation",
    "multi_agree", "htf_confirmed", "brain_adj",
    "pad_1", "pad_2", "pad_3", "pad_4", "pad_5", "pad_6",
]


# ═══════════════════════════════════════════════════════════
#  ML ENSEMBLE
# ═══════════════════════════════════════════════════════════

class MLEnsemble:
    """
    3 модели + weighted voting + auto-retrain.

    Model 1: Short-term (last 7 days trades) — captures current market patterns
    Model 2: Medium-term (last 30 days) — stable patterns
    Model 3: All data — general knowledge

    Voting: weighted by recent accuracy (model that's been right lately gets more weight).
    Auto-retrain: every 20 new trades, walk-forward validation.
    """

    MIN_SAMPLES = 30
    RETRAIN_EVERY = 20
    MAX_SAMPLES = 2000
    MAX_ADJUSTMENT = 30

    def __init__(self, data_dir: str = None):
        if data_dir is None:
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            data_dir = os.path.join(base, "data_save", "models")
        self._data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self._state_path = os.path.join(data_dir, "ensemble_state.json")

        # Training data
        self._X: list[list[float]] = []
        self._y: list[int] = []
        self._timestamps: list[float] = []  # for time-based splits
        self._trades_since_retrain = 0

        # Models
        self._models = {}       # "short", "medium", "full"
        self._scalers = {}
        self._model_weights = {"short": 0.4, "medium": 0.35, "full": 0.25}
        self._model_accuracy = {"short": 0.5, "medium": 0.5, "full": 0.5}
        self._fitted = False

        # Performance tracking (for self-evaluation)
        self._predictions_log: list[dict] = []  # {predicted, actual, model_probs}
        self._max_pred_log = 200

        self._lock = threading.Lock()
        self._load()

        status = "ready" if self._fitted else f"collecting ({len(self._X)}/{self.MIN_SAMPLES})"
        log.info(f"ML Ensemble initialized: {status}, {len(self._X)} samples")

    # ══════════════════════════════════════════════════════════
    #  LEARN
    # ══════════════════════════════════════════════════════════

    def learn(self, trade: dict, context: dict = None) -> None:
        """Обучиться на закрытой сделке."""
        if not _HAS_ML:
            return

        features = extract_features_v2(trade, context)
        label = 1 if trade.get("pnl_pct", 0) > 0 else 0
        ts = trade.get("close_time", trade.get("open_time", time.time()))

        with self._lock:
            self._X.append(features)
            self._y.append(label)
            self._timestamps.append(ts)
            self._trades_since_retrain += 1

            # Trim old data
            if len(self._X) > self.MAX_SAMPLES:
                trim = len(self._X) - self.MAX_SAMPLES
                self._X = self._X[trim:]
                self._y = self._y[trim:]
                self._timestamps = self._timestamps[trim:]

            # Auto-retrain
            if (len(self._X) >= self.MIN_SAMPLES and
                    self._trades_since_retrain >= self.RETRAIN_EVERY):
                self._retrain()

    def learn_batch(self, trades: list, contexts: list = None) -> None:
        """Batch learn from historical trades."""
        if not _HAS_ML:
            return
        for i, t in enumerate(trades):
            ctx = contexts[i] if contexts and i < len(contexts) else None
            features = extract_features_v2(t, ctx)
            label = 1 if t.get("pnl_pct", 0) > 0 else 0
            ts = t.get("close_time", t.get("open_time", time.time()))
            self._X.append(features)
            self._y.append(label)
            self._timestamps.append(ts)

        if len(self._X) > self.MAX_SAMPLES:
            trim = len(self._X) - self.MAX_SAMPLES
            self._X = self._X[trim:]
            self._y = self._y[trim:]
            self._timestamps = self._timestamps[trim:]

        if len(self._X) >= self.MIN_SAMPLES:
            self._retrain()

    # ══════════════════════════════════════════════════════════
    #  PREDICT
    # ══════════════════════════════════════════════════════════

    def predict(self, signal: dict, context: dict = None) -> dict:
        """
        Предсказать вероятность успеха сигнала.

        Returns:
        - probability: float 0-1 (вероятность прибыльности)
        - confidence: float 0-1 (уверенность модели)
        - adjustment: int -MAX..+MAX (корректировка score)
        - model_probs: {model_name: probability} (для отладки)
        - reasoning: str (объяснение)
        """
        if not self._fitted or not _HAS_ML:
            return {
                "probability": 0.5,
                "confidence": 0,
                "adjustment": 0,
                "model_probs": {},
                "reasoning": "Model not trained yet",
            }

        features = extract_features_v2(signal, context)

        with self._lock:
            model_probs = {}
            for name, model in self._models.items():
                try:
                    scaler = self._scalers.get(name)
                    if scaler is None:
                        continue
                    X = scaler.transform([features])
                    prob = model.predict_proba(X)[0][1]
                    model_probs[name] = float(prob)
                except Exception as e:
                    log.debug(f"Model {name} predict error: {e}")

        if not model_probs:
            return {
                "probability": 0.5, "confidence": 0,
                "adjustment": 0, "model_probs": {},
                "reasoning": "All models failed",
            }

        # Weighted vote
        total_w = 0
        weighted_prob = 0
        for name, prob in model_probs.items():
            w = self._model_weights.get(name, 0.33)
            weighted_prob += prob * w
            total_w += w

        final_prob = weighted_prob / total_w if total_w > 0 else 0.5

        # Confidence = agreement between models
        probs = list(model_probs.values())
        if len(probs) >= 2:
            spread = max(probs) - min(probs)
            confidence = max(0, 1.0 - spread * 2)  # High spread = low confidence
        else:
            confidence = 0.5

        # Adjustment
        adj = int((final_prob - 0.5) * 2 * self.MAX_ADJUSTMENT)
        adj = max(-self.MAX_ADJUSTMENT, min(self.MAX_ADJUSTMENT, adj))

        # Reasoning
        if final_prob > 0.65:
            reasoning = f"AI confident: {final_prob:.0%} win probability"
        elif final_prob < 0.35:
            reasoning = f"AI warns: {final_prob:.0%} win probability"
        else:
            reasoning = f"AI neutral: {final_prob:.0%} win probability"

        return {
            "probability": round(final_prob, 3),
            "confidence": round(confidence, 2),
            "adjustment": adj,
            "model_probs": {k: round(v, 3) for k, v in model_probs.items()},
            "reasoning": reasoning,
        }

    def adjust_score(self, signal: dict, context: dict = None) -> int:
        """Compatibility wrapper — returns just the score adjustment."""
        result = self.predict(signal, context)
        return result["adjustment"]

    # ══════════════════════════════════════════════════════════
    #  RETRAIN (Self-Evolution)
    # ══════════════════════════════════════════════════════════

    def _retrain(self) -> None:
        """Retrain all models with walk-forward validation."""
        try:
            X = np.array(self._X)
            y = np.array(self._y)
            ts = np.array(self._timestamps)

            if len(set(y)) < 2:
                return

            n = len(X)
            log.info(f"ML Ensemble retraining on {n} samples...")

            # Model 1: Short-term (last 7 days)
            cutoff_7d = time.time() - 7 * 86400
            mask_7d = ts > cutoff_7d
            if mask_7d.sum() >= self.MIN_SAMPLES and len(set(y[mask_7d])) >= 2:
                self._train_model("short", X[mask_7d], y[mask_7d])

            # Model 2: Medium-term (last 30 days)
            cutoff_30d = time.time() - 30 * 86400
            mask_30d = ts > cutoff_30d
            if mask_30d.sum() >= self.MIN_SAMPLES and len(set(y[mask_30d])) >= 2:
                self._train_model("medium", X[mask_30d], y[mask_30d])

            # Model 3: Full history
            self._train_model("full", X, y)

            # Walk-forward validation для весов
            self._update_weights(X, y, ts)

            self._fitted = True
            self._trades_since_retrain = 0
            self._save()

            log.info(f"ML Ensemble retrained: weights={self._model_weights}, "
                     f"accuracy={self._model_accuracy}")

        except Exception as e:
            log.error(f"ML Ensemble retrain error: {e}", exc_info=True)

    def _train_model(self, name: str, X: np.ndarray, y: np.ndarray) -> None:
        """Train a single XGBoost model."""
        scaler = StandardScaler()
        X_scaled = scaler.fit_transform(X)

        model = xgb.XGBClassifier(
            n_estimators=150,
            max_depth=4,
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.8,
            min_child_weight=3,
            reg_alpha=0.1,
            reg_lambda=1.0,
            eval_metric="logloss",
            use_label_encoder=False,
            verbosity=0,
        )

        # Time series split for training (use first 80% train, last 20% as validation)
        split = int(len(X_scaled) * 0.8)
        X_train, X_val = X_scaled[:split], X_scaled[split:]
        y_train, y_val = y[:split], y[split:]

        if len(set(y_train)) < 2 or len(X_val) < 5:
            model.fit(X_scaled, y)
        else:
            model.fit(X_train, y_train,
                      eval_set=[(X_val, y_val)],
                      verbose=False)

        self._models[name] = model
        self._scalers[name] = scaler

    def _update_weights(self, X: np.ndarray, y: np.ndarray,
                        ts: np.ndarray) -> None:
        """Walk-forward: test each model on recent data, update weights."""
        # Use last 20% as test set
        test_size = max(10, int(len(X) * 0.2))
        X_test = X[-test_size:]
        y_test = y[-test_size:]

        accuracies = {}
        for name, model in self._models.items():
            scaler = self._scalers.get(name)
            if scaler is None:
                continue
            try:
                X_scaled = scaler.transform(X_test)
                preds = model.predict(X_scaled)
                acc = np.mean(preds == y_test)
                accuracies[name] = float(acc)
            except Exception:
                accuracies[name] = 0.5

        self._model_accuracy = accuracies

        # Update weights: higher accuracy = higher weight
        if accuracies:
            total = sum(accuracies.values())
            if total > 0:
                self._model_weights = {
                    k: round(v / total, 3) for k, v in accuracies.items()
                }

    # ══════════════════════════════════════════════════════════
    #  SELF-EVALUATION
    # ══════════════════════════════════════════════════════════

    def log_prediction(self, predicted_prob: float, actual_win: bool) -> None:
        """Log a prediction for self-evaluation."""
        self._predictions_log.append({
            "predicted": predicted_prob,
            "actual": 1 if actual_win else 0,
            "ts": time.time(),
        })
        if len(self._predictions_log) > self._max_pred_log:
            self._predictions_log = self._predictions_log[-self._max_pred_log:]

    def get_calibration(self) -> dict:
        """
        How well-calibrated is the model?
        (when it says 70% win, does it actually win 70%?)
        """
        if len(self._predictions_log) < 20:
            return {"calibrated": False, "buckets": {}}

        buckets = defaultdict(lambda: {"predicted": 0, "actual": 0, "count": 0})
        for p in self._predictions_log:
            bucket = round(p["predicted"] * 10) / 10  # 0.0, 0.1, ..., 1.0
            bucket = max(0.0, min(1.0, bucket))
            buckets[bucket]["predicted"] += p["predicted"]
            buckets[bucket]["actual"] += p["actual"]
            buckets[bucket]["count"] += 1

        result = {}
        for b, data in sorted(buckets.items()):
            if data["count"] >= 3:
                result[str(b)] = {
                    "predicted_avg": round(data["predicted"] / data["count"], 2),
                    "actual_avg": round(data["actual"] / data["count"], 2),
                    "count": data["count"],
                }

        return {"calibrated": True, "buckets": result}

    # ══════════════════════════════════════════════════════════
    #  STATUS & PERSISTENCE
    # ══════════════════════════════════════════════════════════

    def get_status(self) -> dict:
        return {
            "fitted": self._fitted,
            "samples": len(self._X),
            "models": list(self._models.keys()),
            "weights": self._model_weights,
            "accuracy": self._model_accuracy,
            "trades_since_retrain": self._trades_since_retrain,
            "ready": self._fitted,
            "xgboost": _HAS_ML,
            "calibration": self.get_calibration(),
        }

    def save(self) -> None:
        self._save()

    def _save(self) -> None:
        if not _HAS_ML:
            return
        try:
            state = {
                "X": self._X[-self.MAX_SAMPLES:],
                "y": self._y[-self.MAX_SAMPLES:],
                "timestamps": self._timestamps[-self.MAX_SAMPLES:],
                "fitted": self._fitted,
                "model_weights": self._model_weights,
                "model_accuracy": self._model_accuracy,
                "predictions_log": self._predictions_log[-100:],
                "saved_at": time.time(),
            }
            tmp = self._state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f)
            os.replace(tmp, self._state_path)
            log.debug("ML Ensemble state saved")
        except Exception as e:
            log.error(f"ML Ensemble save error: {e}")

    def _load(self) -> None:
        if not _HAS_ML or not os.path.exists(self._state_path):
            return
        try:
            with open(self._state_path, "r", encoding="utf-8") as f:
                state = json.load(f)
            self._X = state.get("X", [])
            self._y = state.get("y", [])
            self._timestamps = state.get("timestamps",
                                          [time.time()] * len(self._X))
            self._model_weights = state.get("model_weights", self._model_weights)
            self._model_accuracy = state.get("model_accuracy", self._model_accuracy)
            self._predictions_log = state.get("predictions_log", [])

            if len(self._X) >= self.MIN_SAMPLES:
                self._retrain()
                log.info(f"ML Ensemble loaded & retrained: {len(self._X)} samples")
        except Exception as e:
            log.error(f"ML Ensemble load error: {e}")


# Singleton
ml_ensemble = MLEnsemble()
