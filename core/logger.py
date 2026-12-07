# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Logger + Telegram Notifications
"""

import logging
import threading
import time
import json
from urllib.request import urlopen, Request
from urllib.error import URLError


def setup_logging(level: str = "INFO") -> None:
    """Настройка логирования для всего VORTEX"""
    fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format=fmt,
        datefmt="%H:%M:%S"
    )


class TelegramNotifier:
    """Отправка уведомлений в Telegram"""

    def __init__(self, token: str, chat_id: str):
        self.token = token
        self.chat_id = chat_id
        self.enabled = bool(token and chat_id)
        self._queue: list[str] = []
        self._lock = threading.Lock()

        if self.enabled:
            t = threading.Thread(target=self._sender_loop, daemon=True)
            t.start()

    def send(self, message: str) -> None:
        """Добавить сообщение в очередь отправки"""
        if not self.enabled:
            return
        with self._lock:
            self._queue.append(message)

    def _sender_loop(self) -> None:
        """Фоновая отправка сообщений (не блокирует основной поток)"""
        while True:
            try:
                msg = None
                with self._lock:
                    if self._queue:
                        msg = self._queue.pop(0)

                if msg:
                    self._send_telegram(msg)
                else:
                    time.sleep(1)
            except Exception:
                time.sleep(5)

    def _send_telegram(self, text: str) -> None:
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        data = json.dumps({
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML"
        }).encode()
        req = Request(url, data=data, headers={"Content-Type": "application/json"})
        try:
            urlopen(req, timeout=10)
        except URLError:
            pass  # Telegram недоступен — не критично


class VortexLogger:
    """Логгер VORTEX — консоль + Telegram"""

    def __init__(self, telegram: TelegramNotifier = None):
        self.log = logging.getLogger("vortex")
        self.telegram = telegram

    def info(self, msg: str, notify: bool = False) -> None:
        self.log.info(msg)
        if notify and self.telegram:
            self.telegram.send(msg)

    def trade(self, msg: str) -> None:
        """Сделки — всегда в Telegram"""
        self.log.info(f"TRADE: {msg}")
        if self.telegram:
            self.telegram.send(f"VORTEX {msg}")

    def signal(self, msg: str) -> None:
        """Сигнал — логируем, не отправляем в TG"""
        self.log.info(f"SIGNAL: {msg}")

    def warning(self, msg: str) -> None:
        self.log.warning(msg)

    def error(self, msg: str, notify: bool = True) -> None:
        self.log.error(msg)
        if notify and self.telegram:
            self.telegram.send(f"ERROR: {msg}")
