from __future__ import annotations

import math
from datetime import datetime
from zoneinfo import ZoneInfo

from galaxy_cqt.core.models import now_ms
from galaxy_cqt.exchanges.symbols import display_symbol
from galaxy_cqt.shell.tokens import TOKENS

HK = ZoneInfo("Asia/Hong_Kong")

GREEN = TOKENS.positive
RED = TOKENS.negative
TEXT = TOKENS.text
MUTED = TOKENS.muted


def px(value: float | None) -> str:
    if value is None or not math.isfinite(value) or value == 0:
        return "—"
    av = abs(value)
    if av >= 1000:
        return f"{value:,.1f}"
    if av >= 10:
        return f"{value:,.2f}"
    if av >= 1:
        return f"{value:,.3f}"
    if av >= 0.01:
        return f"{value:,.4f}"
    return f"{value:,.6f}"


def qty(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    av = abs(value)
    if av >= 1000:
        return f"{value:,.2f}"
    if av >= 1:
        return f"{value:,.4f}"
    return f"{value:,.6f}"


def usd(value: float | None, signed: bool = False) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    if signed:
        return f"{value:+,.2f}"
    return f"{value:,.2f}"


def pct(value: float | None, signed: bool = True) -> str:
    """value 是比值，0.012 显示为 +1.20%。"""
    if value is None or not math.isfinite(value):
        return "—"
    shown = value * 100
    if signed:
        return f"{shown:+.2f}%"
    return f"{shown:.2f}%"


def change_pct(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    return f"{value:+.2f}%"


def funding(rate: float | None) -> str:
    if rate is None or not math.isfinite(rate):
        return "—"
    return f"{rate * 100:+.4f}%"


def pnl_color(value: float) -> str:
    if value > 1e-8:
        return GREEN
    if value < -1e-8:
        return RED
    return TEXT


def clock_text(ms: int | None = None) -> str:
    moment = datetime.fromtimestamp((ms or now_ms()) / 1000, tz=HK)
    return moment.strftime("%H:%M:%S")


def date_text(ms: int) -> str:
    moment = datetime.fromtimestamp(ms / 1000, tz=HK)
    return moment.strftime("%m-%d %H:%M")


def countdown(ts: int) -> str:
    if not ts:
        return "--:--:--"
    delta = int(ts - now_ms()) // 1000
    sign = "-" if delta < 0 else ""
    delta = abs(delta)
    hours, rem = divmod(delta, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 99:
        return "--:--:--"
    return f"{sign}{hours:02d}:{minutes:02d}:{seconds:02d}"


def symbol_text(symbol: str) -> str:
    return display_symbol(symbol)


def ratio(value: float) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    return f"{value * 100:.2f}%"
