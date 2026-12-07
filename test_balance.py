# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""
Diagnostika Binance Futures.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yaml, time

def main():
    with open("config.yaml", "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    ex_cfg = config.get("exchanges", {}).get("binance", {})
    api_key = ex_cfg.get("api_key", "")
    api_secret = ex_cfg.get("api_secret", "")

    print("=" * 60)
    print("VORTEX - Diagnostika Binance Futures API")
    print("=" * 60)
    print(f"API Key: {api_key[:8]}...{api_key[-4:]}")
    print(f"Testnet: {ex_cfg.get('testnet', False)}")
    print()

    from exchanges.binance import BinanceExchange
    exchange = BinanceExchange(
        api_key=api_key, api_secret=api_secret,
        testnet=ex_cfg.get("testnet", False)
    )

    # 1. Server time
    print("[1] Server time check...")
    try:
        local_ms = int(time.time() * 1000)
        server_ms = exchange.get_server_time()
        offset = server_ms - local_ms
        print(f"    Local time (ms):  {local_ms}")
        print(f"    Server time (ms): {server_ms}")
        print(f"    Offset: {offset} ms")
        print(f"    _time_offset stored: {exchange._time_offset}")
        if abs(offset) > 5000:
            print(f"    [!] BIG OFFSET! This was causing errors.")
        else:
            print(f"    [OK] Time is synced.")
    except Exception as e:
        print(f"    [ERR] {e}")
    print()

    # 2. Balance
    print("[2] Balance request (/fapi/v2/balance)...")
    try:
        balance = exchange.get_balance()
        print(f"    Total:          ${balance.total:.4f}")
        print(f"    Available:      ${balance.available:.4f}")
        print(f"    Unrealized PnL: ${balance.unrealized_pnl:.4f}")
        if balance.total > 0:
            print(f"    [OK] Balance received!")
        else:
            print(f"    [!] Balance = 0. No funds on futures?")
    except Exception as e:
        print(f"    [ERR] {e}")
    print()

    # 3. Account info
    print("[3] Account info (/fapi/v2/account)...")
    try:
        info = exchange.get_account_info()
        print(f"    Total Wallet:   ${info['total_balance']:.4f}")
        print(f"    Available:      ${info['available_balance']:.4f}")
        print(f"    Unrealized PnL: ${info['total_unrealized_pnl']:.4f}")
        print(f"    Fee Tier:       {info['fee_tier']}")
        print(f"    Can Trade:      {info['can_trade']}")
        if info['can_trade']:
            print(f"    [OK] Trading allowed!")
        else:
            print(f"    [ERR] Trading DISABLED!")
    except Exception as e:
        print(f"    [ERR] {e}")
    print()

    # 4. Prices
    print("[4] Price request BTCUSDT...")
    try:
        price = exchange.get_price("BTCUSDT")
        print(f"    BTC/USDT: ${price:,.2f}")
        print(f"    [OK] Market data available!")
    except Exception as e:
        print(f"    [ERR] {e}")

    print()
    print("=" * 60)
    print("Done.")
    print("=" * 60)

if __name__ == "__main__":
    main()
