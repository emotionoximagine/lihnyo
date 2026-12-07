# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX Trading Bot — Entry Point
Запуск бота, загрузка конфига, инициализация биржи
"""

import sys
import os
import signal
import logging
import yaml
import time

# Добавляем корневую папку в path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from exchanges.binance import BinanceExchange
from core.engine import VortexEngine
from core.logger import VortexLogger, TelegramNotifier
from web.server import VortexWeb


def load_config(path: str = "config.yaml") -> dict:
    """Загрузить конфигурацию"""
    config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
    if not os.path.exists(config_path):
        print(f"Config not found: {config_path}")
        sys.exit(1)

    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    return config


def setup_logging(level: str = "INFO") -> None:
    """Настроить логирование"""
    log_level = getattr(logging, level.upper(), logging.INFO)

    formatter = logging.Formatter(
        "%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    # Console handler
    console = logging.StreamHandler()
    console.setLevel(log_level)
    console.setFormatter(formatter)

    # File handler
    log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, f"vortex_{time.strftime('%Y%m%d')}.log")

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)

    # Root logger
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(console)
    root.addHandler(file_handler)


def create_exchange(config: dict):
    """Создать объект биржи по конфигу"""
    active = config.get("active_exchange", "binance")

    if active == "binance":
        ex_config = config.get("exchanges", {}).get("binance", {})
        return BinanceExchange(
            api_key=ex_config.get("api_key", ""),
            api_secret=ex_config.get("api_secret", ""),
            testnet=ex_config.get("testnet", False)
        )
    else:
        raise ValueError(f"Exchange not supported yet: {active}")


def main():
    print("=" * 50)
    print("  VORTEX Trading Bot")
    print("  Multi-Strategy | Smart Money | Order Flow")
    print("=" * 50)
    print()

    # 1. Config
    config = load_config()
    setup_logging(config.get("log_level", "INFO"))
    log = logging.getLogger("vortex.main")

    # 2. Logger (Telegram)
    tg = TelegramNotifier(
        token=config.get("telegram_token", ""),
        chat_id=config.get("telegram_chat_id", "")
    )
    vortex_logger = VortexLogger(telegram=tg)

    # 3. Exchange
    exchange = create_exchange(config)
    log.info(f"Exchange: {config.get('active_exchange', 'binance')}")

    # 4. Engine
    engine = VortexEngine(exchange, config, vortex_logger)

    # 5. Graceful shutdown
    def shutdown(sig, frame):
        log.info("Shutdown signal received...")
        engine.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    # 6. Web interface
    if config.get("web_enabled", True):
        web_host = config.get("web_host", "127.0.0.1")
        web_port = config.get("web_port", 5000)
        web = VortexWeb(engine=engine, host=web_host, port=web_port)
        web.start()

    # 7. Start
    mode = "PAPER" if config.get("paper_mode", True) else "LIVE"
    log.info(f"Starting VORTEX in {mode} mode...")
    log.info(f"Pairs: {len(config.get('pairs', []))}")
    log.info(f"Strategies: {[k for k, v in config.get('strategies', {}).items() if v.get('enabled')]}")

    engine.start()

    # 8. Keep alive
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        log.info("Keyboard interrupt — stopping...")
        engine.stop()


if __name__ == "__main__":
    main()
