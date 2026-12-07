# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX Historical Data Collector.

Загружает историю (klines) за последние N месяцев для всех пар,
используемых в торговле. Данные сохраняются локально для:
1. Walk-Forward тестирования
2. Обучения ML Ensemble (batch learn)
3. Формирования базы FeatureStore
"""

import os
import time
import json
import logging
import argparse
from datetime import datetime, timedelta

# Добавляем корень проекта в sys.path
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from exchanges.binance import BinanceExchange
from core.logger import setup_logging

log = logging.getLogger("vortex.data_collector")


def download_history(exchange: BinanceExchange, pair: str, timeframe: str, 
                     days: int, save_dir: str):
    """Скачать историю для одной пары."""
    log.info(f"[{pair}] Downloading {days} days of {timeframe} data...")
    
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - (days * 24 * 60 * 60 * 1000)
    
    # Binance limit is 1500 per request
    limit = 1500
    tf_minutes = int(timeframe.replace("m", "").replace("h", "0"))
    if "h" in timeframe: tf_minutes *= 60
    tf_ms = tf_minutes * 60 * 1000
    
    all_klines = []
    current_start = start_ms
    
    while current_start < end_ms:
        try:
            klines = exchange.get_klines(
                pair, timeframe, limit=limit,
                start_time=current_start, end_time=end_ms
            )
            
            if not klines:
                break
                
            all_klines.extend(klines)
            log.info(f"[{pair}] Fetched {len(klines)} klines, total: {len(all_klines)}")
            
            # Next batch
            last_ts = klines[-1].ts
            current_start = last_ts + tf_ms
            
            # Rate limit protection
            time.sleep(0.2)
            
        except Exception as e:
            log.error(f"[{pair}] Error fetching data: {e}")
            time.sleep(2)
            
    if not all_klines:
        log.warning(f"[{pair}] No data downloaded.")
        return
        
    # Сохраняем в JSON
    filename = f"{pair}_{timeframe}_{days}d.json"
    filepath = os.path.join(save_dir, filename)
    
    data_to_save = [
        {
            "ts": k.ts,
            "open": k.open,
            "high": k.high,
            "low": k.low,
            "close": k.close,
            "vol": k.volume
        }
        for k in all_klines
    ]
    
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data_to_save, f)
        
    log.info(f"[{pair}] Saved {len(data_to_save)} klines to {filepath}")


def main():
    parser = argparse.ArgumentParser(description="VORTEX Data Collector")
    parser.add_argument("--days", type=int, default=180, help="Days to download (default: 180)")
    parser.add_argument("--tf", type=str, default="15m", help="Timeframe (default: 15m)")
    parser.add_argument("--pairs", type=str, help="Comma separated pairs (default: from config)")
    args = parser.parse_args()
    
    setup_logging(level="INFO")
    
    # Load config to get API keys and default pairs
    config_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.yaml")
    try:
        import yaml
        with open(config_path, "r", encoding="utf-8") as f:
            config = yaml.safe_load(f)
    except Exception as e:
        log.error(f"Failed to load config.yaml: {e}")
        return

    ex_cfg = config.get("exchanges", {}).get(config.get("active_exchange", "binance"), {})
    exchange = BinanceExchange(
        api_key=ex_cfg.get("api_key", ""),
        api_secret=ex_cfg.get("api_secret", "")
    )
    
    pairs = args.pairs.split(",") if args.pairs else config.get("pairs", [])
    if not pairs:
        log.error("No pairs specified and none in config.yaml")
        return
        
    save_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data_save", "history")
    os.makedirs(save_dir, exist_ok=True)
    
    log.info(f"Starting historical data collection for {len(pairs)} pairs...")
    log.info(f"Target: {args.days} days, timeframe: {args.tf}")
    
    for pair in pairs:
        download_history(exchange, pair, args.tf, args.days, save_dir)
        
    log.info("Data collection complete.")


if __name__ == "__main__":
    main()
