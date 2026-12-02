import numpy as np
import pytest

from galaxy_cqt.backtest.engine import BacktestConfig, run_backtest
from galaxy_cqt.core.models import Candle, FundingPoint
from galaxy_cqt.strategies.ema_cross import EmaCrossSample
from galaxy_cqt.strategies.interface import IStrategy


def _flat(n=40, price=100.0, start=1_700_000_000_000, step=3_600_000):
    out = []
    for i in range(n):
        out.append(Candle(ts=start + i * step, open=price, high=price + 0.4, low=price - 0.4, close=price, volume=10))
    return out


class OnceLong(IStrategy):
    startup_candle_count = 1
    can_short = True

    def __init__(self, entry_i=10, exit_i=15, stop=None, take=None):
        self.entry_i = entry_i
        self.exit_i = exit_i
        self._stop = stop
        self._take = take

    def populate_entry_trend(self, df, metadata):
        df["enter_long"] = False
        df["enter_short"] = False
        df.loc[df.index[self.entry_i], "enter_long"] = True
        return df

    def populate_exit_trend(self, df, metadata):
        df["exit_long"] = False
        df["exit_short"] = False
        df.loc[df.index[self.exit_i], "exit_long"] = True
        return df

    def stop_price(self, side, entry, row):
        return self._stop

    def take_profit(self, side, entry, row):
        return self._take


def test_entry_fills_on_next_open_not_signal_bar():
    candles = []
    for i in range(40):
        px = 100 + i
        candles.append(Candle(ts=1_700_000_000_000 + i * 3_600_000, open=px, high=px + 0.5, low=px - 0.5, close=px + 0.2, volume=5))
    cfg = BacktestConfig(slippage_bps=0, taker_fee=0, maker_fee=0, leverage=1, margin_pct=0.5, mmr=0.05, funding=False)
    result = run_backtest(candles, [], OnceLong(10, 15), cfg)
    trade = next(t for t in result.trades if t.reason != "eod" or t.exit_ts != candles[-1].ts)
    assert trade.entry == pytest.approx(candles[11].open)
    assert trade.exit == pytest.approx(candles[16].open)
    assert trade.entry != candles[10].close
    assert trade.reason == "signal"


def test_future_bars_do_not_change_an_earlier_fill():
    candles = []
    for i in range(40):
        px = 100 + i * 0.1
        candles.append(Candle(ts=1_700_000_000_000 + i * 3_600_000, open=px, high=px + 0.2, low=px - 0.2, close=px, volume=3))
    cfg = BacktestConfig(slippage_bps=0, taker_fee=0, maker_fee=0, leverage=2, margin_pct=0.25, mmr=0.05, funding=False)
    original = run_backtest(candles, [], OnceLong(8, 12), cfg)
    shocked = []
    for i, candle in enumerate(candles):
        if i <= 16:
            shocked.append(candle)
        else:
            shocked.append(Candle(candle.ts, candle.open * 3, candle.high * 3, candle.low * 3, candle.close * 3, candle.volume))
    perturbed = run_backtest(shocked, [], OnceLong(8, 12), cfg)
    assert original.trades[0].entry == pytest.approx(perturbed.trades[0].entry)
    assert original.trades[0].exit == pytest.approx(perturbed.trades[0].exit)
    assert original.trades[0].net_pnl == pytest.approx(perturbed.trades[0].net_pnl)


def test_prefix_equity_matches_full_run_for_causal_strategy():
    rng = np.random.default_rng(7)
    price = 100.0
    candles = []
    ts = 1_700_000_000_000
    for i in range(360):
        ret = float(rng.normal(0, 0.01))
        open_ = price
        close = max(1.0, price * (1 + ret))
        high = max(open_, close) * (1 + abs(float(rng.normal(0, 0.002))))
        low = min(open_, close) * (1 - abs(float(rng.normal(0, 0.002))))
        candles.append(Candle(ts + i * 3_600_000, open_, high, low, close, 8.0))
        price = close
    cfg = BacktestConfig(timeframe="1h", slippage_bps=1, taker_fee=0.0005, leverage=3, margin_pct=0.2, mmr=0.004, funding=False, initial_equity=10_000)
    full = run_backtest(candles, [], EmaCrossSample(), cfg)
    cut = 220
    prefix = run_backtest(candles[:cut], [], EmaCrossSample(), cfg)
    # 最后一根被 eod 改写，比较之前的权益路径。
    for (ts_a, eq_a), (ts_b, eq_b) in zip(prefix.equity_curve[:-1], full.equity_curve[: cut - 1]):
        assert ts_a == ts_b
        assert eq_a == pytest.approx(eq_b, rel=1e-9, abs=1e-6)
    cutoff = candles[cut - 2].ts
    full_trades = [t for t in full.trades if t.exit_ts < cutoff and t.reason != "eod"]
    prefix_trades = [t for t in prefix.trades if t.exit_ts < cutoff and t.reason != "eod"]
    assert [(t.entry_ts, t.exit_ts, round(t.entry, 6), round(t.exit, 6)) for t in prefix_trades] == [
        (t.entry_ts, t.exit_ts, round(t.entry, 6), round(t.exit, 6)) for t in full_trades
    ]


def test_fees_funding_and_liquidation_accounting():
    candles = _flat(30, 100)
    # Crash through the long liquidation on bar 8, after the entry fill on bar 6.
    candles[8] = Candle(candles[8].ts, open=100, high=101, low=50, close=50, volume=10)
    for i in range(9, 30):
        candles[i] = Candle(candles[i].ts, open=200, high=210, low=190, close=200, volume=10)
    cfg = BacktestConfig(
        slippage_bps=0,
        taker_fee=0.001,
        maker_fee=0.0,
        leverage=10,
        margin_pct=0.5,
        mmr=0.0,
        funding=True,
        initial_equity=10_000,
        margin_mode="isolated",
    )
    funding = [FundingPoint(ts=candles[7].ts, rate=0.01)]
    result = run_backtest(candles, funding, OnceLong(5, 20), cfg)
    trade = result.trades[0]
    assert trade.reason == "liquidation"
    assert trade.exit == pytest.approx(90)  # entry 100, lev 10, mmr 0 -> 90. Not the later 200.
    qty, entry = trade.qty, trade.entry
    assert entry == pytest.approx(100)
    open_fee = qty * entry * 0.001
    # liquidation fill has no extra slippage; close fee still charged.
    close_fee = qty * trade.exit * 0.001
    gross = (trade.exit - entry) * qty
    funding_paid = qty * candles[7].open * 0.01
    assert trade.funding == pytest.approx(funding_paid)
    assert trade.fee == pytest.approx(open_fee + close_fee)
    assert trade.net_pnl == pytest.approx(gross - trade.fee - trade.funding)
    assert result.metrics["end_equity"] == pytest.approx(cfg.initial_equity + trade.net_pnl)
    assert result.metrics["liquidations"] == 1
    assert trade.exit < 100


def test_stop_is_hit_before_a_deeper_liquidation():
    candles = _flat(20, 100)
    candles[8] = Candle(candles[8].ts, open=100, high=101, low=70, close=80, volume=4)
    cfg = BacktestConfig(slippage_bps=0, taker_fee=0, leverage=10, margin_pct=0.5, mmr=0.0, funding=False, initial_equity=10_000)

    class Stopped(OnceLong):
        def stop_price(self, side, entry, row):
            return 95.0

    result = run_backtest(candles, [], Stopped(5, 16), cfg)
    assert result.trades[0].reason == "stop"
    assert result.trades[0].exit == pytest.approx(95)


def test_metrics_drawdown_and_sharpe_are_finite():
    candles = []
    price = 100.0
    for i in range(80):
        price *= 1.002
        candles.append(Candle(1_700_000_000_000 + i * 3_600_000, price, price * 1.001, price * 0.999, price, 2))
    result = run_backtest(
        candles,
        [],
        EmaCrossSample(),
        BacktestConfig(timeframe="1h", slippage_bps=1, taker_fee=0.0004, funding=False),
    )
    assert result.metrics["max_drawdown"] >= 0
    assert result.metrics["sharpe"] == result.metrics["sharpe"]
    assert result.metrics["end_equity"] > 0
