# free signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX Full System Backtest
Тестирует ВСЕ активные стратегии из config.yaml на исторических данных.
Выводит PnL, Winrate, Profit Factor, Max Drawdown по каждой паре и стратегии.
"""
import sys
import os
import yaml
import logging

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.backtest import BacktestConfig, BacktestEngine, MultiPairBacktest
from exchanges.binance import BinanceExchange

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")

def main():
    with open("config.yaml", "r", encoding="utf-8") as f:
        full_config = yaml.safe_load(f)
    
    # Собираем список АКТИВНЫХ стратегий из конфига
    active_strategies = []
    for name, cfg in full_config.get("strategies", {}).items():
        if cfg.get("enabled", False):
            active_strategies.append(name)
    
    if not active_strategies:
        print("ERROR: No active strategies in config.yaml!")
        return
        
    print(f"Active strategies: {active_strategies}")
    
    exchange = BinanceExchange(api_key="", api_secret="", testnet=False)
    
    bt_config = BacktestConfig(
        pair="BTCUSDT",
        timeframe="15m",
        higher_tf="1h",
        kline_limit=1000,
        initial_balance=10000.0,
        leverage=full_config.get("leverage", 5),
        position_size_pct=full_config.get("position_size_pct", 5.0),
        min_score=full_config.get("min_score", 60),
        strategies=active_strategies
    )
    
    pairs = full_config.get("pairs", ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"])
    
    print(f"\n{'='*60}")
    print(f"  VORTEX BACKTEST - {len(pairs)} par x {len(active_strategies)} strategies")
    print(f"  Timeframe: {bt_config.timeframe} | Leverage: {bt_config.leverage}x")
    print(f"  Balance: ${bt_config.initial_balance:,.0f} | Min Score: {bt_config.min_score}")
    print(f"{'='*60}\n")
    
    engine = MultiPairBacktest(exchange, pairs, bt_config, full_config)
    result = engine.run()
    
    if result.status == "done":
        print(f"\n{'='*60}")
        print(f"  BACKTEST RESULTS")
        print(f"{'='*60}")
        print(f"  Total trades:    {result.total_trades}")
        print(f"  Winrate:         {result.winrate:.1f}%")
        print(f"  PnL:             {result.total_pnl_pct:+.2f}%")
        print(f"  Profit Factor:   {result.profit_factor}")
        print(f"  Max Drawdown:    {result.max_drawdown_pct:.2f}%")
        
        print(f"\n  --- Per Pair ---")
        for pair, data in result.pair_breakdown.items():
            mark = "[+]" if float(data.get('pnl', 0)) > 0 else "[-]"
            print(f"  {mark} {pair}: {data['trades']} trades | WR {data['winrate']}% | PnL {data['pnl']}% | PF {data['pf']}")
            
        print(f"\n  --- Per Strategy ---")
        for strat, data in result.strategy_breakdown.items():
            mark = "[+]" if float(data.get('pnl', 0)) > 0 else "[-]"
            print(f"  {mark} {strat}: {data['trades']} trades | WR {data['winrate']}% | PnL {data['pnl']}%")
        
        print(f"\n{'='*60}")
        
        # Вердикт
        if result.total_pnl_pct > 0 and result.winrate > 40:
            print("  >>> SYSTEM IS PROFITABLE - Ready for Paper Trading!")
        elif result.total_pnl_pct > 0:
            print("  >>> Profitable but low Winrate - needs filter tuning.")
        else:
            print("  >>> System is unprofitable - needs parameter review.")
        print(f"{'='*60}")
    else:
        print(f"Backtest failed: {result.error}")

if __name__ == '__main__':
    main()
