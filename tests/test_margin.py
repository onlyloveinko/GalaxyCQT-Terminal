import math

import pytest

from wuyin_desk.core.margin import cross_liq, isolated_liq, margin_ratio, upl


def test_upl_signs():
    assert upl("long", 100, 2, 110) == 20
    assert upl("short", 100, 2, 110) == -20
    assert upl("long", 100, 2, 90) == -20


def test_isolated_matches_closed_form():
    long_px = isolated_liq("long", 100, 10, 100, 0.005)
    short_px = isolated_liq("short", 100, 10, 100, 0.005)
    assert long_px == pytest.approx(100 * (1 - 0.1) / (1 - 0.005))
    assert short_px == pytest.approx(100 * (1 + 0.1) / (1 + 0.005))
    assert long_px < 100 < short_px


def test_cross_equals_isolated_when_wallet_is_the_margin():
    isolated = isolated_liq("long", 100, 10, 100, 0.005)
    cross = cross_liq("long", 100, 10, 0.005, wallet=100)
    assert cross == isolated


def test_extra_wallet_pushes_long_liquidation_toward_zero():
    thin = cross_liq("long", 100, 10, 0.004, wallet=100)
    thick = cross_liq("long", 100, 10, 0.004, wallet=1000)
    assert thick < thin
    assert thick == 0


def test_margin_ratio_blows_up_when_equity_is_gone():
    assert margin_ratio(10, 100) == 0.1
    assert math.isinf(margin_ratio(10, 0))
