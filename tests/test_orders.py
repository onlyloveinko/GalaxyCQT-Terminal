import pytest

from wuyin_desk.core.models import ORDER_TRANSITIONS, Book, Order, OrderRequest, Ticker
from wuyin_desk.core.risk import RiskLimits
from wuyin_desk.exchanges.paper import PaperBroker, transition

SYM = "BTC/USDT:USDT"


def _broker(**kwargs) -> PaperBroker:
    clock = kwargs.pop("clock", None)
    broker = PaperBroker(
        wallet=kwargs.pop("wallet", 100_000),
        limits=kwargs.pop("limits", RiskLimits(max_leverage=20, max_notional=500_000, daily_loss_halt=5_000, max_positions=4)),
        maker_fee=kwargs.pop("maker_fee", 0.0),
        taker_fee=kwargs.pop("taker_fee", 0.0),
        slippage_bps=kwargs.pop("slippage_bps", 0.0),
        clock=clock,
        mmr_override=kwargs.pop("mmr_override", 0.0),
        mode="demo",
    )
    return broker


def _seed(broker: PaperBroker, last=100.0, mark=None, funding=0.0, nxt=9_000_000_000_000):
    broker.on_ticker(
        Ticker(
            symbol=SYM,
            last=last,
            mark=last if mark is None else mark,
            bid=last - 0.1,
            ask=last + 0.1,
            funding_rate=funding,
            next_funding_ts=nxt,
        )
    )
    broker.on_book(Book(symbol=SYM, bids=[(last - 0.1, 2)], asks=[(last + 0.1, 2)]))


def test_market_buy_opens_long_and_is_filled():
    broker = _broker()
    _seed(broker, 100)
    order = broker.place(OrderRequest(SYM, "buy", "market", 1, leverage=5, margin_mode="isolated"))
    assert order.status == "filled"
    pos = broker.positions[SYM]
    assert pos.side == "long"
    assert pos.qty == pytest.approx(1)
    assert pos.entry_price == pytest.approx(100.1)  # ask, no slip


def test_limit_rests_then_fills_as_maker_when_price_trades_through():
    broker = _broker()
    _seed(broker, 100)
    order = broker.place(OrderRequest(SYM, "buy", "limit", 1, price=99, leverage=5, margin_mode="cross"))
    assert order.status == "open"
    assert SYM not in broker.positions
    _seed(broker, 98.5)
    assert order.status == "filled"
    assert broker.positions[SYM].entry_price == pytest.approx(99)
    assert broker.fills[-1].liquidity == "maker"


def test_post_only_rejects_when_it_would_take():
    broker = _broker()
    _seed(broker, 100)
    order = broker.place(OrderRequest(SYM, "buy", "limit", 1, price=101, post_only=True, leverage=5))
    assert order.status == "rejected"
    assert "Maker" in order.reason
    assert not broker.positions


def test_reduce_only_rejects_without_position_and_clips_to_size():
    broker = _broker()
    _seed(broker, 100)
    rejected = broker.place(OrderRequest(SYM, "sell", "market", 1, reduce_only=True, leverage=5))
    assert rejected.status == "rejected"
    broker.place(OrderRequest(SYM, "buy", "market", 1, leverage=5, margin_mode="isolated"))
    _seed(broker, 110)
    closing = broker.place(OrderRequest(SYM, "sell", "market", 2, reduce_only=True, leverage=5, margin_mode="isolated"))
    assert closing.status == "filled"
    assert closing.filled_qty == pytest.approx(1)
    assert SYM not in broker.positions
    assert broker.closed[-1].pnl == pytest.approx((110 - 0.1 - 100.1) * 1)


def test_stop_and_take_profit_are_untriggered_then_fire():
    broker = _broker()
    _seed(broker, 100)
    order = broker.place(
        OrderRequest(SYM, "buy", "market", 1, leverage=5, margin_mode="isolated", sl=95, tp=110)
    )
    assert order.status == "filled"
    conditional = [o for o in broker.orders.values()]
    kinds = sorted(o.type for o in conditional)
    assert kinds == ["stop", "take_profit"]
    assert all(o.status == "untriggered" and o.reduce_only for o in conditional)
    _seed(broker, 94)
    assert SYM not in broker.positions
    assert broker.closed[-1].exit == pytest.approx(94)  # gap through 95, fill at last with 0 slip


def test_cancel_open_limit():
    broker = _broker()
    _seed(broker, 100)
    order = broker.place(OrderRequest(SYM, "sell", "limit", 1, price=105, leverage=5))
    assert order.status == "open"
    canceled = broker.cancel(order.id)
    assert canceled.status == "canceled"
    assert order.id not in broker.orders
    assert broker.cancel(order.id) is None


def test_flip_realizes_long_and_opens_short():
    broker = _broker()
    _seed(broker, 100)
    broker.place(OrderRequest(SYM, "buy", "market", 1, leverage=5, margin_mode="cross"))
    entry = broker.positions[SYM].entry_price
    _seed(broker, 110)
    broker.place(OrderRequest(SYM, "sell", "market", 2, leverage=5, margin_mode="cross"))
    pos = broker.positions[SYM]
    assert pos.side == "short"
    assert pos.qty == pytest.approx(1)
    assert broker.closed[-1].qty == pytest.approx(1)
    assert broker.closed[-1].pnl == pytest.approx(110 - 0.1 - entry)


def test_leverage_cap_and_daily_halt_and_kill_switch():
    limits = RiskLimits(max_leverage=5, max_notional=50_000, daily_loss_halt=1_000, max_positions=2)
    broker = _broker(limits=limits)
    _seed(broker, 100)
    too_hot = broker.place(OrderRequest(SYM, "buy", "market", 1, leverage=10))
    assert too_hot.status == "rejected"
    assert "杠杆" in too_hot.reason
    broker.place(OrderRequest(SYM, "buy", "market", 1, leverage=5, margin_mode="isolated"))
    broker.day_start_equity = broker.equity() + 5_000
    blocked = broker.place(OrderRequest(SYM, "buy", "market", 0.1, leverage=2, margin_mode="isolated"))
    assert blocked.status == "rejected"
    assert "日亏损" in blocked.reason
    assert broker.snapshot().halted
    fills = broker.flatten()
    assert fills
    assert not broker.positions


def test_isolated_liquidation_wipes_margin_not_the_whole_wallet():
    broker = _broker(wallet=1_000, mmr_override=0.0)
    _seed(broker, 100)
    broker.place(OrderRequest(SYM, "buy", "market", 10, leverage=10, margin_mode="isolated"))
    entry = broker.positions[SYM].entry_price
    margin = broker.positions[SYM].margin
    assert margin == pytest.approx(entry * 10 / 10)
    _seed(broker, 80)
    assert SYM not in broker.positions
    assert broker.closed[-1].reason == "强平"
    # mmr 0, no fee: loss equals isolated margin, residual wallet remains.
    assert broker.wallet == pytest.approx(1_000 - margin)


def test_funding_payment_long_pays_positive_rate():
    clock = [1_000_000]
    broker = _broker(clock=lambda: clock[0], mmr_override=0.0)
    _seed(broker, 100, funding=0.001, nxt=1_000_000 + 5_000)
    broker.place(OrderRequest(SYM, "buy", "market", 2, leverage=5, margin_mode="cross"))
    before = broker.wallet
    clock[0] = 1_000_000 + 5_000
    _seed(broker, 100, funding=0.001, nxt=1_000_000 + 5_000)
    mark = 100
    assert broker.wallet == pytest.approx(before - 2 * mark * 0.001)
    assert broker.positions[SYM].funding == pytest.approx(2 * mark * 0.001)


def test_illegal_transition_is_rejected():
    order = Order(
        id="X",
        symbol=SYM,
        side="buy",
        type="limit",
        qty=1,
        price=1,
        stop_price=None,
        reduce_only=False,
        post_only=False,
        status="filled",
    )
    with pytest.raises(ValueError):
        transition(order, "open")
    assert "filled" in ORDER_TRANSITIONS
    assert "canceled" not in ORDER_TRANSITIONS["filled"]
