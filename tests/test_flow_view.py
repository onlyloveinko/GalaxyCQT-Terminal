from galaxy_cqt.ui.viewport import apply_price_window, slice_columns


def test_price_window_zooms_around_the_shifted_center():
    lo, hi, span = apply_price_window(100, 200, zoom=2, offset=10)
    assert span == 100
    assert lo == 135
    assert hi == 185


def test_slice_columns_keeps_the_latest_bars_until_the_user_pans():
    bars = list(range(10))
    assert slice_columns(bars, 4, 0) == [6, 7, 8, 9]
    assert slice_columns(bars, 4, 3) == [3, 4, 5, 6]
    assert slice_columns(bars, 4, 99) == [0, 1, 2, 3]
    assert slice_columns([], 4, 0) == []
