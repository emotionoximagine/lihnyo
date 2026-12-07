"""
VORTEX — Market Data Manager (Full Implementation)
Единый источник данных: свечи (REST + WebSocket), кэш, мульти-таймфрейм,
реалтайм trades, mark prices, ticker data
"""

import time
import threading
import logging
from typing import Optional, Callable
from collections import defaultdict
from exchanges.base import Exchange, Kline

log = logging.getLogger("vortex.data")


class MarketData:
    """
    Централизованный кэш рыночных данных.
    - Загружает свечи через REST при старте
    - Обновляет через WebSocket в реалтайме
    - Хранит несколько таймфреймов (MTF)
    - Хранит текущие цены (mark price)
    - Хранит реалтайм trades для order flow анализа
    - Callbacks на новую свечу / обновление цены
    """

    def __init__(self, exchange: Exchange, pairs: list[str],
                 timeframes: list[str] = None, kline_limit: int = 200):
        self.exchange = exchange
        self.pairs = list(pairs)
        self.timeframes = timeframes or ["15m"]
        self.kline_limit = kline_limit

        # Кэш свечей: "BTCUSDT_15m" → [Kline, ...]
        self._klines: dict[str, list[Kline]] = {}

        # Текущие цены (mark price из WS)
        self._prices: dict[str, float] = {}

        # Последнее обновление цены
        self._price_ts: dict[str, float] = {}

        # Реалтайм trades (для order flow)
        self._recent_trades: dict[str, list[dict]] = defaultdict(list)
        self._max_trades = 500  # на пару

        # 24h тикер кэш
        self._tickers: dict[str, dict] = {}
        self._ticker_ts: float = 0

        # Callbacks
        self._on_kline_close: list[Callable] = []
        self._on_price_update: list[Callable] = []

        self._lock = threading.RLock()
        self._ws_running = False

        # Статистика
        self._stats = {
            "kline_updates": 0,
            "price_updates": 0,
            "trade_updates": 0,
        }

    def load_initial(self) -> None:
        """Загрузить начальные данные через REST (при старте)"""
        log.info(f"Loading klines: {len(self.pairs)} pairs x {len(self.timeframes)} timeframes...")
        total = 0
        errors = 0

        for pair in self.pairs:
            for tf in self.timeframes:
                try:
                    klines = self.exchange.get_klines(pair, tf, self.kline_limit)
                    key = f"{pair}_{tf}"
                    with self._lock:
                        self._klines[key] = klines
                    if klines:
                        with self._lock:
                            self._prices[pair] = klines[-1].close
                            self._price_ts[pair] = time.time()
                    total += 1
                except Exception as e:
                    errors += 1
                    log.warning(f"Failed to load {pair} {tf}: {e}")

        log.info(f"Loaded {total} kline sets ({errors} errors), {len(self._prices)} prices")

        # Загружаем 24h тикеры
        self._refresh_tickers()

    def start_ws(self) -> None:
        """Запустить WebSocket потоки"""
        if self._ws_running:
            return
        self._ws_running = True

        # Kline WS для каждого TF
        for tf in self.timeframes:
            self.exchange.start_kline_ws(self.pairs, tf, self._on_kline)

        # Mark price WS
        self.exchange.start_mark_price_ws(self.pairs, self._on_price)

        # Aggregated trades WS (для order flow)
        if hasattr(self.exchange, 'start_agg_trade_ws'):
            self.exchange.start_agg_trade_ws(self.pairs, self._on_trade)

        log.info("WebSocket streams started")

    def stop_ws(self) -> None:
        """Остановить WebSocket"""
        self._ws_running = False
        self.exchange.stop_ws()

    # ── Callbacks ────────────────────────────────────────────

    def on_kline_close(self, callback: Callable) -> None:
        """Подписка на закрытие свечи. callback(pair, timeframe, kline)"""
        self._on_kline_close.append(callback)

    def on_price_update(self, callback: Callable) -> None:
        """Подписка на обновление цены. callback(pair, price)"""
        self._on_price_update.append(callback)

    # ── WS Handlers ──────────────────────────────────────────

    def _on_kline(self, pair: str, kline: Kline, is_closed: bool,
                  timeframe: str = "") -> None:
        """Callback от WebSocket kline. timeframe передаётся из WS message."""
        self._stats["kline_updates"] += 1

        # Используем TF из WS message, или fallback на первый из списка
        tf = timeframe if timeframe in self.timeframes else self.timeframes[0]

        key = f"{pair}_{tf}"
        with self._lock:
            if key not in self._klines:
                self._klines[key] = []
            klines = self._klines[key]

            if is_closed:
                # Свеча закрылась — добавляем
                klines.append(kline)
                if len(klines) > self.kline_limit:
                    self._klines[key] = klines[-self.kline_limit:]

                # Callbacks
                for cb in self._on_kline_close:
                    try:
                        cb(pair, tf, kline)
                    except Exception as e:
                        log.debug(f"Kline close callback error: {e}")
            elif klines:
                # Обновляем текущую свечу
                klines[-1] = kline

            self._prices[pair] = kline.close
            self._price_ts[pair] = time.time()

    def _on_price(self, pair: str, price: float) -> None:
        """Callback от WebSocket mark price"""
        self._stats["price_updates"] += 1
        with self._lock:
            self._prices[pair] = price
            self._price_ts[pair] = time.time()

        for cb in self._on_price_update:
            try:
                cb(pair, price)
            except Exception:
                pass

    def _on_trade(self, pair: str, trade: dict) -> None:
        """Callback от WebSocket agg trades"""
        self._stats["trade_updates"] += 1
        with self._lock:
            trades = self._recent_trades[pair]
            trades.append(trade)
            if len(trades) > self._max_trades:
                self._recent_trades[pair] = trades[-self._max_trades:]

    # ── Public API ───────────────────────────────────────────

    def get_klines(self, pair: str, timeframe: str = None) -> list[Kline]:
        """Получить свечи из кэша с автоматическим REST fallback (если WS висит)"""
        tf = timeframe or self.timeframes[0]
        key = f"{pair}_{tf}"
        
        with self._lock:
            klines = list(self._klines.get(key, []))
            
        if not klines:
            # Если свечей нет вообще (например, позиция подхвачена, но пары не было в кэше)
            try:
                fresh = self.exchange.get_klines(pair, tf, self.kline_limit)
                if fresh:
                    with self._lock:
                        self._klines[key] = fresh
                        self._prices[pair] = fresh[-1].close
                        self._price_ts[pair] = time.time()
                    klines = fresh
            except Exception:
                pass
                
        if not klines:
            return []
            
        # Оптимизированный прямой фоллбэк: если свечи устарели (нет WS обновлений), грузим через REST
        last_ts = klines[-1].ts
        now_ms = time.time() * 1000
        
        tf_minutes = int(tf.replace("m", "").replace("h", "0"))
        if "h" in tf: tf_minutes *= 60
        tf_ms = tf_minutes * 60 * 1000
        
        # Если последняя свеча закрылась более 1 минуты назад и нет новой - данные зависли
        if now_ms > (last_ts + tf_ms + 60000):
            # Защита от спама запросов (не чаще раза в 10 секунд на пару)
            last_refresh = getattr(self, f"_last_refresh_{key}", 0)
            if time.time() - last_refresh > 10:
                setattr(self, f"_last_refresh_{key}", time.time())
                try:
                    fresh_klines = self.exchange.get_klines(pair, tf, self.kline_limit)
                    if fresh_klines:
                        with self._lock:
                            self._klines[key] = fresh_klines
                            self._prices[pair] = fresh_klines[-1].close
                            self._price_ts[pair] = time.time()
                        klines = fresh_klines
                        log.debug(f"[{pair}] Direct REST sync executed (WS was stale)")
                except Exception as e:
                    log.debug(f"[{pair}] REST fallback failed: {e}")
                    
        return klines

    def get_price(self, pair: str) -> float:
        """Текущая цена (mark price из WS)"""
        with self._lock:
            return self._prices.get(pair, 0.0)

    def get_all_prices(self) -> dict[str, float]:
        """Все текущие цены"""
        with self._lock:
            return dict(self._prices)

    def get_price_age(self, pair: str) -> float:
        """Возраст цены в секундах (как давно обновлялась)"""
        with self._lock:
            ts = self._price_ts.get(pair, 0)
            return time.time() - ts if ts > 0 else 999

    def is_price_fresh(self, pair: str, max_age: float = 30.0) -> bool:
        """Свежая ли цена"""
        return self.get_price_age(pair) < max_age

    def get_recent_trades(self, pair: str, limit: int = 100) -> list[dict]:
        """Последние trades для order flow анализа"""
        with self._lock:
            trades = self._recent_trades.get(pair, [])
            return list(trades[-limit:])

    def get_trade_flow(self, pair: str, seconds: int = 60) -> dict:
        """
        Анализ потока сделок за последние N секунд.
        Returns: {buy_vol, sell_vol, delta, buy_count, sell_count, big_trades}
        """
        with self._lock:
            trades = self._recent_trades.get(pair, [])

        cutoff = int(time.time() * 1000) - seconds * 1000
        recent = [t for t in trades if t.get("ts", 0) > cutoff]

        buy_vol = sum(t["qty"] * t["price"] for t in recent if t["side"] == "buy")
        sell_vol = sum(t["qty"] * t["price"] for t in recent if t["side"] == "sell")
        buy_count = sum(1 for t in recent if t["side"] == "buy")
        sell_count = sum(1 for t in recent if t["side"] == "sell")

        # Большие сделки (> среднего * 5)
        all_sizes = [t["qty"] * t["price"] for t in recent]
        avg_size = sum(all_sizes) / len(all_sizes) if all_sizes else 0
        big_trades = [t for t in recent if t["qty"] * t["price"] > avg_size * 5]

        return {
            "buy_vol": round(buy_vol, 2),
            "sell_vol": round(sell_vol, 2),
            "delta": round(buy_vol - sell_vol, 2),
            "buy_count": buy_count,
            "sell_count": sell_count,
            "total_trades": len(recent),
            "big_trades": len(big_trades),
            "big_buy": sum(1 for t in big_trades if t["side"] == "buy"),
            "big_sell": sum(1 for t in big_trades if t["side"] == "sell"),
            "avg_size": round(avg_size, 2),
        }

    def get_ticker(self, pair: str) -> dict:
        """24h тикер данные"""
        with self._lock:
            return self._tickers.get(pair, {})

    def refresh_pair(self, pair: str, timeframe: str = None) -> None:
        """Принудительно обновить свечи через REST"""
        tf = timeframe or self.timeframes[0]
        try:
            klines = self.exchange.get_klines(pair, tf, self.kline_limit)
            key = f"{pair}_{tf}"
            with self._lock:
                self._klines[key] = klines
                if klines:
                    self._prices[pair] = klines[-1].close
                    self._price_ts[pair] = time.time()
        except Exception as e:
            log.error(f"Refresh failed {pair} {tf}: {e}")

    def _refresh_tickers(self) -> None:
        """Обновить 24h тикеры для всех пар"""
        for pair in self.pairs:
            try:
                ticker = self.exchange.get_ticker_24h(pair)
                with self._lock:
                    self._tickers[pair] = ticker
            except Exception:
                pass
        self._ticker_ts = time.time()

    def get_stats(self) -> dict:
        """Статистика data manager"""
        with self._lock:
            return {
                **self._stats,
                "cached_klines": len(self._klines),
                "prices": len(self._prices),
                "trade_pairs": len(self._recent_trades),
            }
