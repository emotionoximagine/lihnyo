# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX Trading Bot — Entry Point
Мульти-стратегия, мульти-биржа, автономный торговый бот

Запуск: python vortex.py
"""

import sys
import os
import signal
import yaml
import logging

# Добавляем корень проекта в path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from exchanges.binance import BinanceExchange
from core.engine import VortexEngine
from core.logger import setup_logging, TelegramNotifier, VortexLogger


def load_config(path: str = "config.yaml") -> dict:
    """Загрузить конфигурацию"""
    config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def create_exchange(config: dict):
    """Создать биржу по конфигу"""
    active = config.get("active_exchange", "binance")
    ex_cfg = config.get("exchanges", {}).get(active, {})

    if active == "binance":
        return BinanceExchange(
            api_key=ex_cfg.get("api_key", ""),
            api_secret=ex_cfg.get("api_secret", ""),
            testnet=ex_cfg.get("testnet", False)
        )
    # TODO: bybit, htx
    else:
        raise ValueError(f"Unknown exchange: {active}")


def main():
    # Загружаем конфиг
    config = load_config()

    # Логирование
    setup_logging(config.get("log_level", "INFO"))
    log = logging.getLogger("vortex")

    # Telegram
    tg_token = config.get("telegram_token", "")
    tg_chat = config.get("telegram_chat_id", "")
    telegram = TelegramNotifier(tg_token, tg_chat)
    logger = VortexLogger(telegram)

    # Биржа
    exchange = create_exchange(config)

    # Движок
    engine = VortexEngine(exchange, config, logger)

    # Graceful shutdown
    def _shutdown(sig, frame):
        log.info("Shutting down...")
        engine.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    # Старт
    print()
    print("  === VORTEX Trading Bot v1.0 ===")
    print("  Multi-Strategy | Multi-Exchange | AI")
    print()

    mode = "PAPER" if config.get("paper_mode", True) else "LIVE"
    print(f"  Mode: {mode}")
    print(f"  Exchange: {config.get('active_exchange', 'binance')}")
    print(f"  Pairs: {len(config.get('pairs', []))}")
    print(f"  Timeframe: {config.get('timeframe', '15m')}")
    print()

    engine.start()

    # Держим главный поток живым
    try:
        while True:
            import time
            time.sleep(1)
    except KeyboardInterrupt:
        engine.stop()


if __name__ == "__main__":
    main()
