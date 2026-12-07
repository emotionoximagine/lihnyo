# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""
VORTEX Dynamic Params (Self-Tuning).

Модуль для динамической адаптации параметров стратегий.
Анализирует текущую волатильность, рыночный режим и недавний перфоманс,
чтобы корректировать:
- min_score (порог входа)
- sl_mult, tp_mult (ширина стопов и тейков)
"""

import logging

log = logging.getLogger("vortex.dynamic")


class DynamicParams:
    """
    Адаптация параметров "на лету".
    Вместо жестко заданных в конфиге значений, мы корректируем их
    под текущий рынок.
    """

    def __init__(self, feature_store):
        self.fs = feature_store

    def adjust_signal(self, signal: dict, pair: str) -> dict:
        """
        Принимает сырой сигнал от стратегии и корректирует
        SL/TP и Score в зависимости от рыночных условий.
        """
        strategy = signal.get("strategy", "unknown")
        regime = signal.get("regime", "unknown")
        
        # 1. Запрашиваем контекст из памяти
        vol_pct = self.fs.get_volatility_percentile(pair)
        perf = self.fs.get_strategy_performance(strategy, regime, hours=168)  # за 7 дней
        
        reasons = signal.get("reasons", [])
        
        # 1.5 Smart Veto (Активный отказ от плохих сделок)
        # Бот "сам понимает", что в рынок лучше не лезть, вместо того чтобы полагаться на лимиты убытков.
        if perf.get("is_cold", False) and vol_pct < 0.3:
            log.info(f"[{pair}] MARKET VETO: Strategy '{strategy}' is cold and volatility is dead ({vol_pct:.2f}). Skipping.")
            return None
            
        if strategy == "mean_reversion" and "trend" in regime.lower() and vol_pct > 0.8:
            log.info(f"[{pair}] MARKET VETO: Mean reversion is dangerous in extreme trend ({regime}, vol={vol_pct:.2f}). Skipping.")
            return None
            
        if strategy == "breakout" and "ranging" in regime.lower() and vol_pct < 0.2:
            log.info(f"[{pair}] MARKET VETO: Breakout is unlikely in dead ranging market (vol={vol_pct:.2f}). Skipping.")
            return None

        # 2. Коррекция порога (Score)
        # Если стратегия "холодная" (много убытков недавно), мы делаем её более придирчивой
        if perf.get("is_cold", False):
            signal["score"] -= 10
            reasons.append("DynParam: strategy is cold (-10 score)")
        elif perf.get("is_hot", False):
            signal["score"] += 5
            reasons.append("DynParam: strategy is hot (+5 score)")
            
        # 3. Коррекция SL / TP (Расширяем в высокую волатильность)
        # vol_pct от 0.0 до 1.0 (0.5 = норма)
        # Если vol_pct > 0.8, рынок очень волатилен -> стопы нужно ставить шире, иначе их выбьет шумом
        entry = signal.get("entry", 0)
        sl = signal.get("sl", 0)
        tp1 = signal.get("tp1", 0)
        
        if entry > 0 and sl > 0 and vol_pct > 0.7:
            # Расширяем SL и TP на 10-20%
            expansion = 1.0 + (vol_pct - 0.5) * 0.5  # max 1.25x
            
            risk = abs(entry - sl)
            reward = abs(tp1 - entry) if tp1 > 0 else 0
            
            if signal.get("side") == "long":
                signal["sl"] = entry - (risk * expansion)
                if tp1 > 0: signal["tp1"] = entry + (reward * expansion)
                if "tp2" in signal: signal["tp2"] = entry + abs(signal["tp2"] - entry) * expansion
                if "tp3" in signal: signal["tp3"] = entry + abs(signal["tp3"] - entry) * expansion
            else:
                signal["sl"] = entry + (risk * expansion)
                if tp1 > 0: signal["tp1"] = entry - (reward * expansion)
                if "tp2" in signal: signal["tp2"] = entry - abs(entry - signal["tp2"]) * expansion
                if "tp3" in signal: signal["tp3"] = entry - abs(entry - signal["tp3"]) * expansion
                
            reasons.append(f"DynParam: Volatility {vol_pct:.2f} -> Expanded SL/TP by {expansion:.2f}x")
            
        elif entry > 0 and sl > 0 and vol_pct < 0.3:
            # Сужаем SL и TP, так как рынок стоит, широкие тейки не достанет
            compression = max(0.7, 1.0 - (0.5 - vol_pct) * 0.5)
            
            risk = abs(entry - sl)
            reward = abs(tp1 - entry) if tp1 > 0 else 0
            
            if signal.get("side") == "long":
                signal["sl"] = entry - (risk * compression)
                if tp1 > 0: signal["tp1"] = entry + (reward * compression)
                if "tp2" in signal: signal["tp2"] = entry + abs(signal["tp2"] - entry) * compression
                if "tp3" in signal: signal["tp3"] = entry + abs(signal["tp3"] - entry) * compression
            else:
                signal["sl"] = entry + (risk * compression)
                if tp1 > 0: signal["tp1"] = entry - (reward * compression)
                if "tp2" in signal: signal["tp2"] = entry - abs(entry - signal["tp2"]) * compression
                if "tp3" in signal: signal["tp3"] = entry - abs(entry - signal["tp3"]) * compression
                
            reasons.append(f"DynParam: Volatility {vol_pct:.2f} -> Compressed SL/TP by {compression:.2f}x")
            
        signal["reasons"] = reasons
        return signal
