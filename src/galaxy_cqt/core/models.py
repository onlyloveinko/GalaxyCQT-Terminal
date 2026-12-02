from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field

_seq = itertools.count(1)


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id(prefix: str = "WY") -> str:
    return f"{prefix}{now_ms():013d}{next(_seq):04d}"


@dataclass
class Candle:
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    closed: bool = True


@dataclass
class FundingPoint:
    ts: int
    rate: float


@dataclass
class Ticker:
    symbol: str
    last: float = 0.0
    mark: float = 0.0
    index: float = 0.0
    bid: float = 0.0
    ask: float = 0.0
    funding_rate: float = 0.0
    next_funding_ts: int = 0
    change_pct: float = 0.0
    high_24h: float = 0.0
    low_24h: float = 0.0
    quote_volume: float = 0.0
    ts: int = 0
    open_24h: float = 0.0


@dataclass
class Book:
    symbol: str
    bids: list[tuple[float, float]]
    asks: list[tuple[float, float]]
    ts: int = 0


@dataclass
class TradePrint:
    symbol: str
    ts: int
    price: float
    size: float
    side: str  # taker buy / sell


@dataclass
class LiqPrint:
    """公开强平成交。side 是强平单方向：sell 为多头被平，buy 为空头被平。"""

    symbol: str
    ts: int
    price: float
    size: float
    side: str


@dataclass
class OrderRequest:
    symbol: str
    side: str  # buy / sell
    type: str  # market, limit, stop, stop_limit, take_profit
    qty: float
    price: float | None = None
    stop_price: float | None = None
    reduce_only: bool = False
    post_only: bool = False
    tp: float | None = None
    sl: float | None = None
    leverage: float = 5.0
    margin_mode: str = "cross"  # cross / isolated


@dataclass
class Order:
    id: str
    symbol: str
    side: str
    type: str
    qty: float
    price: float | None
    stop_price: float | None
    reduce_only: bool
    post_only: bool
    status: str
    filled_qty: float = 0.0
    avg_price: float = 0.0
    created_ts: int = 0
    updated_ts: int = 0
    parent_id: str | None = None
    tp: float | None = None
    sl: float | None = None
    leverage: float = 1.0
    margin_mode: str = "cross"
    reason: str = ""
    fee: float = 0.0

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, raw: dict) -> "Order":
        fields = cls.__dataclass_fields__
        return cls(**{k: raw[k] for k in fields if k in raw})


@dataclass
class Fill:
    id: str
    order_id: str
    symbol: str
    side: str
    qty: float
    price: float
    fee: float
    liquidity: str
    realized_pnl: float
    ts: int
    reduce_only: bool = False

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, raw: dict) -> "Fill":
        fields = cls.__dataclass_fields__
        return cls(**{k: raw[k] for k in fields if k in raw})


@dataclass
class Position:
    symbol: str
    side: str  # long / short
    qty: float
    entry_price: float
    leverage: float
    margin_mode: str
    margin: float
    opened_ts: int
    funding: float = 0.0
    fee: float = 0.0

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, raw: dict) -> "Position":
        fields = cls.__dataclass_fields__
        return cls(**{k: raw[k] for k in fields if k in raw})


@dataclass
class ClosedTrade:
    symbol: str
    side: str
    qty: float
    entry: float
    exit: float
    opened_ts: int
    closed_ts: int
    pnl: float
    fee: float
    funding: float
    reason: str = "trade"

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, raw: dict) -> "ClosedTrade":
        fields = cls.__dataclass_fields__
        return cls(**{k: raw[k] for k in fields if k in raw})


@dataclass
class PositionView:
    symbol: str
    side: str
    qty: float
    entry: float
    mark: float
    liq: float
    upl: float
    roe: float
    margin: float
    leverage: float
    margin_mode: str
    funding: float
    notional: float


@dataclass
class AccountSnapshot:
    wallet: float
    equity: float
    upl: float
    realized: float
    available: float
    margin_ratio: float
    maint: float
    initial_margin: float
    positions: list[PositionView] = field(default_factory=list)
    open_orders: list[Order] = field(default_factory=list)
    conditional: list[Order] = field(default_factory=list)
    fills: list[Fill] = field(default_factory=list)
    closed: list[ClosedTrade] = field(default_factory=list)
    halted: bool = False
    halt_reason: str = ""
    mode: str = "demo"


# Illegal transitions are rejected by the paper broker's transition helper.
ORDER_TRANSITIONS: dict[str, set[str]] = {
    "untriggered": {"triggered", "canceled", "rejected"},
    "triggered": {"open", "filled", "canceled", "rejected"},
    "open": {"partial", "filled", "canceled", "rejected"},
    "partial": {"partial", "filled", "canceled"},
    "filled": set(),
    "canceled": set(),
    "rejected": set(),
}
