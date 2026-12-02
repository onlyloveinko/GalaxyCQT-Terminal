from galaxy_cqt.core.config import AppConfig
from galaxy_cqt.ui.drawings import clean_book, clean_drawing, fib_prices, ray_end, segment_distance


def test_fib_zero_is_the_second_point():
    levels = dict(fib_prices(110, 100))
    assert levels[0] == 100
    assert levels[1] == 110
    assert abs(levels[0.5] - 105) < 1e-9


def test_ray_reaches_the_right_edge():
    x, y = ray_end(0, 10, 10, 10, right=100, bottom=50)
    assert x == 100
    assert y == 10


def test_segment_distance_is_zero_on_the_line():
    assert segment_distance(5, 5, 0, 0, 10, 10) < 1e-6
    assert segment_distance(0, 5, 0, 0, 10, 0) == 5


def test_clean_drawing_drops_bad_rows():
    assert clean_drawing({"type": "trend", "points": [{"time": 1, "price": 10}]}) is None
    item = clean_drawing(
        {"id": "d1", "type": "hline", "points": [{"time": 5, "price": 100}], "color": "#3DDC97", "text": "x"}
    )
    assert item["type"] == "hline"
    assert item["color"] == "#3DDC97"
    book = clean_book({"BTC/USDT:USDT": [item, {"type": "nope"}], "bad": "x"})
    assert list(book) == ["BTC/USDT:USDT"]
    assert len(book["BTC/USDT:USDT"]) == 1


def test_config_roundtrip_keeps_drawings(tmp_path):
    path = tmp_path / "config.json"
    cfg = AppConfig()
    cfg.drawings = {
        "BTC/USDT:USDT": [
            {"id": "d1", "type": "trend", "points": [{"time": 10, "price": 100}, {"time": 20, "price": 110}], "color": "#D4A017", "text": ""}
        ]
    }
    cfg.save(path)
    loaded = AppConfig.load(path)
    assert loaded.drawings["BTC/USDT:USDT"][0]["points"][1]["price"] == 110
