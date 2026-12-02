from galaxy_cqt.core.models import OrderRequest
from galaxy_cqt.exchanges.live import build_ccxt_order


def test_stop_and_bracket_params_stay_unified():
    stop = OrderRequest("BTC/USDT:USDT", "sell", "stop", 0.01, stop_price=90, reduce_only=True, leverage=5)
    order_type, price, params = build_ccxt_order("binance", stop)
    assert order_type == "market"
    assert price is None
    assert params["triggerPrice"] == 90
    assert params["reduceOnly"] is True

    limit = OrderRequest("BTC/USDT:USDT", "buy", "limit", 0.02, price=100, post_only=True, tp=110, sl=95, leverage=3)
    order_type, price, params = build_ccxt_order("binance", limit)
    assert order_type == "limit"
    assert price == 100
    assert params["postOnly"] is True
    assert params["timeInForce"] == "GTX"
    assert params["takeProfitPrice"] == 110
    assert params["stopLossPrice"] == 95

    bybit = OrderRequest("ETH/USDT:USDT", "buy", "stop_limit", 1, price=101, stop_price=100, leverage=2)
    _, _, params = build_ccxt_order("bybit", bybit)
    assert params["triggerPrice"] == 100
    assert params["triggerDirection"] == 1


def test_unarmed_live_order_is_not_a_network_call(monkeypatch):
    from galaxy_cqt.core.risk import RiskLimits
    from galaxy_cqt.exchanges.live import LiveBroker

    class Boom:
        venue = "okx"

        def set_leverage(self, *args, **kwargs):
            raise AssertionError("should not set leverage")

        def create_order(self, *args, **kwargs):
            raise AssertionError("should not send")

    broker = LiveBroker(Boom(), RiskLimits(), armed=False)
    order = broker.place(OrderRequest("BTC/USDT:USDT", "buy", "market", 0.01, leverage=3))
    assert order.status == "rejected"
    assert "还不能发单" in order.reason
