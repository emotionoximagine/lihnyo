# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Statistical Arbitrage (Pairs Trading) Strategy
Ищет раскорреляцию между двумя исторически связанными активами.
Например: BTCUSDT и ETHUSDT.
Когда спред (разница) отклоняется от среднего на N стандартных отклонений,
бот возвращает мульти-сигнал на шорт переоцененного и лонг недооцененного актива.
"""

import logging
import math
from exchanges.base import Kline
from data import indicators as ind

log = logging.getLogger("vortex.strategy.stat_arb")

class StatArbStrategy:
    """
    Торговля парами (Pairs Trading).
    Вычисляет Z-score отношения цен двух активов.
    Если Z-score > threshold: Шорт A, Лонг B.
    Если Z-score < -threshold: Лонг A, Шорт B.
    """

    def __init__(self, engine, config: dict):
        self.engine = engine
        self.z_threshold = config.get("z_threshold", 2.0)
        self.lookback = config.get("lookback", 100)
        
        # Задаем пары для арбитража. 
        # Формат: Базовая пара -> Кореллирующая пара
        self.pairs_map = {
            "BTCUSDT": "ETHUSDT",
            "SOLUSDT": "ETHUSDT",
            # Можно добавлять другие, например DOGE/PEPE
        }

    def analyze(self, pair: str, klines: list[Kline], regime_info: dict) -> dict | None:
        if pair not in self.pairs_map:
            return None
            
        target_pair = self.pairs_map[pair]
        
        # Получаем данные для второй пары
        target_klines = self.engine.market_data.get_klines(target_pair, self.engine.primary_tf)
        if not target_klines or len(target_klines) < self.lookback:
            return None
            
        if len(klines) < self.lookback:
            return None

        # Синхронизируем свечи по времени (упрощенно: берем последние N)
        n = min(len(klines), len(target_klines), self.lookback)
        closes_a = [k.close for k in klines[-n:]]
        closes_b = [k.close for k in target_klines[-n:]]
        
        # Вычисляем спред: Price A / Price B
        spread = [closes_a[i] / closes_b[i] for i in range(n)]
        
        # Вычисляем Z-score
        mean_spread = sum(spread) / n
        std_spread = math.sqrt(sum((s - mean_spread)**2 for s in spread) / n)
        
        if std_spread == 0:
            return None
            
        current_spread = spread[-1]
        z_score = (current_spread - mean_spread) / std_spread
        
        # Оцениваем Z-score
        atr_vals = ind.atr(klines, 14)
        atr_now = atr_vals[-1] if atr_vals else closes_a[-1] * 0.01
        
        if z_score > self.z_threshold:
            # Pair A слишком дорогой относительно Pair B
            # Нужно: SHORT A, LONG B
            return self._build_multileg_signal(
                pair_a=pair, side_a="short", price_a=closes_a[-1], atr_a=atr_now,
                pair_b=target_pair, side_b="long", price_b=closes_b[-1], 
                z_score=z_score
            )
            
        elif z_score < -self.z_threshold:
            # Pair A слишком дешевый относительно Pair B
            # Нужно: LONG A, SHORT B
            return self._build_multileg_signal(
                pair_a=pair, side_a="long", price_a=closes_a[-1], atr_a=atr_now,
                pair_b=target_pair, side_b="short", price_b=closes_b[-1], 
                z_score=z_score
            )
            
        return None

    def _build_multileg_signal(self, pair_a: str, side_a: str, price_a: float, atr_a: float, 
                               pair_b: str, side_b: str, price_b: float, z_score: float) -> dict:
        
        # Для StatArb TP и SL немного другие, так как мы ждем схождения спреда, а не цены.
        # Но для текущего движка (пока нет кастомных выходов) поставим широкие SL и TP.
        sl_mult = 3.0
        tp_mult = 2.0
        
        if side_a == "long":
            sl = price_a - atr_a * sl_mult
            tp1 = price_a + atr_a * tp_mult
        else:
            sl = price_a + atr_a * sl_mult
            tp1 = price_a - atr_a * tp_mult

        score = min(100, int(abs(z_score) * 30)) # Z=2 -> 60, Z=3 -> 90
        
        return {
            "pair": pair_a,
            "side": side_a,
            "entry": price_a,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp1, # Заглушка, StatArb лучше закрывать по Z-score = 0
            "tp3": tp1,
            "score": score,
            "strategy": "stat_arb",
            "regime": "ranging", # StatArb работает как mean-reversion
            "atr": atr_a,
            "reasons": [f"Z-score = {z_score:.2f} vs {pair_b}"],
            "linked_leg": {
                "pair": pair_b,
                "side": side_b,
                "entry": price_b,
            }
        }
