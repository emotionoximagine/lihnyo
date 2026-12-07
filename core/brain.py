# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX Adaptive Brain — ИИ модуль обучения на сделках.

Учится на каждой закрытой сделке:
- Какие стратегии прибыльны в каком режиме рынка
- Какие score-пороги дают лучшие результаты
- Какие пары лучше/хуже для каждой стратегии
- Время суток (сессии) — когда стратегия работает лучше

Выход: score_adjustment (-30..+30) для каждого сигнала.
"""

import json
import os
import time
import math
import logging
from collections import defaultdict

log = logging.getLogger("vortex.brain")

# ═══════════════════════════════════════════════════════════════
#  Q-TABLE: стратегия × режим → (wins, losses, total_pnl, avg_r)
# ═══════════════════════════════════════════════════════════════

class AdaptiveBrain:
    """
    Адаптивный мозг бота. Обучается на закрытых сделках.

    Хранит Q-таблицы:
    - strategy_regime: стратегия + режим → перформанс
    - strategy_pair: стратегия + пара → перформанс
    - strategy_session: стратегия + сессия дня → перформанс
    - score_buckets: score диапазон → реальный winrate

    На основе этих данных корректирует score сигналов:
    - Хорошая комбинация → +10..+30
    - Плохая комбинация → -10..-30
    - Недостаточно данных → 0 (нейтрально)
    """

    MIN_TRADES_FOR_ADJUSTMENT = 5   # минимум сделок для выводов
    MAX_ADJUSTMENT = 30             # макс. корректировка score
    DECAY_FACTOR = 0.98             # старые сделки теряют вес
    SAVE_INTERVAL = 60              # сохранять каждые N секунд

    def __init__(self, data_dir=None):
        if data_dir is None:
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            data_dir = os.path.join(base, "data_save")
        self._data_dir = data_dir
        self._brain_path = os.path.join(data_dir, "brain_state.json")
        os.makedirs(data_dir, exist_ok=True)

        # Q-таблицы
        self.strategy_regime = defaultdict(lambda: {
            "wins": 0, "losses": 0, "total_pnl": 0.0,
            "total_r": 0.0, "count": 0
        })
        self.strategy_pair = defaultdict(lambda: {
            "wins": 0, "losses": 0, "total_pnl": 0.0,
            "total_r": 0.0, "count": 0
        })
        self.strategy_session = defaultdict(lambda: {
            "wins": 0, "losses": 0, "total_pnl": 0.0,
            "total_r": 0.0, "count": 0
        })
        self.score_buckets = defaultdict(lambda: {
            "wins": 0, "losses": 0, "count": 0
        })

        # Метаданные
        self.total_trades_learned = 0
        self.last_save = 0
        self.version = 1

        self._load()
        log.info(f"Brain загружен: {self.total_trades_learned} сделок изучено")

    # ═══════════════════════════════════════════════════════════
    #  ОБУЧЕНИЕ: вызывается после каждой закрытой сделки
    # ═══════════════════════════════════════════════════════════

    def learn(self, trade: dict):
        """
        Обработать закрытую сделку и обновить Q-таблицы.

        trade должен содержать: strategy, regime, pair, pnl_pct,
        r_multiple, score, open_time (или close_time)

        Старые сделки получают меньший вес (time decay):
        - Сделка сегодня: weight = 1.0
        - Сделка 7 дней назад: weight ≈ 0.87
        - Сделка 30 дней назад: weight ≈ 0.55
        - Сделка 90 дней назад: weight ≈ 0.16
        """
        strategy = trade.get("strategy", "unknown")
        regime = trade.get("regime", "unknown")
        pair = trade.get("pair", "unknown")
        pnl = trade.get("pnl_pct", 0)
        r_mult = trade.get("r_multiple", 0)
        score = trade.get("score", 0)
        open_time = trade.get("open_time", time.time())

        # Time decay: вес от 0.1 до 1.0 в зависимости от возраста сделки
        age_days = max(0, (time.time() - open_time) / 86400)
        weight = max(0.1, self.DECAY_FACTOR ** age_days)

        is_win = pnl > 0
        session = self._get_session(open_time)
        score_bucket = self._score_to_bucket(score)

        # 1. Стратегия × Режим
        key_sr = f"{strategy}|{regime}"
        sr = self.strategy_regime[key_sr]
        sr["count"] += weight
        sr["wins" if is_win else "losses"] += weight
        sr["total_pnl"] += pnl * weight
        sr["total_r"] += r_mult * weight

        # 2. Стратегия × Пара
        key_sp = f"{strategy}|{pair}"
        sp = self.strategy_pair[key_sp]
        sp["count"] += weight
        sp["wins" if is_win else "losses"] += weight
        sp["total_pnl"] += pnl * weight
        sp["total_r"] += r_mult * weight

        # 3. Стратегия × Сессия
        key_ss = f"{strategy}|{session}"
        ss = self.strategy_session[key_ss]
        ss["count"] += weight
        ss["wins" if is_win else "losses"] += weight
        ss["total_pnl"] += pnl * weight
        ss["total_r"] += r_mult * weight

        # 4. Score bucket
        sb = self.score_buckets[score_bucket]
        sb["count"] += weight
        sb["wins" if is_win else "losses"] += weight

        self.total_trades_learned += 1

        # Авто-сохранение
        now = time.time()
        if now - self.last_save > self.SAVE_INTERVAL:
            self.save()

        log.debug(f"Brain learned: {strategy}/{regime}/{pair} → "
                  f"{'WIN' if is_win else 'LOSS'} {pnl:+.2f}% ({r_mult:+.1f}R) "
                  f"weight={weight:.2f}")

    def learn_batch(self, trades: list):
        """Обучиться на пакете сделок (при загрузке истории)."""
        for t in trades:
            self.learn(t)
        self.save()
        log.info(f"Brain batch learn: {len(trades)} сделок")

    # ═══════════════════════════════════════════════════════════
    #  ПРЕДСКАЗАНИЕ: корректировка score для нового сигнала
    # ═══════════════════════════════════════════════════════════

    def adjust_score(self, signal: dict) -> int:
        """
        Вернуть корректировку score для сигнала.

        Возвращает int от -MAX_ADJUSTMENT до +MAX_ADJUSTMENT.
        Положительное = brain считает сигнал лучше, чем raw score.
        Отрицательное = brain считает сигнал хуже.
        """
        strategy = signal.get("strategy", "unknown")
        regime = signal.get("regime", "unknown")
        pair = signal.get("pair", "unknown")
        score = signal.get("score", 0)

        adjustments = []
        weights = []

        # 1. Стратегия × Режим (вес 40%)
        key_sr = f"{strategy}|{regime}"
        sr = dict.get(self.strategy_regime, key_sr)  # bypass defaultdict
        if sr and sr.get("count", 0) >= self.MIN_TRADES_FOR_ADJUSTMENT:
            adj = self._calc_adjustment(sr)
            adjustments.append(adj)
            weights.append(0.40)

        # 2. Стратегия × Пара (вес 25%)
        key_sp = f"{strategy}|{pair}"
        sp = dict.get(self.strategy_pair, key_sp)  # bypass defaultdict
        if sp and sp.get("count", 0) >= self.MIN_TRADES_FOR_ADJUSTMENT:
            adj = self._calc_adjustment(sp)
            adjustments.append(adj)
            weights.append(0.25)

        # 3. Стратегия × Сессия (вес 15%)
        session = self._get_session(time.time())
        key_ss = f"{strategy}|{session}"
        ss = dict.get(self.strategy_session, key_ss)  # bypass defaultdict
        if ss and ss.get("count", 0) >= self.MIN_TRADES_FOR_ADJUSTMENT:
            adj = self._calc_adjustment(ss)
            adjustments.append(adj)
            weights.append(0.15)

        # 4. Score bucket accuracy (вес 20%)
        bucket = self._score_to_bucket(score)
        sb = dict.get(self.score_buckets, bucket)  # bypass defaultdict
        if sb and sb["count"] >= self.MIN_TRADES_FOR_ADJUSTMENT:
            wr = sb["wins"] / sb["count"]
            # Если score 80+ но winrate только 30% → штраф
            # Если score 50 но winrate 70% → бонус
            expected_wr = score / 100.0 * 0.7  # ожидаемый winrate
            diff = wr - expected_wr
            adj = int(diff * self.MAX_ADJUSTMENT * 2)
            adj = max(-self.MAX_ADJUSTMENT, min(self.MAX_ADJUSTMENT, adj))
            adjustments.append(adj)
            weights.append(0.20)

        if not adjustments:
            return 0  # нет данных — нейтрально

        # Взвешенное среднее
        total_w = sum(weights)
        result = sum(a * w for a, w in zip(adjustments, weights)) / total_w
        return int(max(-self.MAX_ADJUSTMENT, min(self.MAX_ADJUSTMENT, result)))

    def get_sizing_multiplier(self, signal: dict) -> float:
        """
        Вернуть множитель размера позиции (0.5..1.5).

        Основан на:
        - Kelly criterion (оптимальная доля от winrate и avg_win/avg_loss)
        - Brain confidence (количество данных)
        - Score сигнала

        0.5 = уменьшить позицию вдвое (brain не уверен / плохая комбинация)
        1.0 = стандартный размер
        1.5 = увеличить на 50% (brain очень уверен + Kelly высокий)
        """
        strategy = signal.get("strategy", "unknown")
        regime = signal.get("regime", "unknown")
        pair = signal.get("pair", "unknown")

        # Собираем данные из Q-таблиц
        key_sr = f"{strategy}|{regime}"
        sr = dict.get(self.strategy_regime, key_sr)

        key_sp = f"{strategy}|{pair}"
        sp = dict.get(self.strategy_pair, key_sp)

        # Нужны данные strategy×regime как минимум
        if not sr or sr.get("count", 0) < self.MIN_TRADES_FOR_ADJUSTMENT:
            return 1.0  # нет данных — стандартный размер

        # Kelly criterion: f* = (p * b - q) / b
        # p = winrate, q = 1-p, b = avg_win / avg_loss
        count = sr["count"]
        wins = sr["wins"]
        losses = sr["losses"]
        p = wins / count if count > 0 else 0.5

        avg_win = sr["total_pnl"] / wins if wins > 0 else 1.0
        avg_loss_val = abs(sr["total_pnl"] - (avg_win * wins)) / losses if losses > 0 else 1.0
        if avg_loss_val <= 0:
            avg_loss_val = 1.0

        b = abs(avg_win) / avg_loss_val if avg_loss_val > 0 else 1.0
        q = 1 - p

        kelly = (p * b - q) / b if b > 0 else 0

        # Ограничиваем Kelly: используем половину (half-Kelly для безопасности)
        half_kelly = kelly * 0.5

        # Добавляем данные strategy×pair если есть
        pair_bonus = 0.0
        if sp and sp.get("count", 0) >= self.MIN_TRADES_FOR_ADJUSTMENT:
            sp_wr = sp["wins"] / sp["count"]
            sp_r = sp["total_r"] / sp["count"] if sp["count"] > 0 else 0
            if sp_wr > 0.55 and sp_r > 0.5:
                pair_bonus = 0.1
            elif sp_wr < 0.35 or sp_r < -0.5:
                pair_bonus = -0.15

        # Confidence: растёт логарифмически с количеством данных
        confidence = min(1.0, math.log(count + 1) / math.log(50))

        # Финальный множитель
        # Kelly > 0 → можно увеличивать, Kelly < 0 → уменьшать
        if half_kelly > 0:
            mult = 1.0 + min(0.5, half_kelly * confidence) + pair_bonus
        else:
            mult = max(0.5, 1.0 + half_kelly * confidence + pair_bonus)

        mult = max(0.5, min(1.5, mult))

        log.debug(f"Brain sizing: {strategy}/{regime}/{pair} → "
                  f"kelly={kelly:.3f} conf={confidence:.2f} mult={mult:.2f}")
        return round(mult, 2)

    def get_strategy_ranking(self, regime: str) -> list:
        """
        Вернуть рейтинг стратегий для данного режима.
        Возвращает [(strategy, winrate, avg_r, count), ...] отсортированный.
        """
        ranking = []
        for key, stats in self.strategy_regime.items():
            strat, reg = key.split("|", 1)
            if reg != regime or stats["count"] < 3:
                continue
            wr = stats["wins"] / stats["count"] * 100 if stats["count"] else 0
            avg_r = stats["total_r"] / stats["count"] if stats["count"] else 0
            avg_pnl = stats["total_pnl"] / stats["count"] if stats["count"] else 0
            ranking.append({
                "strategy": strat,
                "winrate": round(wr, 1),
                "avg_r": round(avg_r, 2),
                "avg_pnl": round(avg_pnl, 2),
                "trades": stats["count"],
            })
        ranking.sort(key=lambda x: x["avg_r"], reverse=True)
        return ranking

    def get_status(self) -> dict:
        """Статус мозга для GUI."""
        # Лучшие и худшие комбинации
        best_combo = None
        worst_combo = None
        best_score = -999
        worst_score = 999

        for key, stats in self.strategy_regime.items():
            if stats["count"] < self.MIN_TRADES_FOR_ADJUSTMENT:
                continue
            avg_r = stats["total_r"] / stats["count"]
            if avg_r > best_score:
                best_score = avg_r
                best_combo = key
            if avg_r < worst_score:
                worst_score = avg_r
                worst_combo = key

        return {
            "total_learned": self.total_trades_learned,
            "unique_combos": len(self.strategy_regime),
            "unique_pairs": len(self.strategy_pair),
            "best_combo": best_combo,
            "best_combo_r": round(best_score, 2) if best_combo else 0,
            "worst_combo": worst_combo,
            "worst_combo_r": round(worst_score, 2) if worst_combo else 0,
            "ready": self.total_trades_learned >= self.MIN_TRADES_FOR_ADJUSTMENT,
        }

    # ═══════════════════════════════════════════════════════════
    #  ВНУТРЕННИЕ МЕТОДЫ
    # ═══════════════════════════════════════════════════════════

    def _calc_adjustment(self, stats: dict) -> int:
        """Рассчитать корректировку score на основе статистики."""
        count = stats["count"]
        if count == 0:
            return 0

        winrate = stats["wins"] / count
        avg_pnl = stats["total_pnl"] / count
        avg_r = stats.get("total_r", 0) / count if "total_r" in stats else 0

        # Комбинированный score:
        # - Winrate > 50% → положительно
        # - avg_r > 1.0 → положительно
        # - avg_pnl > 0 → положительно
        wr_score = (winrate - 0.5) * 2  # -1..+1
        r_score = min(1.0, max(-1.0, (avg_r - 0.5) / 2.0))  # нормализуем
        pnl_score = min(1.0, max(-1.0, avg_pnl / 5.0))  # нормализуем

        combined = wr_score * 0.4 + r_score * 0.35 + pnl_score * 0.25

        # Уверенность растёт с количеством сделок (логарифмически)
        confidence = min(1.0, math.log(count + 1) / math.log(50))

        adjustment = combined * self.MAX_ADJUSTMENT * confidence
        return int(max(-self.MAX_ADJUSTMENT, min(self.MAX_ADJUSTMENT, adjustment)))

    @staticmethod
    def _get_session(timestamp: float) -> str:
        """Определить торговую сессию по времени (UTC)."""
        hour = int((timestamp % 86400) / 3600)
        if 0 <= hour < 8:
            return "asia"
        elif 8 <= hour < 14:
            return "europe"
        elif 14 <= hour < 21:
            return "us"
        else:
            return "late_us"

    @staticmethod
    def _score_to_bucket(score: int) -> str:
        """Score → bucket для анализа."""
        if score < 40:
            return "low"
        elif score < 55:
            return "medium_low"
        elif score < 70:
            return "medium"
        elif score < 85:
            return "high"
        else:
            return "very_high"

    # ═══════════════════════════════════════════════════════════
    #  PERSISTENCE
    # ═══════════════════════════════════════════════════════════

    def save(self):
        """Сохранить состояние мозга на диск."""
        try:
            state = {
                "version": self.version,
                "total_trades_learned": self.total_trades_learned,
                "strategy_regime": dict(self.strategy_regime),
                "strategy_pair": dict(self.strategy_pair),
                "strategy_session": dict(self.strategy_session),
                "score_buckets": dict(self.score_buckets),
                "saved_at": time.time(),
            }
            tmp = self._brain_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, ensure_ascii=False)
            # Атомарная замена
            if os.path.exists(self._brain_path):
                os.replace(tmp, self._brain_path)
            else:
                os.rename(tmp, self._brain_path)
            self.last_save = time.time()
            log.debug(f"Brain saved: {self.total_trades_learned} trades")
        except Exception as e:
            log.error(f"Brain save error: {e}")

    def _load(self):
        """Загрузить состояние мозга с диска."""
        if not os.path.exists(self._brain_path):
            return
        try:
            with open(self._brain_path, "r", encoding="utf-8") as f:
                state = json.load(f)
            self.total_trades_learned = state.get("total_trades_learned", 0)
            for k, v in state.get("strategy_regime", {}).items():
                self.strategy_regime[k] = v
            for k, v in state.get("strategy_pair", {}).items():
                self.strategy_pair[k] = v
            for k, v in state.get("strategy_session", {}).items():
                self.strategy_session[k] = v
            for k, v in state.get("score_buckets", {}).items():
                self.score_buckets[k] = v
            log.info(f"Brain loaded from disk: {self.total_trades_learned} trades")
        except Exception as e:
            log.error(f"Brain load error: {e}")
