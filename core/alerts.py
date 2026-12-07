"""
VORTEX — Sound Alerts + Desktop Notifications

Звуковые оповещения и всплывающие уведомления о сделках.
Работает на Windows через встроенный winsound (0 зависимостей).

Типы событий:
  - trade_open:  открытие позиции
  - trade_close: закрытие (win/loss)
  - tp_hit:      тейк-профит сработал
  - sl_hit:      стоп-лосс сработал
  - risk_stop:   дневной лимит потерь
  - signal:      новый сильный сигнал (score ≥ 80)
"""

import time
import logging
import threading
from collections import deque

log = logging.getLogger("vortex.alerts")

# Попытка импорта winsound (Windows-only)
try:
    import winsound
    _HAS_WINSOUND = True
except ImportError:
    _HAS_WINSOUND = False

# ═══════════════════════════════════════════════════════════
#  SOUND DEFINITIONS — частоты и длительности
# ═══════════════════════════════════════════════════════════

SOUNDS = {
    # (frequency_hz, duration_ms) или список для мелодий
    "trade_open":   [(800, 150), (1000, 150)],           # восходящий тон
    "trade_win":    [(1000, 100), (1200, 100), (1500, 200)],  # мажорная мелодия
    "trade_loss":   [(500, 200), (350, 300)],             # нисходящий тон
    "tp_hit":       [(1200, 100), (1400, 150)],           # TP!
    "sl_hit":       [(400, 300)],                         # низкий тон
    "risk_stop":    [(600, 200), (400, 200), (300, 400)], # тревога
    "signal_strong":[(900, 80), (1100, 80)],              # быстрый бип
}


# ═══════════════════════════════════════════════════════════
#  NOTIFICATION ITEM
# ═══════════════════════════════════════════════════════════

class Notification:
    """Одно уведомление для GUI панели."""

    __slots__ = ("ts", "type", "title", "message", "color", "pair", "pnl")

    def __init__(self, ntype: str, title: str, message: str,
                 color: str = "#c9d1d9", pair: str = "", pnl: float = 0):
        self.ts = time.time()
        self.type = ntype
        self.title = title
        self.message = message
        self.color = color
        self.pair = pair
        self.pnl = pnl

    def age_str(self) -> str:
        """Время с момента события."""
        age = time.time() - self.ts
        if age < 60:
            return f"{int(age)}с назад"
        elif age < 3600:
            return f"{int(age // 60)}м назад"
        else:
            return f"{int(age // 3600)}ч {int((age % 3600) // 60)}м назад"


# ═══════════════════════════════════════════════════════════
#  ALERT MANAGER — singleton
# ═══════════════════════════════════════════════════════════

class AlertManager:
    """
    Управление звуковыми оповещениями и уведомлениями.

    GUI читает notifications deque для отображения.
    Звуки проигрываются в отдельном потоке (не блокируют).
    """

    MAX_NOTIFICATIONS = 100  # хранить последних N

    def __init__(self):
        self.sound_enabled = True
        self.notifications: deque[Notification] = deque(maxlen=self.MAX_NOTIFICATIONS)
        self._sound_queue: list[str] = []
        self._sound_lock = threading.Lock()
        self._unread_count = 0

        # Запуск звукового потока
        t = threading.Thread(target=self._sound_loop, daemon=True)
        t.start()

    # ── Public API ──

    def on_trade_open(self, pair: str, side: str, entry: float,
                      strategy: str, score: int):
        """Вызывается при открытии позиции."""
        arrow = "▲" if side == "long" else "▼"
        title = f"{arrow} OPEN {side.upper()} {pair}"
        msg = f"Вход @ {entry:.6g} | {strategy} | score {score}"
        color = "#3fb950" if side == "long" else "#f85149"

        self._add(Notification("trade_open", title, msg, color, pair))
        self._play("trade_open")

    def on_trade_close(self, pair: str, side: str, pnl_pct: float,
                       r_mult: float, reason: str, strategy: str):
        """Вызывается при закрытии позиции."""
        is_win = pnl_pct > 0
        emoji = "✅" if is_win else "❌"
        title = f"{emoji} CLOSE {pair} {pnl_pct:+.2f}%"
        msg = (f"{side.upper()} | {r_mult:+.1f}R | {reason} | {strategy}")
        color = "#3fb950" if is_win else "#f85149"

        self._add(Notification("trade_close", title, msg, color, pair, pnl_pct))
        self._play("trade_win" if is_win else "trade_loss")

    def on_tp_hit(self, pair: str, tp_num: int, price: float):
        """Вызывается при срабатывании TP."""
        title = f"TP{tp_num} {pair}"
        msg = f"Частичное закрытие @ {price:.6g}"
        self._add(Notification("tp_hit", title, msg, "#f0883e", pair))
        self._play("tp_hit")

    def on_sl_hit(self, pair: str, price: float):
        """Вызывается при срабатывании SL."""
        title = f"SL {pair}"
        msg = f"Стоп-лосс @ {price:.6g}"
        self._add(Notification("sl_hit", title, msg, "#f85149", pair))
        self._play("sl_hit")

    def on_risk_stop(self, reason: str):
        """Вызывается при дневном стопе / cooldown."""
        title = "⚠ RISK STOP"
        msg = reason
        self._add(Notification("risk_stop", title, msg, "#f85149"))
        self._play("risk_stop")

    def on_signal(self, pair: str, side: str, score: int, strategy: str):
        """Вызывается при сильном сигнале (score ≥ 80)."""
        if score < 80:
            return
        arrow = "▲" if side == "long" else "▼"
        title = f"SIGNAL {arrow} {pair}"
        msg = f"Score {score} | {strategy}"
        color = "#58a6ff"
        self._add(Notification("signal", title, msg, color, pair))
        self._play("signal_strong")

    def get_notifications(self, limit: int = 50) -> list[Notification]:
        """Вернуть последние N уведомлений (новые первые)."""
        items = list(self.notifications)
        items.reverse()
        return items[:limit]

    def get_unread_count(self) -> int:
        return self._unread_count

    def mark_read(self):
        self._unread_count = 0

    def toggle_sound(self, enabled: bool):
        self.sound_enabled = enabled

    # ── Internal ──

    def _add(self, notif: Notification):
        self.notifications.append(notif)
        self._unread_count += 1
        log.debug(f"Alert: {notif.title} — {notif.message}")

    def _play(self, sound_name: str):
        if not self.sound_enabled or not _HAS_WINSOUND:
            return
        with self._sound_lock:
            self._sound_queue.append(sound_name)

    def _sound_loop(self):
        """Фоновый поток: проигрывает звуки из очереди."""
        while True:
            try:
                name = None
                with self._sound_lock:
                    if self._sound_queue:
                        name = self._sound_queue.pop(0)

                if name and _HAS_WINSOUND:
                    tones = SOUNDS.get(name, [(600, 150)])
                    for freq, dur in tones:
                        try:
                            winsound.Beep(freq, dur)
                        except Exception:
                            pass
                else:
                    time.sleep(0.1)
            except Exception:
                time.sleep(0.5)


# ═══════════════════════════════════════════════════════════
#  SINGLETON
# ═══════════════════════════════════════════════════════════

alert_manager = AlertManager()
