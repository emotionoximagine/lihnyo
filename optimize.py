import sys
import os
import yaml
import logging

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.backtest import BacktestConfig, BacktestEngine
from exchanges.binance import BinanceExchange

logging.basicConfig(level=logging.WARNING)

def main():
    with open("config.yaml", "r", encoding="utf-8") as f:
        full_config = yaml.safe_load(f)
    
    exchange = BinanceExchange(api_key="", api_secret="", testnet=False)
    
    # We will test combinations of min_score and sl_mult
    min_scores = [65, 70, 75, 80, 85]
    sl_mults = [1.5, 2.0]
    
    best_pnl = -999
    best_params = None
    best_result = None
    
    print("Starting min_score optimization for BTCUSDT...")
    
    for score in min_scores:
        for sl in sl_mults:
            bt_config = BacktestConfig(
                pair="BTCUSDT",
                timeframe="15m",
                higher_tf="1h",
                kline_limit=1000,
                initial_balance=10000.0,
                leverage=5,
                position_size_pct=5.0,
                min_score=score,
                sl_mult=sl,
                tp1_mult=1.5,
                tp2_mult=2.5,
                tp3_mult=4.0
            )
            
            engine = BacktestEngine(exchange, bt_config, full_config)
            result = engine.run()
            
            if result.status == "done":
                pnl = result.total_pnl_pct
                print(f"Tested Score={score}, SL={sl} -> PnL: {pnl:+.2f}%, WR: {result.winrate:.1f}%, Trades: {result.total_trades}")
                if pnl > best_pnl:
                    best_pnl = pnl
                    best_params = (score, sl)
                    best_result = result

    if best_result:
        print("\n=== Best Configuration Found ===")
        print(f"Min Score: {best_params[0]}, SL Mult: {best_params[1]}")
        print(f"Total Trades: {best_result.total_trades}")
        print(f"Winrate: {best_result.winrate:.1f}%")
        print(f"PnL: {best_result.total_pnl_pct:+.2f}%")
        print(f"Profit Factor: {best_result.profit_factor}")
        print(f"Max Drawdown: {best_result.max_drawdown_pct:.2f}%")

if __name__ == '__main__':
    main()
