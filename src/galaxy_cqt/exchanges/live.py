"""实盘通道。只有 armed 为真时才会调用 CCXT 下单。演示和模拟不会进入这里。"""

from __future__ import annotations

from galaxy_cqt.core.models import AccountSnapshot, Fill, Order, OrderRequest, PositionView, new_id, now_ms
from galaxy_cqt.core.risk import PositionRisk, RiskLimits, pretrade
from galaxy_cqt.exchanges.ccxt_rest import CcxtRest


def build_ccxt_order(venue: str, req: OrderRequest) -> tuple[str, float | None, dict]:
    """统一参数。止损用 triggerPrice，括号单用 stopLossPrice / takeProfitPrice。"""
    params: dict = {}
    order_type = req.type
    price = req.price
    if req.reduce_only:
        params["reduceOnly"] = True
    if req.post_only:
        params["postOnly"] = True
        if venue == "binance":
            params["timeInForce"] = "GTX"
    if req.type == "stop":
        order_type = "market"
        price = None
        params["triggerPrice"] = req.stop_price
    elif req.type == "stop_limit":
        order_type = "limit"
        params["triggerPrice"] = req.stop_price
    elif req.type == "take_profit":
        order_type = "market"
        price = None
        params["takeProfitPrice"] = req.stop_price
    if req.type in ("market", "limit"):
        if req.sl:
            params["stopLossPrice"] = req.sl
        if req.tp:
            params["takeProfitPrice"] = req.tp
    if venue == "bybit" and req.stop_price and req.type in ("stop", "stop_limit"):
        params["triggerDirection"] = 1 if req.side == "buy" else 2
    return order_type, price, params


def _f(value, default=0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


class LiveBroker:
    """缓存交易所快照。标记价由公共行情刷新，持仓和委托靠 REST 轮询校正。"""

    def __init__(self, rest: CcxtRest, limits: RiskLimits, armed: bool = False):
        self.rest = rest
        self.limits = limits
        self.armed = False  # 永不从配置里带出来；必须由界面当场打开
        self._armed_runtime = bool(armed)
        self.armed = self._armed_runtime
        self.wallet = 0.0
        self.initial_wallet = 0.0
        self.positions: list[dict] = []
        self.orders: list[Order] = []
        self.fills: list[Fill] = []
        self.marks: dict[str, float] = {}
        self.last_error = ""
        self.mode = "live"
        self.day_start_equity = 0.0
        self._seeded = False

    def set_armed(self, armed: bool) -> None:
        self.armed = bool(armed)

    def on_ticker(self, symbol: str, mark: float, last: float) -> None:
        px = mark or last
        if px:
            self.marks[symbol] = px

    def refresh(self, symbols: list[str] | None = None) -> None:
        self.wallet = self.rest.fetch_balance_usdt()
        if not self._seeded:
            self.initial_wallet = self.wallet
            self.day_start_equity = self.wallet
            self._seeded = True
        raw_positions = self.rest.fetch_positions(symbols)
        parsed = []
        for row in raw_positions or []:
            contracts = abs(_f(row.get("contracts")))
            if contracts <= 0:
                continue
            cs = _f(row.get("contractSize"), 1.0) or 1.0
            side = (row.get("side") or "").lower()
            if side not in ("long", "short"):
                side = "long" if _f(row.get("contracts")) > 0 else "short"
            symbol = row.get("symbol")
            parsed.append(
                {
                    "symbol": symbol,
                    "side": side,
                    "qty": contracts * cs,
                    "entry": _f(row.get("entryPrice")),
                    "mark": _f(row.get("markPrice")) or self.marks.get(symbol, 0.0),
                    "upl": _f(row.get("unrealizedPnl")),
                    "leverage": _f(row.get("leverage"), 1.0) or 1.0,
                    "liq": _f(row.get("liquidationPrice")),
                    "margin_mode": (row.get("marginMode") or "cross").lower(),
                    "margin": _f(row.get("initialMargin")) or _f(row.get("collateral")),
                    "maint": _f(row.get("maintenanceMargin")),
                }
            )
        self.positions = parsed
        raw_orders = self.rest.fetch_open_orders()
        self.orders = [self._parse_order(row) for row in raw_orders or []]

    def _parse_order(self, row: dict) -> Order:
        status = (row.get("status") or "open").lower()
        if status in ("open", "new"):
            mapped = "open"
        elif status in ("closed", "filled"):
            mapped = "filled"
        elif status in ("canceled", "cancelled"):
            mapped = "canceled"
        else:
            mapped = "open"
        info = row.get("info") or {}
        stop = row.get("stopPrice") or row.get("triggerPrice") or info.get("stopPrice")
        return Order(
            id=str(row.get("id") or new_id("EX")),
            symbol=row.get("symbol") or "",
            side=(row.get("side") or "").lower(),
            type=(row.get("type") or "limit").lower(),
            qty=_f(row.get("amount")),
            price=_f(row.get("price")) or None,
            stop_price=_f(stop) or None,
            reduce_only=bool(row.get("reduceOnly") or info.get("reduceOnly")),
            post_only=bool(row.get("postOnly")),
            status=mapped,
            filled_qty=_f(row.get("filled")),
            avg_price=_f(row.get("average")),
            created_ts=int(row.get("timestamp") or now_ms()),
            updated_ts=int(row.get("lastUpdateTimestamp") or row.get("timestamp") or now_ms()),
        )

    def _view(self) -> dict[str, PositionRisk]:
        out = {}
        for pos in self.positions:
            out[pos["symbol"]] = PositionRisk(pos["side"], pos["qty"], pos["mark"] or pos["entry"], pos["margin_mode"])
        return out

    def place(self, req: OrderRequest) -> Order:
        now = now_ms()
        order = Order(
            id=new_id("LV"),
            symbol=req.symbol,
            side=req.side,
            type=req.type,
            qty=req.qty,
            price=req.price,
            stop_price=req.stop_price,
            reduce_only=req.reduce_only,
            post_only=req.post_only,
            status="rejected",
            created_ts=now,
            updated_ts=now,
            tp=req.tp,
            sl=req.sl,
            leverage=req.leverage,
            margin_mode=req.margin_mode,
        )
        if not self.armed:
            order.reason = "实盘还不能发单，委托未发送"
            self.last_error = order.reason
            return order
        mark = self.marks.get(req.symbol) or req.price or req.stop_price or 0.0
        positions = self._view()
        pos = positions.get(req.symbol)
        open_side = "long" if req.side == "buy" else "short"
        close_qty = min(pos.qty, req.qty) if pos and pos.side != open_side else 0.0
        open_qty = 0.0 if req.reduce_only else max(0.0, req.qty - close_qty)
        px = req.price or req.stop_price or mark
        projected = open_qty * px
        if pos and pos.side == open_side:
            projected = pos.qty * (pos.mark or px) + open_qty * px
        elif pos and pos.side != open_side:
            projected = abs(req.qty - pos.qty) * px
        need = open_qty * px / req.leverage if req.leverage and open_qty else 0.0
        equity = self.wallet + sum(_f(p["upl"]) for p in self.positions)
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
            equity=equity,
            day_start_equity=self.day_start_equity or equity,
            available=max(0.0, equity * 0.95),
            positions=positions,
            margin_needed=need,
            projected_notional=projected,
            opens_new_symbol=pos is None and not req.reduce_only,
        )
        if reason:
            order.reason = reason
            self.last_error = reason
            return order
        try:
            try:
                self.rest.set_leverage(req.symbol, req.leverage)
            except Exception as exc:
                self.last_error = f"设置杠杆：{exc}"
            try:
                self.rest.set_margin_mode(req.symbol, req.margin_mode)
            except Exception as exc:
                self.last_error = f"设置保证金模式：{exc}"
            market = self.rest.market(req.symbol)
            cs = _f(market.get("contractSize"), 1.0) or 1.0
            contracts = req.qty / cs
            amount = float(self.rest.ex.amount_to_precision(req.symbol, contracts))
            if amount <= 0:
                order.reason = "数量低于交易所最小下单单位"
                return order
            order_type, price, params = build_ccxt_order(self.rest.venue, req)
            if price:
                price = float(self.rest.ex.price_to_precision(req.symbol, price))
            raw = self.rest.create_order(req.symbol, order_type, req.side, amount, price, params)
            parsed = self._parse_order(raw)
            parsed.leverage = req.leverage
            parsed.margin_mode = req.margin_mode
            parsed.reason = ""
            self.last_error = ""
            return parsed
        except Exception as exc:
            order.reason = f"交易所拒绝：{exc}"
            self.last_error = order.reason
            return order

    def cancel(self, order_id: str, symbol: str) -> None:
        if not self.armed:
            raise RuntimeError("实盘还不能发单，撤单未发送")
        self.rest.cancel_order(order_id, symbol)

    def cancel_all(self, symbol: str | None = None) -> int:
        if not self.armed:
            raise RuntimeError("实盘还不能发单，撤单未发送")
        count = 0
        for order in list(self.orders):
            if symbol and order.symbol != symbol:
                continue
            self.rest.cancel_order(order.id, order.symbol)
            count += 1
        return count

    def flatten(self, symbol: str | None = None) -> None:
        if not self.armed:
            raise RuntimeError("实盘还不能发单，平仓未发送")
        self.cancel_all(symbol)
        for pos in list(self.positions):
            if symbol and pos["symbol"] != symbol:
                continue
            side = "sell" if pos["side"] == "long" else "buy"
            self.place(
                OrderRequest(
                    symbol=pos["symbol"],
                    side=side,
                    type="market",
                    qty=pos["qty"],
                    reduce_only=True,
                    leverage=pos["leverage"] or 1,
                    margin_mode=pos["margin_mode"] if pos["margin_mode"] in ("cross", "isolated") else "cross",
                )
            )

    def snapshot(self) -> AccountSnapshot:
        views = []
        upl = 0.0
        maint = 0.0
        initial = 0.0
        for pos in self.positions:
            mark = self.marks.get(pos["symbol"]) or pos["mark"] or pos["entry"]
            pnl = pos["upl"]
            if mark and pos["entry"] and pos["qty"]:
                pnl = (mark - pos["entry"]) * pos["qty"] if pos["side"] == "long" else (pos["entry"] - mark) * pos["qty"]
            upl += pnl
            maint += pos["maint"]
            initial += pos["margin"]
            margin = pos["margin"] or 0.0
            views.append(
                PositionView(
                    symbol=pos["symbol"],
                    side=pos["side"],
                    qty=pos["qty"],
                    entry=pos["entry"],
                    mark=mark,
                    liq=pos["liq"],
                    upl=pnl,
                    roe=(pnl / margin) if margin else 0.0,
                    margin=margin,
                    leverage=pos["leverage"],
                    margin_mode=pos["margin_mode"],
                    funding=0.0,
                    notional=pos["qty"] * mark,
                )
            )
        equity = self.wallet + upl
        ratio = (maint / equity) if equity > 0 else 0.0
        halt = self.limits.daily_loss_halt > 0 and self.day_start_equity and equity <= self.day_start_equity - self.limits.daily_loss_halt
        return AccountSnapshot(
            wallet=self.wallet,
            equity=equity,
            upl=upl,
            realized=self.wallet - self.initial_wallet,
            available=max(0.0, equity - initial),
            margin_ratio=ratio,
            maint=maint,
            initial_margin=initial,
            positions=views,
            open_orders=[o for o in self.orders if o.status in ("open", "partial")],
            conditional=[o for o in self.orders if o.stop_price],
            fills=list(self.fills[-200:]),
            closed=[],
            halted=bool(halt),
            halt_reason="日亏损停机，仅允许减仓" if halt else "",
            mode="live",
        )
