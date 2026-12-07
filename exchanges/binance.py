"""
VORTEX — Binance Futures Exchange (Full Implementation)
USDT-M фьючерсы через REST + WebSocket

Features:
- Automatic retries with exponential backoff
- Rate limit handling (429 / 418)
- Adaptive timeout (2-8s)
- Request weight tracking
- Symbol info caching
- WebSocket auto-reconnect with heartbeat
- Comprehensive error handling
"""

import time
import hmac
import hashlib
import json
import threading
import logging
from typing import Optional
from urllib.parse import urlencode
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError
from http.client import RemoteDisconnected

from exchanges.base import Exchange, Kline, OrderResult, Position, Balance

log = logging.getLogger("vortex.binance")

BASE_URL = "https://fapi.binance.com"
BASE_URL_TESTNET = "https://testnet.binancefuture.com"
WS_URL = "wss://fstream.binance.com"
WS_URL_TESTNET = "wss://stream.binancefuture.com"

# Fallback endpoints
FALLBACK_URLS = [
    "https://fapi1.binance.com",
    "https://fapi2.binance.com",
    "https://fapi3.binance.com",
    "https://fapi4.binance.com",
]


class BinanceExchange(Exchange):
    """
    Полная реализация Binance USDT-M Futures API.

    - REST API с ретраями и fallback на альтернативные хосты
    - WebSocket для klines и mark price с авто-реконнектом
    - Кэширование exchangeInfo (symbol precision, min qty, etc.)
    - Rate limit tracking
    """

    def __init__(self, api_key: str = "", api_secret: str = "", testnet: bool = False):
        super().__init__(api_key, api_secret, testnet)
        self.name = "binance"
        self.base_url = BASE_URL_TESTNET if testnet else BASE_URL
        self.ws_url = WS_URL_TESTNET if testnet else WS_URL
        self._ws_threads: list[threading.Thread] = []
        self._ws_stop = threading.Event()
        self._ws_connections: list = []

        # Symbol cache
        self._symbol_cache: dict[str, dict] = {}
        self._symbol_cache_ts: float = 0
        self._symbol_cache_ttl: float = 3600  # 1 hour

        # Rate limiting
        self._request_weights: list[tuple[float, int]] = []  # (timestamp, weight)
        self._weight_limit = 2400  # per minute
        self._weight_lock = threading.Lock()

        # Adaptive timeout
        self._timeout_base = 3.0
        self._timeout_max = 10.0
        self._timeout = self._timeout_base
        self._consecutive_timeouts = 0

        # Request stats
        self._stats = {
            "total_requests": 0,
            "errors": 0,
            "retries": 0,
            "rate_limits": 0,
        }

        # Time sync for recvWindow errors
        self._time_offset = 0
        try:
            self._sync_time()
        except Exception as e:
            log.warning(f"Could not sync time with Binance on init: {e}")

    def _sync_time(self) -> None:
        """Синхронизация локального времени с сервером Binance"""
        try:
            local_time = int(time.time() * 1000)
            server_time = self.get_server_time()
            self._time_offset = server_time - local_time
            log.info(f"Binance time synchronized. Offset: {self._time_offset}ms")
        except Exception as e:
            log.error(f"Time sync failed: {e}")

    # ── Internal HTTP with retries ───────────────────────────

    def _request(self, method: str, path: str, params: dict = None,
                 signed: bool = False, retries: int = 3,
                 weight: int = 1) -> dict:
        """
        HTTP request with:
        - Automatic retries with exponential backoff
        - Rate limit respect (429/418)
        - Fallback to alternative hosts
        - Adaptive timeout
        """
        params = params or {}

        # Check rate limit budget
        self._check_rate_limit(weight)

        urls_to_try = [self.base_url]
        if not self.testnet:
            urls_to_try.extend(FALLBACK_URLS)

        last_error = None

        for attempt in range(retries + 1):
            base = urls_to_try[attempt % len(urls_to_try)]

            try:
                result = self._do_request(method, base, path, params, signed)
                self._stats["total_requests"] += 1

                # Success — reset timeout
                if self._consecutive_timeouts > 0:
                    self._consecutive_timeouts = 0
                    self._timeout = self._timeout_base

                # Track weight
                self._add_weight(weight)

                return result

            except HTTPError as e:
                last_error = e
                code = e.code

                if code == 429 or code == 418:
                    # Rate limited
                    self._stats["rate_limits"] += 1
                    retry_after = int(e.headers.get("Retry-After", 30))
                    log.warning(f"Rate limited ({code}), waiting {retry_after}s")
                    time.sleep(retry_after)
                    continue

                elif code == 400:
                    # Bad request — don't retry (wrong params)
                    self._stats["errors"] += 1
                    try:
                        body = json.loads(e.read())
                        log.error(f"Binance 400: {path} — {body.get('msg', str(body))}")
                    except Exception:
                        log.error(f"Binance 400: {path}")
                    raise

                elif code == 401:
                    # Unauthorized — don't retry
                    self._stats["errors"] += 1
                    raise

                elif code >= 500:
                    # Server error — retry with backoff
                    self._stats["retries"] += 1
                    wait = min(2 ** attempt, 10)
                    log.warning(f"Binance {code}: {path} — retry in {wait}s (attempt {attempt+1})")
                    time.sleep(wait)
                    continue

                else:
                    self._stats["errors"] += 1
                    raise

            except (URLError, RemoteDisconnected, ConnectionError, TimeoutError) as e:
                last_error = e
                self._stats["retries"] += 1
                self._consecutive_timeouts += 1

                # Adaptive timeout
                if self._consecutive_timeouts >= 3:
                    self._timeout = min(self._timeout * 1.5, self._timeout_max)

                wait = min(2 ** attempt, 10)
                log.warning(f"Network error: {path} — {type(e).__name__} — retry in {wait}s")
                time.sleep(wait)
                continue

            except Exception as e:
                last_error = e
                self._stats["errors"] += 1
                if attempt < retries:
                    time.sleep(1)
                    continue
                raise

        # All retries exhausted
        if last_error:
            raise last_error
        raise RuntimeError(f"Request failed after {retries+1} attempts: {path}")

    def _do_request(self, method: str, base_url: str, path: str,
                    params: dict, signed: bool) -> dict:
        """Execute single HTTP request"""
        if signed:
            if not self.api_key or not self.api_secret:
                raise ValueError("API key/secret required for signed requests")
            params = dict(params)
            params["timestamp"] = int(time.time() * 1000) + getattr(self, "_time_offset", 0)
            params["recvWindow"] = 10000  # 10s window to be safe
            query = urlencode(params)
            sig = hmac.new(self.api_secret.encode(), query.encode(),
                           hashlib.sha256).hexdigest()
            query += f"&signature={sig}"
        else:
            query = urlencode(params) if params else ""

        url = f"{base_url}{path}"
        if query:
            url += f"?{query}"

        headers = {}
        if self.api_key:
            headers["X-MBX-APIKEY"] = self.api_key
        headers["User-Agent"] = "VORTEX/1.0"

        req = Request(url, method=method, headers=headers)
        if method in ("POST", "PUT", "DELETE") and not query:
            req.data = b""

        with urlopen(req, timeout=self._timeout) as resp:
            # Track rate limit headers
            used = resp.headers.get("X-MBX-USED-WEIGHT-1M")
            if used:
                try:
                    self._weight_limit = max(self._weight_limit,
                                             int(resp.headers.get("X-MBX-ORDER-COUNT-1M", 2400)))
                except (ValueError, TypeError):
                    pass
            return json.loads(resp.read())

    def _check_rate_limit(self, weight: int) -> None:
        """Check if we have rate limit budget, wait if needed"""
        with self._weight_lock:
            now = time.time()
            # Remove entries older than 1 minute
            self._request_weights = [(t, w) for t, w in self._request_weights
                                     if now - t < 60]
            current = sum(w for _, w in self._request_weights)

            if current + weight > self._weight_limit * 0.9:  # 90% threshold
                oldest = self._request_weights[0][0] if self._request_weights else now
                wait = 60 - (now - oldest) + 1
                if wait > 0:
                    log.warning(f"Rate limit approaching ({current}/{self._weight_limit}), waiting {wait:.1f}s")
                    time.sleep(wait)

    def _add_weight(self, weight: int) -> None:
        """Track request weight"""
        with self._weight_lock:
            self._request_weights.append((time.time(), weight))

    # ── Market Data ──────────────────────────────────────────

    def get_klines(self, pair: str, timeframe: str, limit: int = 100,
                   start_time: int = None, end_time: int = None) -> list[Kline]:
        """Получить свечи. Weight: 1-5 depending on limit"""
        w = 1 if limit <= 100 else (2 if limit <= 500 else 5)
        params = {"symbol": pair, "interval": timeframe, "limit": limit}
        if start_time is not None:
            params["startTime"] = start_time
        if end_time is not None:
            params["endTime"] = end_time
        data = self._request("GET", "/fapi/v1/klines", params, weight=w)
        return [Kline(
            ts=int(k[0]), open=float(k[1]), high=float(k[2]),
            low=float(k[3]), close=float(k[4]), volume=float(k[5])
        ) for k in data]

    def get_price(self, pair: str) -> float:
        """Текущая цена. Weight: 1"""
        data = self._request("GET", "/fapi/v2/ticker/price", {"symbol": pair})
        return float(data["price"])

    def get_all_prices(self) -> dict[str, float]:
        """Все цены одним запросом. Weight: 2"""
        data = self._request("GET", "/fapi/v2/ticker/price", weight=2)
        return {d["symbol"]: float(d["price"]) for d in data}

    def get_orderbook(self, pair: str, depth: int = 20) -> dict:
        """
        Стакан ордеров. Weight: 2-20 depending on depth.
        Returns: {"bids": [[price, qty], ...], "asks": [[price, qty], ...], "ts": int}
        """
        # Binance допускает только определённые значения limit
        valid_limits = [5, 10, 20, 50, 100, 500, 1000]
        limit = min(d for d in valid_limits if d >= depth)
        w = 2 if limit <= 50 else (5 if limit <= 100 else 10)

        try:
            data = self._request("GET", "/fapi/v1/depth", {
                "symbol": pair, "limit": limit
            }, weight=w)
        except Exception as e:
            log.debug(f"Orderbook unavailable for {pair}: {e}")
            return {"bids": [], "asks": [], "ts": int(time.time() * 1000)}

        bids = data.get("bids", [])
        asks = data.get("asks", [])

        return {
            "bids": [[float(p), float(q)] for p, q in bids],
            "asks": [[float(p), float(q)] for p, q in asks],
            "ts": data.get("T", int(time.time() * 1000))
        }

    def get_trades(self, pair: str, limit: int = 100) -> list[dict]:
        """Последние сделки. Weight: 1"""
        data = self._request("GET", "/fapi/v1/trades", {
            "symbol": pair, "limit": limit
        })
        return [{
            "id": t["id"],
            "price": float(t["price"]),
            "qty": float(t["qty"]),
            "quoteQty": float(t["quoteQty"]),
            "side": "sell" if t["isBuyerMaker"] else "buy",
            "ts": t["time"]
        } for t in data]

    def get_agg_trades(self, pair: str, limit: int = 100) -> list[dict]:
        """Агрегированные сделки (более эффективно). Weight: 20"""
        data = self._request("GET", "/fapi/v1/aggTrades", {
            "symbol": pair, "limit": limit
        }, weight=20)
        return [{
            "price": float(t["p"]),
            "qty": float(t["q"]),
            "side": "sell" if t["m"] else "buy",
            "ts": t["T"],
            "first_id": t["f"],
            "last_id": t["l"],
        } for t in data]

    def get_ticker_24h(self, pair: str) -> dict:
        """24h тикер — объём, изменение цены и т.д. Weight: 1"""
        data = self._request("GET", "/fapi/v1/ticker/24hr", {"symbol": pair})
        return {
            "price_change_pct": float(data["priceChangePercent"]),
            "weighted_avg_price": float(data["weightedAvgPrice"]),
            "last_price": float(data["lastPrice"]),
            "volume": float(data["volume"]),
            "quote_volume": float(data["quoteVolume"]),
            "high": float(data["highPrice"]),
            "low": float(data["lowPrice"]),
            "count": int(data["count"]),  # number of trades
        }

    # ── Derivatives Data ─────────────────────────────────────

    def get_funding_rate(self, pair: str) -> dict:
        """
        Текущий funding rate и mark price. Weight: 1
        """
        data = self._request("GET", "/fapi/v1/premiumIndex", {"symbol": pair})
        return {
            "rate": float(data["lastFundingRate"]),
            "mark_price": float(data["markPrice"]),
            "index_price": float(data["indexPrice"]),
            "next_time": int(data["nextFundingTime"]),
            "interest_rate": float(data.get("interestRate", 0)),
        }

    def get_funding_rate_history(self, pair: str, limit: int = 30) -> list[dict]:
        """
        История funding rate. Weight: 1
        """
        data = self._request("GET", "/fapi/v1/fundingRate", {
            "symbol": pair, "limit": limit
        })
        return [{
            "rate": float(d["fundingRate"]),
            "time": int(d["fundingTime"]),
        } for d in data]

    def get_open_interest(self, pair: str) -> float:
        """Open Interest в USDT. Weight: 1"""
        data = self._request("GET", "/fapi/v1/openInterest", {"symbol": pair})
        oi_qty = float(data["openInterest"])
        # Получаем цену из кэша или запрашиваем
        try:
            price = self.get_price(pair)
        except Exception:
            price = 0
        return oi_qty * price if price > 0 else oi_qty

    def get_open_interest_history(self, pair: str, period: str = "5m",
                                  limit: int = 30) -> list[dict]:
        """
        История OI. Period: 5m, 15m, 30m, 1h, 2h, 4h, 6h, 12h, 1d. Weight: 1
        """
        try:
            data = self._request("GET", "/futures/data/openInterestHist", {
                "symbol": pair, "period": period, "limit": limit
            })
            return [{
                "oi": float(d["sumOpenInterest"]),
                "oi_value": float(d["sumOpenInterestValue"]),
                "ts": int(d["timestamp"]),
            } for d in data]
        except Exception:
            return []

    def get_long_short_ratio(self, pair: str, period: str = "5m",
                             limit: int = 30) -> list[dict]:
        """
        Long/Short Account Ratio (top traders). Weight: 1
        """
        try:
            data = self._request("GET", "/futures/data/topLongShortAccountRatio", {
                "symbol": pair, "period": period, "limit": limit
            })
            return [{
                "long_pct": float(d["longAccount"]),
                "short_pct": float(d["shortAccount"]),
                "ratio": float(d["longShortRatio"]),
                "ts": int(d["timestamp"]),
            } for d in data]
        except Exception:
            return []

    def get_taker_buy_sell_volume(self, pair: str, period: str = "5m",
                                  limit: int = 30) -> list[dict]:
        """
        Taker Buy/Sell Volume (реальная дельта рынка). Weight: 1
        """
        try:
            data = self._request("GET", "/futures/data/takerlongshortRatio", {
                "symbol": pair, "period": period, "limit": limit
            })
            return [{
                "buy_vol": float(d["buyVol"]),
                "sell_vol": float(d["sellVol"]),
                "ratio": float(d["buySellRatio"]),
                "ts": int(d["timestamp"]),
            } for d in data]
        except Exception:
            return []

    def get_liquidations(self, pair: str, limit: int = 50) -> list[dict]:
        """
        Недавние принудительные ликвидации.
        Binance deprecated /fapi/v1/allForceOrders.
        We return empty to avoid 400 errors.
        """
        return []

    # ── Trading ──────────────────────────────────────────────

    def place_order(self, pair: str, side: str, order_type: str,
                    qty: float, price: Optional[float] = None,
                    reduce_only: bool = False,
                    stop_price: Optional[float] = None,
                    time_in_force: str = "GTC") -> OrderResult:
        """
        Разместить ордер. Weight: 1

        Поддерживаемые типы:
        - MARKET: рыночный
        - LIMIT: лимитный
        - STOP_MARKET: стоп-маркет
        - TAKE_PROFIT_MARKET: тейк-профит маркет
        - STOP: стоп-лимит
        - TAKE_PROFIT: тейк-профит лимит
        """
        # Округляем qty по правилам биржи
        info = self.get_symbol_info(pair)
        qty_prec = info.get("qty_precision", 3)
        qty = round(qty, qty_prec)

        if qty <= 0:
            raise ValueError(f"Invalid qty: {qty}")

        params = {
            "symbol": pair,
            "side": side.upper(),
            "type": order_type.upper(),
            "quantity": qty,
        }

        if order_type.upper() in ("LIMIT", "STOP", "TAKE_PROFIT"):
            if price is not None:
                price_prec = info.get("price_precision", 4)
                params["price"] = round(price, price_prec)
            params["timeInForce"] = time_in_force

        if order_type.upper() in ("STOP_MARKET", "TAKE_PROFIT_MARKET", "STOP", "TAKE_PROFIT"):
            if stop_price is not None:
                price_prec = info.get("price_precision", 4)
                params["stopPrice"] = round(stop_price, price_prec)

        if reduce_only:
            params["reduceOnly"] = "true"

        data = self._request("POST", "/fapi/v1/order", params, signed=True)

        return OrderResult(
            order_id=str(data.get("orderId", "")),
            pair=pair,
            side=side.upper(),
            type=order_type.upper(),
            qty=float(data.get("origQty", qty)),
            price=float(data.get("avgPrice", 0) or data.get("price", 0)),
            status=data.get("status", "UNKNOWN"),
            raw=data
        )

    def place_batch_orders(self, orders: list[dict]) -> list[OrderResult]:
        """
        Разместить пакет ордеров (до 5 за запрос). Weight: 5
        orders: [{"symbol", "side", "type", "quantity", ...}, ...]
        """
        if len(orders) > 5:
            raise ValueError("Max 5 orders per batch")

        data = self._request("POST", "/fapi/v1/batchOrders", {
            "batchOrders": json.dumps(orders)
        }, signed=True, weight=5)

        results = []
        for d in data:
            if "orderId" in d:
                results.append(OrderResult(
                    order_id=str(d["orderId"]),
                    pair=d["symbol"],
                    side=d["side"],
                    type=d["type"],
                    qty=float(d.get("origQty", 0)),
                    price=float(d.get("avgPrice", 0) or d.get("price", 0)),
                    status=d.get("status", "UNKNOWN"),
                    raw=d
                ))
            else:
                log.error(f"Batch order failed: {d}")
        return results

    def cancel_order(self, pair: str, order_id: str) -> bool:
        """Отменить ордер. Weight: 1"""
        try:
            self._request("DELETE", "/fapi/v1/order", {
                "symbol": pair, "orderId": order_id
            }, signed=True)
            return True
        except Exception as e:
            log.error(f"Cancel order failed {pair} #{order_id}: {e}")
            return False

    def cancel_all_orders(self, pair: str) -> int:
        """Отменить все ордера по паре. Weight: 1"""
        try:
            self._request("DELETE", "/fapi/v1/allOpenOrders", {
                "symbol": pair
            }, signed=True)
            return True
        except Exception as e:
            log.error(f"Cancel all orders failed {pair}: {e}")
            return False

    def get_open_orders(self, pair: str = None) -> list[dict]:
        """Открытые ордера. Weight: 1 (per symbol) or 40 (all)"""
        params = {}
        w = 40
        if pair:
            params["symbol"] = pair
            w = 1
        return self._request("GET", "/fapi/v1/openOrders", params, signed=True, weight=w)

    def get_order(self, pair: str, order_id: str) -> dict:
        """Информация об ордере. Weight: 1"""
        return self._request("GET", "/fapi/v1/order", {
            "symbol": pair, "orderId": order_id
        }, signed=True)

    # ── Account ──────────────────────────────────────────────

    def get_positions(self) -> list[Position]:
        """Все открытые позиции. Weight: 5"""
        data = self._request("GET", "/fapi/v2/positionRisk", signed=True, weight=5)
        positions = []
        for p in data:
            qty = abs(float(p["positionAmt"]))
            if qty == 0:
                continue
            positions.append(Position(
                pair=p["symbol"],
                side="long" if float(p["positionAmt"]) > 0 else "short",
                qty=qty,
                entry_price=float(p["entryPrice"]),
                leverage=int(p["leverage"]),
                unrealized_pnl=float(p["unRealizedProfit"]),
                margin=float(p.get("isolatedMargin", 0) or p.get("initialMargin", 0))
            ))
        return positions

    def get_balance(self) -> Balance:
        """Баланс аккаунта. Weight: 5"""
        data = self._request("GET", "/fapi/v2/balance", signed=True, weight=5)
        for asset in data:
            if asset["asset"] == "USDT":
                return Balance(
                    total=float(asset["balance"]),
                    available=float(asset["availableBalance"]),
                    unrealized_pnl=float(asset["crossUnPnl"])
                )
        return Balance(total=0, available=0, unrealized_pnl=0)

    def get_account_info(self) -> dict:
        """Полная информация об аккаунте. Weight: 5"""
        data = self._request("GET", "/fapi/v2/account", signed=True, weight=5)
        return {
            "total_balance": float(data.get("totalWalletBalance", 0)),
            "available_balance": float(data.get("availableBalance", 0)),
            "total_unrealized_pnl": float(data.get("totalUnrealizedProfit", 0)),
            "total_margin": float(data.get("totalMarginBalance", 0)),
            "total_position_initial_margin": float(data.get("totalPositionInitialMargin", 0)),
            "fee_tier": int(data.get("feeTier", 0)),
            "can_trade": data.get("canTrade", False),
        }

    def set_leverage(self, pair: str, leverage: int) -> bool:
        """Установить плечо. Weight: 1"""
        try:
            self._request("POST", "/fapi/v1/leverage", {
                "symbol": pair, "leverage": leverage
            }, signed=True)
            return True
        except Exception as e:
            log.warning(f"Set leverage failed {pair}: {e}")
            return False

    def set_margin_type(self, pair: str, margin_type: str = "ISOLATED") -> bool:
        """Установить тип маржи (ISOLATED / CROSSED). Weight: 1"""
        try:
            self._request("POST", "/fapi/v1/marginType", {
                "symbol": pair, "marginType": margin_type
            }, signed=True)
            return True
        except Exception:
            return False  # Already set — not an error

    def get_income_history(self, income_type: str = None,
                           limit: int = 100) -> list[dict]:
        """
        История начислений (funding payments, commission, etc). Weight: 30
        income_type: TRANSFER, WELCOME_BONUS, REALIZED_PNL, FUNDING_FEE,
                     COMMISSION, INSURANCE_CLEAR, etc.
        """
        params = {"limit": limit}
        if income_type:
            params["incomeType"] = income_type
        return self._request("GET", "/fapi/v1/income", params, signed=True, weight=30)

    def get_trade_history(self, pair: str, limit: int = 100) -> list[dict]:
        """История своих сделок. Weight: 5"""
        data = self._request("GET", "/fapi/v1/userTrades", {
            "symbol": pair, "limit": limit
        }, signed=True, weight=5)
        return [{
            "id": t["id"],
            "order_id": t["orderId"],
            "pair": t["symbol"],
            "side": t["side"],
            "price": float(t["price"]),
            "qty": float(t["qty"]),
            "commission": float(t["commission"]),
            "realized_pnl": float(t["realizedPnl"]),
            "is_maker": t["maker"],
            "ts": t["time"],
        } for t in data]

    # ── Symbol Info ──────────────────────────────────────────

    def get_symbol_info(self, pair: str) -> dict:
        """
        Информация о паре с кэшированием. Weight: 1 (при промахе кэша)
        Returns: {qty_precision, price_precision, min_qty, min_notional, tick_size, step_size}
        """
        if pair in self._symbol_cache and time.time() - self._symbol_cache_ts < self._symbol_cache_ttl:
            return self._symbol_cache[pair]

        self._load_exchange_info()
        return self._symbol_cache.get(pair, {
            "qty_precision": 3, "price_precision": 4,
            "min_qty": 0.001, "min_notional": 5.0,
            "tick_size": 0.0001, "step_size": 0.001,
        })

    def _load_exchange_info(self) -> None:
        """Загрузить и закэшировать exchangeInfo. Weight: 1"""
        data = self._request("GET", "/fapi/v1/exchangeInfo")
        for s in data.get("symbols", []):
            info = self._parse_symbol_info(s)
            info["status"] = s.get("status", "UNKNOWN")
            info["contract_type"] = s.get("contractType", "")
            self._symbol_cache[s["symbol"]] = info
        self._symbol_cache_ts = time.time()
        log.info(f"Exchange info cached: {len(self._symbol_cache)} symbols")

    def _parse_symbol_info(self, s: dict) -> dict:
        """Parse symbol filters into usable format"""
        info = {
            "qty_precision": int(s.get("quantityPrecision", 3)),
            "price_precision": int(s.get("pricePrecision", 4)),
            "min_qty": 0.001,
            "min_notional": 5.0,
            "tick_size": 0.0001,
            "step_size": 0.001,
            "max_qty": 999999,
        }
        for f in s.get("filters", []):
            ft = f["filterType"]
            if ft == "LOT_SIZE":
                info["min_qty"] = float(f["minQty"])
                info["max_qty"] = float(f["maxQty"])
                info["step_size"] = float(f["stepSize"])
            elif ft == "PRICE_FILTER":
                info["tick_size"] = float(f["tickSize"])
            elif ft == "MIN_NOTIONAL":
                info["min_notional"] = float(f.get("notional", 5))
            elif ft == "MARKET_LOT_SIZE":
                info["market_min_qty"] = float(f["minQty"])
                info["market_max_qty"] = float(f["maxQty"])
        return info

    def get_all_pairs(self) -> list[str]:
        """Все торговые пары USDT-M perpetual. Weight: 1"""
        self._load_exchange_info()
        return [sym for sym, info in self._symbol_cache.items()
                if info.get("status") == "TRADING"
                and info.get("contract_type") == "PERPETUAL"]

    # ── Utility ──────────────────────────────────────────────

    def get_server_time(self) -> int:
        """Серверное время Binance. Weight: 1"""
        data = self._request("GET", "/fapi/v1/time")
        return data["serverTime"]

    def ping(self) -> bool:
        """Ping API. Weight: 1"""
        try:
            self._request("GET", "/fapi/v1/ping")
            return True
        except Exception:
            return False

    def get_request_stats(self) -> dict:
        """Статистика запросов"""
        return dict(self._stats)

    # ── WebSocket ────────────────────────────────────────────

    def start_kline_ws(self, pairs: list[str], timeframe: str, callback) -> None:
        """Запустить WebSocket для свечей. callback(pair, kline: Kline, is_closed: bool)"""
        streams = [f"{p.lower()}@kline_{timeframe}" for p in pairs]
        # Split into chunks of 200 streams (Binance limit)
        for i in range(0, len(streams), 200):
            chunk = streams[i:i+200]
            self._start_ws(chunk, lambda msg: self._handle_kline_msg(msg, callback),
                           f"kline_{timeframe}_{i}")

    def start_mark_price_ws(self, pairs: list[str], callback) -> None:
        """WebSocket mark price. callback(pair, price: float)"""
        streams = [f"{p.lower()}@markPrice@1s" for p in pairs]
        for i in range(0, len(streams), 200):
            chunk = streams[i:i+200]
            self._start_ws(chunk, lambda msg: self._handle_mark_msg(msg, callback),
                           f"mark_{i}")

    def start_depth_ws(self, pairs: list[str], callback, speed: str = "500ms") -> None:
        """
        WebSocket orderbook updates. callback(pair, bids, asks)
        speed: 100ms, 250ms, 500ms
        """
        streams = [f"{p.lower()}@depth@{speed}" for p in pairs]
        for i in range(0, len(streams), 200):
            chunk = streams[i:i+200]
            self._start_ws(chunk, lambda msg: self._handle_depth_msg(msg, callback),
                           f"depth_{i}")

    def start_agg_trade_ws(self, pairs: list[str], callback) -> None:
        """
        WebSocket aggregated trades. callback(pair, trade_dict)
        Лучше чем обычные trades — агрегированные, меньше данных
        """
        streams = [f"{p.lower()}@aggTrade" for p in pairs]
        for i in range(0, len(streams), 200):
            chunk = streams[i:i+200]
            self._start_ws(chunk, lambda msg: self._handle_agg_trade_msg(msg, callback),
                           f"agg_{i}")

    def stop_ws(self) -> None:
        """Остановить все WebSocket соединения"""
        self._ws_stop.set()
        for ws in self._ws_connections:
            try:
                ws.close()
            except Exception:
                pass
        self._ws_connections.clear()

    def _start_ws(self, streams: list[str], handler, name: str = "") -> None:
        """Internal: start a websocket connection with auto-reconnect"""
        try:
            import websocket
        except ImportError:
            log.error("websocket-client not installed: pip install websocket-client")
            return

        url = f"{self.ws_url}/stream?streams={'/'.join(streams)}"

        def _run():
            reconnect_delay = 1
            while not self._ws_stop.is_set():
                try:
                    ws = websocket.WebSocketApp(
                        url,
                        on_message=lambda ws, msg: self._safe_handler(handler, msg),
                        on_error=lambda ws, err: log.debug(f"WS {name} error: {err}"),
                        on_close=lambda ws, code, reason: log.info(
                            f"WS {name} closed: {code}"),
                        on_open=lambda ws: log.info(f"WS {name} connected ({len(streams)} streams)")
                    )
                    self._ws_connections.append(ws)
                    ws.run_forever(
                        ping_interval=20,
                        ping_timeout=10,
                        skip_utf8_validation=True
                    )
                    reconnect_delay = 1  # reset on clean close
                except Exception as e:
                    log.warning(f"WS {name} exception: {e}")

                if not self._ws_stop.is_set():
                    log.info(f"WS {name} reconnecting in {reconnect_delay}s...")
                    time.sleep(reconnect_delay)
                    reconnect_delay = min(reconnect_delay * 2, 30)  # exp backoff max 30s

        t = threading.Thread(target=_run, daemon=True, name=f"ws_{name}")
        t.start()
        self._ws_threads.append(t)

    def _safe_handler(self, handler, raw_msg: str) -> None:
        """Safely parse and handle WS message"""
        try:
            msg = json.loads(raw_msg)
            handler(msg)
        except Exception as e:
            log.debug(f"WS handler error: {e}")

    def _handle_kline_msg(self, msg: dict, callback) -> None:
        data = msg.get("data", msg)
        if data.get("e") != "kline":
            return
        k = data["k"]
        kline = Kline(
            ts=int(k["t"]), open=float(k["o"]), high=float(k["h"]),
            low=float(k["l"]), close=float(k["c"]), volume=float(k["v"])
        )
        try:
            # Передаём timeframe из WS message (k["i"] = "15m", "1h" и т.д.)
            callback(data["s"], kline, k["x"], k.get("i", ""))
        except Exception as e:
            log.debug(f"Kline callback error: {e}")

    def _handle_mark_msg(self, msg: dict, callback) -> None:
        data = msg.get("data", msg)
        if data.get("e") != "markPriceUpdate":
            return
        try:
            callback(data["s"], float(data["p"]))  # pair, mark_price
        except Exception as e:
            log.debug(f"Mark price callback error: {e}")

    def _handle_depth_msg(self, msg: dict, callback) -> None:
        data = msg.get("data", msg)
        if data.get("e") != "depthUpdate":
            return
        try:
            bids = [[float(p), float(q)] for p, q in data.get("b", [])]
            asks = [[float(p), float(q)] for p, q in data.get("a", [])]
            callback(data["s"], bids, asks)
        except Exception as e:
            log.debug(f"Depth callback error: {e}")

    def _handle_agg_trade_msg(self, msg: dict, callback) -> None:
        data = msg.get("data", msg)
        if data.get("e") != "aggTrade":
            return
        try:
            callback(data["s"], {
                "price": float(data["p"]),
                "qty": float(data["q"]),
                "side": "sell" if data["m"] else "buy",
                "ts": data["T"],
            })
        except Exception as e:
            log.debug(f"AggTrade callback error: {e}")
