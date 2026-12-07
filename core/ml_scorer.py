# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX ML Signal Scorer (Institutional Grade)

XGBoost модель для оценки качества сигналов на лету.
Обучается на закрытых сделках и предсказывает вероятность успеха
нового сигнала на основе технических индикаторов, Order Flow (OBI) 
и деривативов.
"""

import os
import json
import time
import math
import logging
import threading
import numpy as np

log = logging.getLogger("vortex.ml")

try:
    import xgboost as xgb
    from sklearn.preprocessing import StandardScaler
    _HAS_XGBOOST = True
    log.info("ML Scorer: XGBoost найден, инициализация Institutional ML Engine")
except ImportError:
    _HAS_XGBOOST = False
    log.info("ML Scorer: XGBoost не найден, используется базовый режим")


# ═══════════════════════════════════════════════════════════
#  FEATURE EXTRACTION
# ═══════════════════════════════════════════════════════════

STRATEGY_MAP = {
    "momentum": 0, "mean_reversion": 1, "breakout": 2,
    "grid": 3, "scalping": 4, "funding_arb": 5, "liquidity_sweep": 6,
    "stat_arb": 7,
}

REGIME_MAP = {
    "TREND_UP": 0, "TREND_DOWN": 1, "RANGING": 2,
    "VOLATILE": 3, "SQUEEZE": 4,
}

def extract_features(signal: dict, klines: list = None) -> list[float]:
    """Извлечь фичи (Technical + Order Flow) из сигнала для ML модели."""
    features = []

    # 1. Base Logic
    features.append(signal.get("score", 50) / 100.0)
    features.append(STRATEGY_MAP.get(signal.get("strategy", "unknown"), -1) / 7.0)
    features.append(REGIME_MAP.get(signal.get("regime", "unknown"), -1) / 4.0)
    features.append(1.0 if signal.get("side") == "long" else 0.0)
    
    # 2. Risk Metrics
    atr = signal.get("atr", 0)
    entry = signal.get("entry", 1)
    atr_norm = (atr / entry * 100) if entry > 0 else 0
    features.append(min(5.0, atr_norm) / 5.0)
    
    sl = signal.get("sl", 0)
    tp1 = signal.get("tp1", 0)
    if entry > 0 and sl > 0 and tp1 > 0:
        risk = abs(entry - sl)
        reward = abs(tp1 - entry)
        rr = reward / risk if risk > 0 else 1
        features.append(min(5.0, rr) / 5.0)
    else:
        features.append(0.5)

    # 3. Order Flow & Derivatives (New Alpha)
    obi = signal.get("obi", 0.0)
    features.append(max(-1.0, min(1.0, obi)))  # OBI -1..1
    
    deriv_score = signal.get("deriv_score", 0.0)
    features.append(max(-100, min(100, deriv_score)) / 100.0) # Deriv score -1..1

    # 3b. Spoofing detection (Microstructure Alpha)
    spoof = signal.get("spoof_score", 0.0)
    features.append(max(-1.0, min(1.0, spoof)))  # Spoof -1..1

    # 4. Context & Seasonality
    ts = signal.get("open_time", time.time())
    hour = (ts % 86400) / 3600
    features.append(math.sin(2 * math.pi * hour / 24))
    features.append(math.cos(2 * math.pi * hour / 24))

    reasons = signal.get("reasons", [])
    features.append(min(len(reasons), 8) / 8.0)

    # 5. Kline-based features
    if klines and len(klines) >= 20:
        closes = [k.close for k in klines[-20:]]
        volumes = [k.volume for k in klines[-20:]]
        
        # Vol ratio
        avg_vol = sum(volumes[:-1]) / max(1, len(volumes) - 1)
        vol_ratio = volumes[-1] / avg_vol if avg_vol > 0 else 1.0
        features.append(min(3.0, vol_ratio) / 3.0)

        # EMA slope
        ema_fast = sum(closes[-5:]) / 5
        ema_slow = sum(closes[-20:]) / 20
        slope = (ema_fast - ema_slow) / ema_slow * 100 if ema_slow > 0 else 0
        features.append(max(-5, min(5, slope)) / 5.0)
    else:
        features.extend([0.5, 0.5])

    return features

# ═══════════════════════════════════════════════════════════
#  ML SCORER
# ═══════════════════════════════════════════════════════════

class MLScorer:
    """XGBoost Scorer."""
    
    MIN_SAMPLES = 50 
    RETRAIN_INTERVAL = 20
    MAX_ADJUSTMENT = 25

    def __init__(self, data_dir: str = None):
        if data_dir is None:
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            data_dir = os.path.join(base, "data_save")
        self._data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self._model_path = os.path.join(data_dir, "ml_model_xgb.json")

        self._X: list[list[float]] = []
        self._y: list[int] = [] 
        self._trades_since_retrain = 0

        if _HAS_XGBOOST:
            self._model = xgb.XGBClassifier(
                n_estimators=100, max_depth=4, learning_rate=0.05,
                subsample=0.8, colsample_bytree=0.8, eval_metric="logloss"
            )
            self._scaler = StandardScaler()
        else:
            self._model = None
            self._scaler = None

        self._fitted = False
        self._lock = threading.Lock()
        self._load()

    def learn(self, trade: dict, klines: list = None):
        if not _HAS_XGBOOST: return
        
        features = extract_features(trade, klines)
        label = 1 if trade.get("pnl_pct", 0) > 0 else 0

        with self._lock:
            self._X.append(features)
            self._y.append(label)
            self._trades_since_retrain += 1

            if len(self._X) >= self.MIN_SAMPLES and self._trades_since_retrain >= self.RETRAIN_INTERVAL:
                self._retrain()

    def learn_batch(self, trades: list):
        if not _HAS_XGBOOST: return
        
        for t in trades:
            features = extract_features(t)
            label = 1 if t.get("pnl_pct", 0) > 0 else 0
            self._X.append(features)
            self._y.append(label)

        if len(self._X) >= self.MIN_SAMPLES:
            self._retrain()

    def predict(self, signal: dict, klines: list = None) -> float:
        if not self._fitted or not _HAS_XGBOOST:
            return 0.5

        features = extract_features(signal, klines)
        with self._lock:
            try:
                X = self._scaler.transform([features])
                proba = self._model.predict_proba(X)[0][1]
                return float(proba)
            except Exception:
                return 0.5

    def adjust_score(self, signal: dict, klines: list = None) -> int:
        if not self._fitted or not _HAS_XGBOOST:
            return 0

        proba = self.predict(signal, klines)
        # Усиленный штраф/бонус от XGBoost
        adj = int((proba - 0.5) * 2 * self.MAX_ADJUSTMENT)
        return max(-self.MAX_ADJUSTMENT, min(self.MAX_ADJUSTMENT, adj))

    def _retrain(self):
        try:
            X = np.array(self._X)
            y = np.array(self._y)
            
            # Проверка, есть ли хотя бы один win и loss
            if len(set(y)) < 2:
                return
                
            self._scaler.fit(X)
            X_scaled = self._scaler.transform(X)
            self._model.fit(X_scaled, y)
            
            self._fitted = True
            self._trades_since_retrain = 0
            self._save()
            log.info(f"XGBoost Scorer retrained on {len(self._X)} samples")
        except Exception as e:
            log.error(f"XGB retrain error: {e}")

    def save(self):
        self._save()

    def _save(self):
        if not _HAS_XGBOOST: return
        try:
            state = {
                "X": self._X[-1000:], 
                "y": self._y[-1000:],
                "fitted": self._fitted,
            }
            tmp = self._model_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f)
            os.replace(tmp, self._model_path)
        except Exception:
            pass

    def _load(self):
        if not _HAS_XGBOOST or not os.path.exists(self._model_path):
            return
        try:
            with open(self._model_path, "r", encoding="utf-8") as f:
                state = json.load(f)
            self._X = state.get("X", [])
            self._y = state.get("y", [])

            if len(self._X) >= self.MIN_SAMPLES:
                self._retrain()
        except Exception:
            pass

    def get_status(self) -> dict:
        return {
            "samples": len(self._X),
            "fitted": self._fitted,
            "xgboost": _HAS_XGBOOST,
            "ready": self._fitted,
        }

ml_scorer = MLScorer()
