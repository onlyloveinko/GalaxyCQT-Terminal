from galaxy_cqt.core.models import Book, TradePrint
from galaxy_cqt.core.orderflow import (
    book_heatmap,
    bracket_ms_for,
    build_footprints,
    column_ms,
    fit_step,
    footprint_board,
    gex_book,
    price_step,
    tpo_profile,
    value_area,
    volume_by_hour,
    volume_profile,
    LevelVol,
)


def _trade(ts, price, size, side):
    return TradePrint("BTC/USDT:USDT", ts, price, size, side)


def test_footprint_does_not_leak_into_earlier_bar():
    trades = [
        _trade(1_000, 100, 2, "buy"),
        _trade(70_000, 110, 3, "sell"),
    ]
    bars = build_footprints(trades, 60_000, step=1)
    assert [bar.ts for bar in bars] == [0, 60_000]
    assert bars[0].cells[0].buy == 2
    assert bars[0].cells[0].sell == 0
    assert bars[1].delta == -3
    assert bars[0].close == 100
    assert bars[1].close == 110


def test_value_area_expands_from_poc():
    levels = [LevelVol(100, 1, 0), LevelVol(101, 10, 0), LevelVol(102, 1, 0), LevelVol(103, 1, 0)]
    poc, lo, hi = value_area(levels, 0.70)
    assert poc == 101
    assert lo == 101
    assert hi == 101
    _poc, lo2, hi2 = value_area(levels, 0.95)
    assert lo2 <= 101 <= hi2
    assert hi2 > lo2


def test_volume_profile_splits_side():
    trades = [_trade(1, 100.2, 1, "buy"), _trade(2, 100.2, 2, "sell")]
    levels = volume_profile(trades, price_step(100))
    assert len(levels) == 1
    assert levels[0].buy == 1
    assert levels[0].sell == 2


def test_tpo_letters_follow_bracket_order():
    start = 1_700_000_000_000
    trades = [
        _trade(start, 100, 1, "buy"),
        _trade(start + 30 * 60_000, 100, 1, "sell"),
        _trade(start + 30 * 60_000 + 1, 110, 1, "buy"),
    ]
    profile = tpo_profile(trades, step=10, bracket_ms=30 * 60_000)
    by_price = {row.price: row.letters for row in profile.rows}
    assert by_price[100] == "AB"
    assert by_price[110] == "B"
    assert profile.poc == 100
    assert profile.brackets == 2


def test_hour_bucket_uses_hong_kong():
    # 2026-01-01 00:30 UTC = 08:30 HKT
    ts = 1767227400 * 1000
    rows = volume_by_hour([_trade(ts, 10, 2, "buy")])
    assert rows[8][1] == 20
    assert sum(buy + sell for _h, buy, sell in rows) == 20


def test_fit_step_follows_the_range_not_a_wide_default():
    wide = price_step(60_000)
    tight = fit_step(60_078.2, 60_078.8, 60_078, rows=16)
    assert wide >= 10
    assert tight <= 1


def test_book_heatmap_fills_rows_inside_the_visible_book():
    book = Book(
        "BTC/USDT:USDT",
        bids=[(100 - i * 0.5, 1 + i) for i in range(10)],
        asks=[(100.5 + i * 0.5, 2 + i) for i in range(10)],
        ts=1,
    )
    grid = book_heatmap([book, book], rows=12)
    used = [index for index, value in enumerate(grid.values[-1]) if value > 0]
    assert len(used) >= 6


def test_gex_dealer_short_sign_and_flip():
    book = gex_book(
        100,
        [
            {"strike": 90, "call": False, "gamma": 0.02, "oi_coin": 1},
            {"strike": 110, "call": True, "gamma": 0.02, "oi_coin": 1},
        ],
        "fixture",
    )
    assert book.strikes[0].put_gex > 0
    assert book.strikes[1].call_gex < 0
    assert book.put_wall == 90
    assert book.call_wall == 110
    assert book.flip is not None
    assert 90 < book.flip <= 110


def test_footprint_board_splits_a_span_into_many_columns():
    trades = [_trade(1_000 + index * 8_000, 100 + (index % 5) * 0.1, 0.2, "buy" if index % 2 == 0 else "sell") for index in range(16)]
    bars, step, step_ms = footprint_board(trades, columns=12)
    assert step > 0
    assert step_ms > 0
    assert len(bars) >= 8


def test_column_and_bracket_follow_the_print_span():
    assert column_ms(20_000) == 5_000
    assert column_ms(10 * 60_000) == 30_000
    assert bracket_ms_for(26 * 30 * 60_000) == 30 * 60_000
    assert bracket_ms_for(60_000) == 15_000
