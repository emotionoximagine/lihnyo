# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Abstract Exchange Interface
Единый интерфейс для всех бирж (Binance, Bybit, HTX)
"""

from abc import ABC, abstractmethod
from typing import Optional
from dataclasses import dataclass


@dataclass
class Kline:
    """Одна свеча"""
    ts: int          # timestamp ms
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class OrderResult:
    """Результат ордера"""
    order_id: str
    pair: str
    side: str        # "BUY" / "SELL"
    type: str        # "MARKET" / "LIMIT"
    qty: float
    price: float
    status: str      # "FILLED" / "NEW" / "CANCELED"
    raw: dict = None # оригинальный ответ биржи


@dataclass
class Position:
    """Позиция на бирже"""
    pair: str
    side: str        # "long" / "short"
    qty: float
    entry_price: float
    leverage: int
    unrealized_pnl: float
    margin: float


@dataclass
class Balance:
    """Баланс аккаунта"""
    total: float
    available: float
    unrealized_pnl: float


class Exchange(ABC):
    """Абстрактный класс биржи — все биржи реализуют этот интерфейс"""

    def __init__(self, api_key: str, api_secret: str, testnet: bool = False):
        self.api_key = api_key
        self.api_secret = api_secret
        self.testnet = testnet
        self.name = "base"

    # ── Market Data ──────────────────────────────────────────

    @abstractmethod
    def get_klines(self, pair: str, timeframe: str, limit: int = 100) -> list[Kline]:
        """Получить свечи"""
        ...

    @abstractmethod
    def get_price(self, pair: str) -> float:
        """Текущая цена"""
        ...

    @abstractmethod
    def get_orderbook(self, pair: str, depth: int = 20) -> dict:
        """Стакан: {"bids": [[price, qty], ...], "asks": [[price, qty], ...]}"""
        ...

    @abstractmethod
    def get_trades(self, pair: str, limit: int = 100) -> list[dict]:
        """Последние сделки"""
        ...

    # ── Derivatives Data ─────────────────────────────────────

    @abstractmethod
    def get_funding_rate(self, pair: str) -> dict:
        """Funding rate: {"rate": float, "next_time": int}"""
        ...

    @abstractmethod
    def get_open_interest(self, pair: str) -> float:
        """Open Interest в USDT"""
        ...

    @abstractmethod
    def get_liquidations(self, pair: str, limit: int = 50) -> list[dict]:
        """Недавние ликвидации: [{"side": str, "qty": float, "price": float, "ts": int}]"""
        ...

    # ── Trading ──────────────────────────────────────────────

    @abstractmethod
    def place_order(self, pair: str, side: str, order_type: str,
                    qty: float, price: Optional[float] = None,
                    reduce_only: bool = False) -> OrderResult:
        """Разместить ордер"""
        ...

    @abstractmethod
    def cancel_order(self, pair: str, order_id: str) -> bool:
        """Отменить ордер"""
        ...

    @abstractmethod
    def cancel_all_orders(self, pair: str) -> int:
        """Отменить все ордера по паре, вернуть количество отменённых"""
        ...

    @abstractmethod
    def get_open_orders(self, pair: str) -> list[dict]:
        """Открытые ордера"""
        ...

    # ── Account ──────────────────────────────────────────────

    @abstractmethod
    def get_positions(self) -> list[Position]:
        """Все открытые позиции"""
        ...

    @abstractmethod
    def get_balance(self) -> Balance:
        """Баланс аккаунта"""
        ...

    @abstractmethod
    def set_leverage(self, pair: str, leverage: int) -> bool:
        """Установить плечо"""
        ...

    # ── Symbol Info ──────────────────────────────────────────

    @abstractmethod
    def get_symbol_info(self, pair: str) -> dict:
        """Информация о паре: {"qty_precision": int, "price_precision": int, "min_qty": float, "min_notional": float}"""
        ...

    @abstractmethod
    def get_all_pairs(self) -> list[str]:
        """Все торговые пары USDT-M фьючерсов"""
        ...

    # ── WebSocket ────────────────────────────────────────────

    @abstractmethod
    def start_kline_ws(self, pairs: list[str], timeframe: str, callback) -> None:
        """Запустить WebSocket для свечей. callback(pair, kline: Kline)"""
        ...

    @abstractmethod
    def start_mark_price_ws(self, pairs: list[str], callback) -> None:
        """WebSocket mark price. callback(pair, price: float)"""
        ...

    @abstractmethod
    def stop_ws(self) -> None:
        """Остановить все WebSocket соединения"""
        ...
