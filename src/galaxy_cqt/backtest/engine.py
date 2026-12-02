"""条形回测。

时序（避免前视）：
1. 在本根开盘，执行上一根收盘产生的信号。
2. 若资金费时间落在本根 [open, open+timeframe)，按开盘价计提。
3. 用本根高低点检查止损、止盈和强平。同一根里先处理更不利的保护单。
4. 用收盘价做市值。
5. 用截至本根收盘的指标读信号，留到下一根开盘再成交。

指标可以在全样本上一次算完，但必须是因果的（不能用 shift(-1) 或居中窗口）。
样本结束时按最后收盘价平仓，记为 eod，这笔不代表盘中信号。
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import pandas as pd

from galaxy_cqt.core.margin import cross_liq, isolated_liq, upl
from galaxy_cqt.core.models import Candle, FundingPoint
from galaxy_cqt.exchanges.symbols import TF_MS
from galaxy_cqt.backtest.metrics import summarize
from galaxy_cqt.strategies.interface import IStrategy


@dataclass
class BacktestConfig:
    symbol: str = "BTC/USDT:USDT"
    timeframe: str = "1h"
    initial_equity: float = 10_000.0
    leverage: float = 3.0
    margin_mode: str = "isolated"
    maker_fee: float = 0.0002
    taker_fee: float = 0.0005
    slippage_bps: float = 1.0
    mmr: float = 0.004
    margin_pct: float = 0.2
    funding: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class BTTrade:
    side: str
    entry_ts: int
    exit_ts: int
    entry: float
    exit: float
    qty: float
    gross_pnl: float
    fee: float
    funding: float
    slippage_cost: float
    net_pnl: float
    reason: str
    bars: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class _Pos:
    side: str
    qty: float
    entry: float
    margin: float
    opened_i: int
    opened_ts: int
    fee: float
    funding: float
    slip_cost: float


@dataclass
class BacktestResult:
    config: dict
    trades: list[BTTrade]
    equity_curve: list[tuple[int, float]]
    metrics: dict
    warnings: list[str] = field(default_factory=list)
    strategy_name: str = ""

    def to_dict(self) -> dict:
        metrics = dict(self.metrics)
        metrics.pop("drawdown_series", None)
        return {
            "config": self.config,
            "strategy": self.strategy_name,
            "trades": [t.to_dict() for t in self.trades],
            "equity_curve": self.equity_curve,
            "drawdown": self.metrics.get("drawdown_series", []),
            "metrics": metrics,
            "warnings": self.warnings,
        }


def _flag(row, name: str) -> bool:
    if name not in row.index:
        return False
    value = row[name]
    try:
        if value is None or pd.isna(value):
            return False
    except (TypeError, ValueError):
        return False
    return bool(value)


def _attach_funding(df: pd.DataFrame, events: list[FundingPoint], tf_ms: int) -> list[list[float]]:
    df["funding_rate"] = 0.0
    if not events:
        return [[] for _ in range(len(df))]
    ordered = sorted(events, key=lambda e: e.ts)
    frame = pd.DataFrame({"ts": [e.ts for e in ordered], "rate": [e.rate for e in ordered]})
    bars = df[["ts"]].copy()
    merged = pd.merge_asof(bars, frame, on="ts", direction="backward")
    df["funding_rate"] = merged["rate"].fillna(0.0).to_numpy()
    mapped: list[list[float]] = [[] for _ in range(len(df))]
    stamps = df["ts"].to_numpy()
    j = 0
    for i, ts in enumerate(stamps):
        end = int(ts) + tf_ms
        while j < len(ordered) and ordered[j].ts < int(ts):
            j += 1
        k = j
        while k < len(ordered) and ordered[k].ts < end:
            mapped[i].append(ordered[k].rate)
            k += 1
        j = k
    return mapped


def _size(wallet: float, price: float, cfg: BacktestConfig) -> tuple[float, float, float]:
    """返回 qty, fee, margin。保证金加开仓手续费不超过 wallet * margin_pct。"""
    if price <= 0 or wallet <= 0 or cfg.leverage <= 0:
        return 0.0, 0.0, 0.0
    denom = 1.0 + cfg.leverage * cfg.taker_fee
    margin = wallet * cfg.margin_pct / denom
    if margin <= 0:
        return 0.0, 0.0, 0.0
    notional = margin * cfg.leverage
    qty = notional / price
    fee = notional * cfg.taker_fee
    if qty <= 0 or notional < 10:
        return 0.0, 0.0, 0.0
    return qty, fee, margin


class _Book:
    def __init__(self, cfg: BacktestConfig, strategy: IStrategy):
        self.cfg = cfg
        self.strategy = strategy
        self.wallet = cfg.initial_equity
        self.pos: _Pos | None = None
        self.trades: list[BTTrade] = []

    def _slip(self, raw: float, side: str, opening: bool) -> tuple[float, float]:
        slip = self.cfg.slippage_bps / 10_000.0
        # 开多/平空是买入，价格变差向上；开空/平多是卖出，价格变差向下。
        buy = (opening and side == "long") or ((not opening) and side == "short")
        fill = raw * (1 + slip) if buy else raw * (1 - slip)
        return fill, abs(fill - raw)

    def open(self, side: str, raw: float, ts: int, i: int) -> None:
        if not self.strategy.can_short and side == "short":
            return
        fill, slip_px = self._slip(raw, side, opening=True)
        qty, fee, margin = _size(self.wallet, fill, self.cfg)
        if qty <= 0 or margin + fee > self.wallet + 1e-8:
            return
        self.wallet -= fee
        self.pos = _Pos(
            side=side,
            qty=qty,
            entry=fill,
            margin=margin,
            opened_i=i,
            opened_ts=ts,
            fee=fee,
            funding=0.0,
            slip_cost=slip_px * qty,
        )

    def close(self, raw: float, ts: int, i: int, reason: str, apply_slip: bool = True) -> None:
        pos = self.pos
        if pos is None:
            return
        if apply_slip:
            fill, slip_px = self._slip(raw, pos.side, opening=False)
        else:
            fill, slip_px = raw, 0.0
        if pos.side == "long":
            gross = (fill - pos.entry) * pos.qty
        else:
            gross = (pos.entry - fill) * pos.qty
        fee = abs(fill * pos.qty) * self.cfg.taker_fee
        self.wallet += gross - fee
        self.trades.append(
            BTTrade(
                side=pos.side,
                entry_ts=pos.opened_ts,
                exit_ts=ts,
                entry=pos.entry,
                exit=fill,
                qty=pos.qty,
                gross_pnl=gross,
                fee=pos.fee + fee,
                funding=pos.funding,
                slippage_cost=pos.slip_cost + slip_px * pos.qty,
                net_pnl=gross - (pos.fee + fee) - pos.funding,
                reason=reason,
                bars=max(0, i - pos.opened_i),
            )
        )
        self.pos = None

    def liq_price(self) -> float:
        pos = self.pos
        if pos is None:
            return 0.0
        if self.cfg.margin_mode == "cross":
            return cross_liq(pos.side, pos.entry, pos.qty, self.cfg.mmr, self.wallet)
        return isolated_liq(pos.side, pos.entry, pos.qty, pos.margin, self.cfg.mmr)


def _protect(book: _Book, row, bar_open: float, high: float, low: float, ts: int, i: int) -> None:
    pos = book.pos
    if pos is None:
        return
    liq = book.liq_price()
    stop = book.strategy.stop_price(pos.side, pos.entry, row)
    take = book.strategy.take_profit(pos.side, pos.entry, row)
    if pos.side == "long":
        stop_hit = stop is not None and low <= stop
        liq_hit = low <= liq
        if stop_hit and (stop or 0) > liq and bar_open > (stop or 0):
            book.close(float(stop), ts, i, "stop")
        elif liq_hit:
            raw = liq if bar_open > liq else bar_open
            book.close(raw, ts, i, "liquidation", apply_slip=False)
        elif stop_hit:
            raw = float(stop) if bar_open > float(stop) else bar_open
            book.close(raw, ts, i, "stop", apply_slip=bar_open > float(stop))
        if book.pos is not None and take is not None and high >= take:
            raw = float(take) if bar_open < float(take) else bar_open
            book.close(raw, ts, i, "take_profit", apply_slip=bar_open < float(take))
        return
    stop_hit = stop is not None and high >= stop
    liq_hit = liq > 0 and high >= liq
    if stop_hit and (stop or 0) < liq and bar_open < (stop or 0):
        book.close(float(stop), ts, i, "stop")
    elif liq_hit:
        raw = liq if bar_open < liq else bar_open
        book.close(raw, ts, i, "liquidation", apply_slip=False)
    elif stop_hit:
        raw = float(stop) if bar_open < float(stop) else bar_open
        book.close(raw, ts, i, "stop", apply_slip=bar_open < float(stop))
    if book.pos is not None and take is not None and low <= take:
        raw = float(take) if bar_open > float(take) else bar_open
        book.close(raw, ts, i, "take_profit", apply_slip=bar_open > float(take))


def _signal(strategy: IStrategy, row, pos: _Pos | None):
    enter_long = _flag(row, "enter_long")
    enter_short = _flag(row, "enter_short") and strategy.can_short
    exit_long = _flag(row, "exit_long")
    exit_short = _flag(row, "exit_short")
    if pos is None:
        if enter_long and not enter_short:
            return ("open", "long")
        if enter_short and not enter_long:
            return ("open", "short")
        return None
    if pos.side == "long":
        if enter_short:
            return ("flip", "short")
        if exit_long:
            return ("flat", None)
    else:
        if enter_long:
            return ("flip", "long")
        if exit_short:
            return ("flat", None)
    return None


def run_backtest(
    candles: list[Candle],
    funding: list[FundingPoint],
    strategy: IStrategy,
    cfg: BacktestConfig,
) -> BacktestResult:
    warnings: list[str] = []
    if cfg.timeframe not in TF_MS:
        raise ValueError(f"不支持的周期 {cfg.timeframe}")
    if len(candles) < strategy.startup_candle_count + 2:
        raise ValueError("K 线数量不够策略预热")
    frame = pd.DataFrame(
        {
            "ts": [c.ts for c in candles],
            "open": [c.open for c in candles],
            "high": [c.high for c in candles],
            "low": [c.low for c in candles],
            "close": [c.close for c in candles],
            "volume": [c.volume for c in candles],
        }
    )
    tf_ms = TF_MS[cfg.timeframe]
    events = _attach_funding(frame, funding if cfg.funding else [], tf_ms)
    meta = {"symbol": cfg.symbol, "timeframe": cfg.timeframe}
    frame = strategy.populate_indicators(frame, meta)
    frame = strategy.populate_entry_trend(frame, meta)
    frame = strategy.populate_exit_trend(frame, meta)
    book = _Book(cfg, strategy)
    pending = None
    curve: list[tuple[int, float]] = []
    startup = max(1, int(strategy.startup_candle_count))
    n = len(frame)
    for i in range(n):
        row = frame.iloc[i]
        ts = int(row["ts"])
        bar_open = float(row["open"])
        high = float(row["high"])
        low = float(row["low"])
        close = float(row["close"])
        if pending and i > 0:
            kind, side = pending
            if kind == "open" and book.pos is None and side:
                book.open(side, bar_open, ts, i)
            elif kind == "flat" and book.pos is not None:
                book.close(bar_open, ts, i, "signal")
            elif kind == "flip" and side:
                if book.pos is not None:
                    book.close(bar_open, ts, i, "signal")
                book.open(side, bar_open, ts, i)
            pending = None
        if book.pos is not None and events[i]:
            for rate in events[i]:
                pay = book.pos.qty * bar_open * rate
                if book.pos.side == "short":
                    pay = -pay
                book.wallet -= pay
                book.pos.funding += pay
        if book.pos is not None:
            _protect(book, row, bar_open, high, low, ts, i)
        if book.pos is not None:
            equity = book.wallet + upl(book.pos.side, book.pos.entry, book.pos.qty, close)
        else:
            equity = book.wallet
        if not math.isfinite(equity):
            equity = book.wallet
        curve.append((ts, equity))
        if i >= startup - 1 and i < n - 1:
            pending = _signal(strategy, row, book.pos)
    if book.pos is not None:
        last = frame.iloc[-1]
        book.close(float(last["close"]), int(last["ts"]), n - 1, "eod")
        if curve:
            curve[-1] = (curve[-1][0], book.wallet)
    if not book.trades:
        warnings.append("没有成交。检查周期、预热根数，或这段行情里规则是否触发。")
    metrics = summarize(curve, book.trades, cfg.timeframe, cfg.initial_equity)
    return BacktestResult(
        config=cfg.to_dict(),
        trades=book.trades,
        equity_curve=curve,
        metrics=metrics,
        warnings=warnings,
        strategy_name=getattr(strategy, "name", strategy.__class__.__name__),
    )
