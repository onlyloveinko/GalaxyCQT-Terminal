"""本地撮合。演示和模拟盘都走这里，不会向交易所发单。

单向持仓。市价立即吃单，限价挂在盘口上，止损/止盈触发后按市价成交。
资金费在交易所给出的结算时点从钱包扣除（正费率多头支付）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from wuyin_desk.core.margin import (
    cross_liq,
    initial_margin,
    isolated_liq,
    maintenance_margin,
    margin_ratio,
    mmr_for,
    upl,
)
from wuyin_desk.core.models import (
    ORDER_TRANSITIONS,
    AccountSnapshot,
    Book,
    ClosedTrade,
    Fill,
    Order,
    OrderRequest,
    Position,
    PositionView,
    Ticker,
    new_id,
    now_ms,
)
from wuyin_desk.core.risk import PositionRisk, RiskLimits, pretrade

_HK = ZoneInfo("Asia/Hong_Kong")
_EPS = 1e-10


def transition(order: Order, new_status: str) -> None:
    allowed = ORDER_TRANSITIONS.get(order.status, set())
    if new_status not in allowed:
        raise ValueError(f"委托状态不能从 {order.status} 变为 {new_status}")
    order.status = new_status


def _hk_day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=_HK).strftime("%Y-%m-%d")


@dataclass
class _FillResult:
    fill_qty: float
    open_qty: float
    gross: float
    fee: float


class PaperBroker:
    def __init__(
        self,
        wallet: float = 100_000.0,
        limits: RiskLimits | None = None,
        maker_fee: float = 0.0002,
        taker_fee: float = 0.0005,
        slippage_bps: float = 1.0,
        clock=None,
        mmr_override: float | None = None,
        mode: str = "demo",
    ):
        self.initial_wallet = float(wallet)
        self.wallet = float(wallet)
        self.limits = limits or RiskLimits()
        self.maker_fee = maker_fee
        self.taker_fee = taker_fee
        self.slippage_bps = slippage_bps
        self.clock = clock or now_ms
        self.mmr_override = mmr_override
        self.mode = mode
        self.positions: dict[str, Position] = {}
        self.orders: dict[str, Order] = {}
        self.fills: list[Fill] = []
        self.closed: list[ClosedTrade] = []
        self.archive: list[Order] = []
        self.tickers: dict[str, Ticker] = {}
        self.books: dict[str, Book] = {}
        self.logs: list[tuple[int, str, str]] = []
        self._next_funding: dict[str, int] = {}
        now = self.clock()
        self.day_key = _hk_day(now)
        self.day_start_equity = float(wallet)
        self.path: Path | None = None

    def _log(self, level: str, message: str) -> None:
        self.logs.append((self.clock(), level, message))
        if len(self.logs) > 2000:
            del self.logs[:500]

    def _mmr(self, symbol: str) -> float:
        if self.mmr_override is not None:
            return self.mmr_override
        return mmr_for(symbol)

    def _mark(self, symbol: str) -> float:
        t = self.tickers.get(symbol)
        if not t:
            pos = self.positions.get(symbol)
            return pos.entry_price if pos else 0.0
        return t.mark or t.last or t.bid or t.ask or 0.0

    def on_book(self, book: Book) -> None:
        self.books[book.symbol] = book

    def equity(self) -> float:
        total = self.wallet
        for pos in self.positions.values():
            total += upl(pos.side, pos.entry_price, pos.qty, self._mark(pos.symbol))
        return total

    def _roll_day(self, now: int) -> None:
        day = _hk_day(now)
        if day != self.day_key:
            self.day_key = day
            self.day_start_equity = self.equity()

    def halted(self) -> bool:
        self._roll_day(self.clock())
        limit = self.limits.daily_loss_halt
        if limit <= 0:
            return False
        return self.equity() <= self.day_start_equity - limit

    def _available(self) -> float:
        locked = 0.0
        cross_upl = 0.0
        for pos in self.positions.values():
            mark = self._mark(pos.symbol)
            if pos.margin_mode == "isolated":
                locked += pos.margin
            else:
                locked += initial_margin(pos.qty, mark or pos.entry_price, pos.leverage)
                cross_upl += upl(pos.side, pos.entry_price, pos.qty, mark)
        for order in self.orders.values():
            if order.reduce_only or order.status not in ("open", "untriggered", "triggered"):
                continue
            px = order.price or order.stop_price or self._mark(order.symbol)
            if px and order.leverage > 0:
                locked += order.qty * px / order.leverage
        return self.wallet + cross_upl - locked

    def _estimate_price(self, req: OrderRequest) -> float:
        if req.type in ("limit", "stop_limit") and req.price:
            return float(req.price)
        if req.type in ("stop", "take_profit") and req.stop_price:
            return float(req.stop_price)
        t = self.tickers.get(req.symbol)
        if not t:
            return 0.0
        if req.side == "buy":
            return t.ask or t.last or t.mark
        return t.bid or t.last or t.mark

    def _margin_needed(self, req: OrderRequest, px: float) -> tuple[float, float, bool]:
        """返回 (所需新增保证金, 预计名义, 是否新开品种)。"""
        pos = self.positions.get(req.symbol)
        open_side = "long" if req.side == "buy" else "short"
        close_qty = 0.0
        if pos and pos.side != open_side:
            close_qty = min(pos.qty, req.qty)
        open_qty = max(0.0, req.qty - close_qty)
        if req.reduce_only:
            open_qty = 0.0
        projected = 0.0
        if pos and pos.side != open_side:
            projected = abs(req.qty - pos.qty) * px
        elif pos:
            projected = pos.qty * (self._mark(req.symbol) or px) + open_qty * px
        else:
            projected = open_qty * px
        if open_qty <= 0:
            return 0.0, projected, False
        need = open_qty * px / req.leverage
        if close_qty > 0 and pos:
            if pos.margin_mode == "isolated":
                released = pos.margin * (close_qty / pos.qty)
            else:
                released = close_qty * (self._mark(req.symbol) or px) / pos.leverage
            need = max(0.0, need - released)
        need += open_qty * px * self.taker_fee
        opens_new = pos is None
        return need, projected, opens_new

    def _reject(self, order: Order, reason: str) -> Order:
        if order.status == "open":
            transition(order, "rejected")
        elif order.status == "untriggered":
            transition(order, "rejected")
        else:
            order.status = "rejected"
        order.reason = reason
        order.updated_ts = self.clock()
        self.orders.pop(order.id, None)
        self.archive.append(order)
        self._log("warning", reason)
        return order

    def place(self, req: OrderRequest) -> Order:
        now = self.clock()
        initial = "untriggered" if req.type in ("stop", "stop_limit", "take_profit") else "open"
        order = Order(
            id=new_id(),
            symbol=req.symbol,
            side=req.side,
            type=req.type,
            qty=float(req.qty),
            price=req.price,
            stop_price=req.stop_price,
            reduce_only=req.reduce_only,
            post_only=req.post_only,
            status=initial,
            created_ts=now,
            updated_ts=now,
            tp=req.tp,
            sl=req.sl,
            leverage=float(req.leverage),
            margin_mode=req.margin_mode,
        )
        px = self._estimate_price(req)
        need, projected, opens_new = self._margin_needed(req, px or 0.0)
        view = {
            sym: PositionRisk(p.side, p.qty, self._mark(sym) or p.entry_price, p.margin_mode)
            for sym, p in self.positions.items()
        }
        self._roll_day(now)
        reason = pretrade(
            self.limits,
            side=req.side,
            symbol=req.symbol,
            qty=req.qty,
            leverage=req.leverage,
            est_price=px,
            reduce_only=req.reduce_only,
            order_type=req.type,
            price=req.price,
            stop_price=req.stop_price,
            equity=self.equity(),
            day_start_equity=self.day_start_equity,
            available=self._available(),
            positions=view,
            margin_needed=need,
            projected_notional=projected,
            opens_new_symbol=opens_new,
        )
        if reason:
            return self._reject(order, reason)
        pos = self.positions.get(req.symbol)
        open_side = "long" if req.side == "buy" else "short"
        opening = not req.reduce_only and (pos is None or pos.side == open_side or req.qty > pos.qty)
        if opening and pos and pos.margin_mode != req.margin_mode:
            return self._reject(order, "与当前持仓的保证金模式不一致")
        if req.type == "market":
            fill_px = self._market_price(req.side, req.symbol)
            if fill_px is None:
                return self._reject(order, "无行情，无法成交")
            self._fill(order, fill_px, "taker")
            return order
        if req.type == "limit":
            if req.post_only and self._would_take(req):
                return self._reject(order, "只做 Maker 会立即成交，已拒绝")
            self.orders[order.id] = order
            if self._limit_marketable(order):
                self._fill(order, float(order.price), "taker")
            else:
                self._log("info", f"限价委托 {order.id} 已挂出")
            return order
        if req.type in ("stop", "stop_limit", "take_profit"):
            self.orders[order.id] = order
            ticker = self.tickers.get(req.symbol)
            if ticker:
                self._maybe_trigger(order, ticker)
            return order
        return self._reject(order, f"不支持的委托类型 {req.type}")

    def _market_price(self, side: str, symbol: str) -> float | None:
        t = self.tickers.get(symbol)
        book = self.books.get(symbol)
        slip = self.slippage_bps / 10_000.0
        if side == "buy":
            px = None
            if book and book.asks:
                px = book.asks[0][0]
            elif t:
                px = t.ask or t.last or t.mark
            if not px:
                return None
            return px * (1 + slip)
        px = None
        if book and book.bids:
            px = book.bids[0][0]
        elif t:
            px = t.bid or t.last or t.mark
        if not px:
            return None
        return px * (1 - slip)

    def _would_take(self, req: OrderRequest) -> bool:
        if req.type != "limit" or not req.price:
            return False
        book = self.books.get(req.symbol)
        t = self.tickers.get(req.symbol)
        if req.side == "buy":
            ask = book.asks[0][0] if book and book.asks else (t.ask if t else 0)
            return bool(ask) and req.price >= ask
        bid = book.bids[0][0] if book and book.bids else (t.bid if t else 0)
        return bool(bid) and req.price <= bid

    def _limit_marketable(self, order: Order) -> bool:
        if not order.price:
            return False
        req = OrderRequest(
            symbol=order.symbol,
            side=order.side,
            type="limit",
            qty=order.qty,
            price=order.price,
        )
        return self._would_take(req)

    def cancel(self, order_id: str) -> Order | None:
        order = self.orders.get(order_id)
        if order is None or order.status not in ("open", "untriggered", "triggered", "partial"):
            return None
        transition(order, "canceled")
        order.updated_ts = self.clock()
        self.orders.pop(order_id, None)
        self.archive.append(order)
        self._log("info", f"已撤单 {order.id}")
        return order

    def cancel_all(self, symbol: str | None = None) -> int:
        ids = [
            oid
            for oid, order in self.orders.items()
            if symbol is None or order.symbol == symbol
        ]
        count = 0
        for oid in ids:
            if self.cancel(oid):
                count += 1
        return count

    def flatten(self, symbol: str | None = None) -> list[Fill]:
        self.cancel_all(symbol)
        before = len(self.fills)
        for pos in list(self.positions.values()):
            if symbol and pos.symbol != symbol:
                continue
            side = "sell" if pos.side == "long" else "buy"
            self.place(
                OrderRequest(
                    symbol=pos.symbol,
                    side=side,
                    type="market",
                    qty=pos.qty,
                    reduce_only=True,
                    leverage=pos.leverage,
                    margin_mode=pos.margin_mode,
                )
            )
        return self.fills[before:]

    def set_leverage(self, symbol: str, leverage: float) -> None:
        if leverage <= 0:
            raise ValueError("杠杆无效")
        if leverage - self.limits.max_leverage > 1e-9:
            raise ValueError(f"杠杆 {leverage:g} 超过上限 {self.limits.max_leverage:g}")
        pos = self.positions.get(symbol)
        if not pos:
            return
        new_margin = pos.qty * pos.entry_price / leverage
        extra = new_margin - pos.margin
        if extra > self._available() + 1e-6:
            raise ValueError("保证金不足，无法降低杠杆")
        pos.margin = new_margin
        pos.leverage = leverage

    def set_margin_mode(self, symbol: str, mode: str) -> None:
        if mode not in ("cross", "isolated"):
            raise ValueError("保证金模式无效")
        pos = self.positions.get(symbol)
        if pos and pos.margin_mode != mode:
            raise ValueError("有持仓时不能切换全仓/逐仓")

    def on_ticker(self, ticker: Ticker) -> None:
        self.tickers[ticker.symbol] = ticker
        now = self.clock()
        self._roll_day(now)
        self._sync_funding_clock(ticker, now)
        self._maybe_funding(ticker, now)
        self._check_working(ticker)
        self._check_liq(ticker)

    def _sync_funding_clock(self, ticker: Ticker, now: int) -> None:
        if ticker.symbol in self._next_funding:
            return
        nxt = ticker.next_funding_ts or 0
        if nxt <= now:
            nxt = now + 8 * 3_600_000
        self._next_funding[ticker.symbol] = nxt

    def _maybe_funding(self, ticker: Ticker, now: int) -> None:
        nxt = self._next_funding.get(ticker.symbol) or 0
        if nxt <= 0 or now < nxt:
            return
        pos = self.positions.get(ticker.symbol)
        mark = ticker.mark or ticker.last
        rate = ticker.funding_rate
        if pos and mark > 0 and rate:
            pay = pos.qty * mark * rate
            if pos.side == "short":
                pay = -pay
            self.wallet -= pay
            pos.funding += pay
            self._log("info", f"资金费 {ticker.symbol} {pay:+.4f} USDT")
        new_nxt = ticker.next_funding_ts if ticker.next_funding_ts and ticker.next_funding_ts > now else nxt + 8 * 3_600_000
        if new_nxt <= now:
            new_nxt = now + 8 * 3_600_000
        self._next_funding[ticker.symbol] = new_nxt

    def _check_working(self, ticker: Ticker) -> None:
        for order in list(self.orders.values()):
            if order.symbol != ticker.symbol:
                continue
            if order.status == "untriggered":
                self._maybe_trigger(order, ticker)
            elif order.status == "open" and order.type in ("limit", "stop_limit"):
                self._maybe_limit(order, ticker)

    def _maybe_limit(self, order: Order, ticker: Ticker) -> None:
        last = ticker.last or ticker.mark
        if not order.price or last <= 0:
            return
        if order.side == "buy" and last <= order.price:
            self._fill(order, float(order.price), "maker")
        elif order.side == "sell" and last >= order.price:
            self._fill(order, float(order.price), "maker")

    def _maybe_trigger(self, order: Order, ticker: Ticker) -> None:
        if order.status != "untriggered":
            return
        last = ticker.last or ticker.mark
        if last <= 0 or not order.stop_price:
            return
        stop = float(order.stop_price)
        if order.type == "take_profit":
            hit = last >= stop if order.side == "sell" else last <= stop
        else:
            hit = last >= stop if order.side == "buy" else last <= stop
        if not hit:
            return
        transition(order, "triggered")
        if order.type == "stop_limit":
            transition(order, "open")
            if self._limit_marketable(order):
                self._fill(order, float(order.price), "taker")
            return
        slip = self.slippage_bps / 10_000.0
        if order.side == "buy":
            px = max(last, stop) * (1 + slip)
        else:
            px = min(last, stop) * (1 - slip)
        self._fill(order, px, "taker")

    def _fill(self, order: Order, price: float, liquidity: str) -> _FillResult:
        if order.status not in ("open", "triggered", "partial"):
            # Market orders are created as open. Triggered stops too.
            # A freshly built market order is open. Good.
            pass
        result = self._apply(order, price, liquidity)
        if result.fill_qty <= _EPS:
            if order.status != "rejected":
                self._reject(order, order.reason or "没有成交")
            return result
        prev = order.filled_qty
        order.filled_qty += result.fill_qty
        order.avg_price = price if prev <= _EPS else (order.avg_price * prev + price * result.fill_qty) / order.filled_qty
        order.fee += result.fee
        order.updated_ts = self.clock()
        if order.status == "triggered":
            transition(order, "filled")
        elif order.status == "open":
            transition(order, "filled")
        elif order.status == "partial":
            transition(order, "filled")
        if order.filled_qty + _EPS < order.qty and order.reduce_only:
            order.reason = "只减仓，按可平数量成交"
        self.orders.pop(order.id, None)
        self.archive.append(order)
        if result.open_qty > _EPS and (order.tp or order.sl):
            self._spawn_brackets(order)
        self._log(
            "info",
            f"成交 {order.symbol} {order.side} {result.fill_qty:.6g} @ {price:.6g} {liquidity}",
        )
        return result

    def _apply(self, order: Order, price: float, liquidity: str) -> _FillResult:
        fee_rate = self.maker_fee if liquidity == "maker" else self.taker_fee
        symbol = order.symbol
        side = order.side
        pos = self.positions.get(symbol)
        open_side = "long" if side == "buy" else "short"
        qty = max(0.0, order.qty - order.filled_qty)
        close_qty = 0.0
        if pos and pos.side != open_side:
            close_qty = min(pos.qty, qty)
        open_qty = 0.0 if order.reduce_only else qty - close_qty
        fill_qty = close_qty + open_qty
        if fill_qty <= _EPS:
            order.reason = "只减仓但没有可减仓位"
            return _FillResult(0.0, 0.0, 0.0, 0.0)
        fee = price * fill_qty * fee_rate
        gross = 0.0
        funding_alloc = 0.0
        close_fee = fee * (close_qty / fill_qty) if fill_qty else 0.0
        if close_qty > 0 and pos is not None:
            if pos.side == "long":
                gross = (price - pos.entry_price) * close_qty
            else:
                gross = (pos.entry_price - price) * close_qty
            frac = close_qty / pos.qty
            funding_alloc = pos.funding * frac
            open_fee_alloc = pos.fee * frac
            entry = pos.entry_price
            opened = pos.opened_ts
            closed_side = pos.side
            pos.funding -= funding_alloc
            pos.fee *= 1.0 - frac
            pos.qty -= close_qty
            pos.margin *= 1.0 - frac
            if pos.qty <= _EPS:
                self.positions.pop(symbol, None)
                self._cancel_reduce_only(symbol, except_id=order.id)
            self.closed.append(
                ClosedTrade(
                    symbol=symbol,
                    side=closed_side,
                    qty=close_qty,
                    entry=entry,
                    exit=price,
                    opened_ts=opened,
                    closed_ts=self.clock(),
                    pnl=gross - close_fee - open_fee_alloc,
                    fee=close_fee + open_fee_alloc,
                    funding=funding_alloc,
                    reason="强平" if order.reason == "强平" else "trade",
                )
            )
        self.wallet -= fee
        self.wallet += gross
        if open_qty > _EPS:
            add_margin = open_qty * price / order.leverage
            existing = self.positions.get(symbol)
            if existing is None:
                self.positions[symbol] = Position(
                    symbol=symbol,
                    side=open_side,
                    qty=open_qty,
                    entry_price=price,
                    leverage=order.leverage,
                    margin_mode=order.margin_mode,
                    margin=add_margin,
                    opened_ts=self.clock(),
                    fee=fee * (open_qty / fill_qty),
                )
            else:
                existing.entry_price = (existing.entry_price * existing.qty + price * open_qty) / (existing.qty + open_qty)
                existing.qty += open_qty
                existing.margin += add_margin
                existing.leverage = order.leverage
                existing.fee += fee * (open_qty / fill_qty)
        self.fills.append(
            Fill(
                id=new_id("FL"),
                order_id=order.id,
                symbol=symbol,
                side=side,
                qty=fill_qty,
                price=price,
                fee=fee,
                liquidity=liquidity,
                realized_pnl=gross,
                ts=self.clock(),
                reduce_only=order.reduce_only,
            )
        )
        if len(self.fills) > 2000:
            del self.fills[:500]
        return _FillResult(fill_qty, open_qty, gross, fee)

    def _spawn_brackets(self, parent: Order) -> None:
        pos = self.positions.get(parent.symbol)
        if not pos:
            return
        close_side = "sell" if pos.side == "long" else "buy"
        now = self.clock()
        if parent.sl:
            oid = new_id()
            self.orders[oid] = Order(
                id=oid,
                symbol=parent.symbol,
                side=close_side,
                type="stop",
                qty=pos.qty,
                price=None,
                stop_price=parent.sl,
                reduce_only=True,
                post_only=False,
                status="untriggered",
                created_ts=now,
                updated_ts=now,
                parent_id=parent.id,
                leverage=pos.leverage,
                margin_mode=pos.margin_mode,
            )
        if parent.tp:
            oid = new_id()
            self.orders[oid] = Order(
                id=oid,
                symbol=parent.symbol,
                side=close_side,
                type="take_profit",
                qty=pos.qty,
                price=None,
                stop_price=parent.tp,
                reduce_only=True,
                post_only=False,
                status="untriggered",
                created_ts=now,
                updated_ts=now,
                parent_id=parent.id,
                leverage=pos.leverage,
                margin_mode=pos.margin_mode,
            )

    def _cancel_reduce_only(self, symbol: str, except_id: str | None = None) -> None:
        for oid, order in list(self.orders.items()):
            if oid == except_id:
                continue
            if order.symbol == symbol and order.reduce_only and order.status in ("open", "untriggered", "triggered"):
                self.cancel(oid)

    def _liq_price(self, pos: Position) -> float:
        mark = self._mark(pos.symbol)
        mmr = self._mmr(pos.symbol)
        if pos.margin_mode == "isolated":
            return isolated_liq(pos.side, pos.entry_price, pos.qty, pos.margin, mmr)
        iso_locked = sum(p.margin for p in self.positions.values() if p.margin_mode == "isolated" and p.symbol != pos.symbol)
        # This position's margin is not segregated when the mode is cross.
        other_upl = 0.0
        other_maint = 0.0
        for other in self.positions.values():
            if other.symbol == pos.symbol or other.margin_mode != "cross":
                continue
            om = self._mark(other.symbol)
            other_upl += upl(other.side, other.entry_price, other.qty, om)
            other_maint += maintenance_margin(other.qty, om, self._mmr(other.symbol))
        # Isolated locks on other symbols are not available to this cross position.
        wallet = self.wallet - sum(p.margin for p in self.positions.values() if p.margin_mode == "isolated")
        _ = iso_locked
        _ = mark
        return cross_liq(pos.side, pos.entry_price, pos.qty, mmr, wallet, other_upl, other_maint)

    def _check_liq(self, ticker: Ticker) -> None:
        pos = self.positions.get(ticker.symbol)
        mark = ticker.mark or ticker.last
        if pos and pos.margin_mode == "isolated" and mark > 0:
            liq = self._liq_price(pos)
            hit = (pos.side == "long" and mark <= liq) or (pos.side == "short" and liq > 0 and mark >= liq)
            if hit:
                self._liquidate(pos, liq if liq > 0 else mark)
                pos = None
        self._check_cross(ticker.symbol)

    def _check_cross(self, touched: str) -> None:
        cross_positions = [p for p in self.positions.values() if p.margin_mode == "cross"]
        if not cross_positions:
            return
        iso_lock = sum(p.margin for p in self.positions.values() if p.margin_mode == "isolated")
        cross_upl = 0.0
        maint = 0.0
        for pos in cross_positions:
            mark = self._mark(pos.symbol)
            cross_upl += upl(pos.side, pos.entry_price, pos.qty, mark)
            maint += maintenance_margin(pos.qty, mark, self._mmr(pos.symbol))
        equity = self.wallet - iso_lock + cross_upl
        if maint <= 0 or equity > maint:
            return
        for pos in list(cross_positions):
            if pos.symbol in self.positions:
                self._liquidate(self.positions[pos.symbol], self._mark(pos.symbol) or pos.entry_price)
        self._log("warning", f"全仓保证金率击穿，已强平（触发 {touched}）")

    def _liquidate(self, pos: Position, price: float) -> None:
        side = "sell" if pos.side == "long" else "buy"
        order = Order(
            id=new_id("LQ"),
            symbol=pos.symbol,
            side=side,
            type="market",
            qty=pos.qty,
            price=None,
            stop_price=None,
            reduce_only=True,
            post_only=False,
            status="open",
            created_ts=self.clock(),
            updated_ts=self.clock(),
            leverage=pos.leverage,
            margin_mode=pos.margin_mode,
            reason="强平",
        )
        self._log("warning", f"强平 {pos.symbol} {pos.side} {pos.qty:.6g} @ {price:.6g}")
        self._fill(order, price, "taker")

    def snapshot(self) -> AccountSnapshot:
        views: list[PositionView] = []
        total_upl = 0.0
        total_maint = 0.0
        total_im = 0.0
        for pos in self.positions.values():
            mark = self._mark(pos.symbol)
            pnl = upl(pos.side, pos.entry_price, pos.qty, mark)
            total_upl += pnl
            mmr = self._mmr(pos.symbol)
            maint = maintenance_margin(pos.qty, mark, mmr)
            total_maint += maint
            im = pos.margin if pos.margin_mode == "isolated" else initial_margin(pos.qty, mark or pos.entry_price, pos.leverage)
            total_im += im
            roe = pnl / pos.margin if pos.margin else 0.0
            views.append(
                PositionView(
                    symbol=pos.symbol,
                    side=pos.side,
                    qty=pos.qty,
                    entry=pos.entry_price,
                    mark=mark,
                    liq=self._liq_price(pos),
                    upl=pnl,
                    roe=roe,
                    margin=pos.margin,
                    leverage=pos.leverage,
                    margin_mode=pos.margin_mode,
                    funding=pos.funding,
                    notional=pos.qty * mark,
                )
            )
        equity = self.wallet + total_upl
        halt = self.halted()
        return AccountSnapshot(
            wallet=self.wallet,
            equity=equity,
            upl=total_upl,
            realized=self.wallet - self.initial_wallet,
            available=self._available(),
            margin_ratio=margin_ratio(total_maint, equity),
            maint=total_maint,
            initial_margin=total_im,
            positions=views,
            open_orders=[o for o in self.orders.values() if o.status in ("open", "partial")],
            conditional=[o for o in self.orders.values() if o.status in ("untriggered", "triggered")],
            fills=list(self.fills[-300:]),
            closed=list(self.closed[-300:]),
            halted=halt,
            halt_reason="日亏损停机，仅允许减仓" if halt else "",
            mode=self.mode,
        )

    def preview(self, req: OrderRequest) -> dict:
        px = self._estimate_price(req)
        need, projected, _opens = self._margin_needed(req, px or 0.0)
        fee = (px or 0) * req.qty * (self.maker_fee if req.post_only or req.type == "limit" else self.taker_fee)
        liq = 0.0
        if px and req.qty > 0 and req.leverage > 0 and not req.reduce_only:
            margin = req.qty * px / req.leverage
            mmr = self._mmr(req.symbol)
            side = "long" if req.side == "buy" else "short"
            if req.margin_mode == "isolated":
                liq = isolated_liq(side, px, req.qty, margin, mmr)
            else:
                iso_lock = sum(p.margin for p in self.positions.values() if p.margin_mode == "isolated")
                liq = cross_liq(side, px, req.qty, mmr, self.wallet - iso_lock)
        reason = ""
        if px <= 0:
            reason = "无行情"
        return {
            "price": px,
            "margin": need,
            "notional": projected,
            "fee": fee,
            "liq": liq,
            "available": self._available(),
            "error": reason,
        }

    def reset(self, wallet: float | None = None) -> None:
        cash = self.initial_wallet if wallet is None else float(wallet)
        self.initial_wallet = cash
        self.wallet = cash
        self.positions.clear()
        self.orders.clear()
        self.fills.clear()
        self.closed.clear()
        self.archive.clear()
        self._next_funding.clear()
        self.day_key = _hk_day(self.clock())
        self.day_start_equity = cash
        self._log("info", "账户已重置")

    def to_dict(self) -> dict:
        return {
            "initial_wallet": self.initial_wallet,
            "wallet": self.wallet,
            "mode": self.mode,
            "day_key": self.day_key,
            "day_start_equity": self.day_start_equity,
            "positions": [p.to_dict() for p in self.positions.values()],
            "orders": [o.to_dict() for o in self.orders.values()],
            "fills": [f.to_dict() for f in self.fills[-500:]],
            "closed": [c.to_dict() for c in self.closed[-500:]],
            "next_funding": self._next_funding,
        }

    def restore(self, raw: dict) -> None:
        self.initial_wallet = float(raw.get("initial_wallet", self.initial_wallet))
        self.wallet = float(raw.get("wallet", self.wallet))
        self.day_key = str(raw.get("day_key", self.day_key))
        self.day_start_equity = float(raw.get("day_start_equity", self.wallet))
        self.positions = {p["symbol"]: Position.from_dict(p) for p in raw.get("positions", [])}
        self.orders = {o["id"]: Order.from_dict(o) for o in raw.get("orders", [])}
        self.fills = [Fill.from_dict(f) for f in raw.get("fills", [])]
        self.closed = [ClosedTrade.from_dict(c) for c in raw.get("closed", [])]
        self._next_funding = {str(k): int(v) for k, v in (raw.get("next_funding") or {}).items()}

    def save(self, path: Path | None = None) -> None:
        target = path or self.path
        if target is None:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), ensure_ascii=False), encoding="utf-8")
        self.path = target

    @classmethod
    def load(cls, path: Path, **kwargs) -> "PaperBroker":
        broker = cls(**kwargs)
        broker.path = path
        if path.exists():
            try:
                broker.restore(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError, KeyError, TypeError):
                pass
        return broker
