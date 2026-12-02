"""订单流计算。只使用已经发生的逐笔、盘口快照、强平推送和期权链。

足迹、TPO、量分布不会把后一笔成交写进更早的时间桶。
GEX 是估算：OKX 期权的 BS gamma × 持仓币数 × 现货² × 1%，
并假设做市商是期权空头（看涨为负，看跌为正）。这不是交易所公布的数字。
"""

from __future__ import annotations

import json
import math
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

_HK = ZoneInfo("Asia/Hong_Kong")


@dataclass
class LevelVol:
    price: float
    buy: float = 0.0
    sell: float = 0.0

    @property
    def total(self) -> float:
        return self.buy + self.sell

    @property
    def delta(self) -> float:
        return self.buy - self.sell


@dataclass
class FootprintBar:
    ts: int
    open: float
    high: float
    low: float
    close: float
    cells: list[LevelVol] = field(default_factory=list)

    @property
    def delta(self) -> float:
        return sum(cell.delta for cell in self.cells)

    @property
    def volume(self) -> float:
        return sum(cell.total for cell in self.cells)


@dataclass
class TpoRow:
    price: float
    letters: str

    @property
    def count(self) -> int:
        return len(self.letters)


@dataclass
class TpoProfile:
    rows: list[TpoRow]
    poc: float
    va_low: float
    va_high: float
    brackets: int


@dataclass
class HeatGrid:
    times: list[int]
    prices: list[float]
    values: list[list[float]]
    note: str = ""


@dataclass
class GexStrike:
    strike: float
    call_oi: float
    put_oi: float
    call_gex: float
    put_gex: float

    @property
    def net(self) -> float:
        return self.call_gex + self.put_gex


@dataclass
class GexBook:
    spot: float
    strikes: list[GexStrike]
    net: float
    flip: float | None
    call_wall: float
    put_wall: float
    source: str


def nice_step(raw: float) -> float:
    if raw <= 0:
        return 1.0
    magnitude = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 2.5, 5, 10):
        step = mult * magnitude
        if raw <= step:
            return step
    return 10 * magnitude


def price_step(ref: float) -> float:
    """把价格收成大约 4 个基点宽的档位。"""
    if ref <= 0:
        return 1.0
    return nice_step(ref * 0.0004)


def column_ms(span_ms: int) -> int:
    """按这段逐笔的时长选足迹列宽，短样本也能排出多列。"""
    if span_ms <= 0:
        return 15_000
    target = max(int(span_ms) // 24, 5_000)
    for step in (5_000, 15_000, 30_000, 60_000, 300_000, 900_000, 3_600_000):
        if target <= step:
            return step
    return 3_600_000


def bracket_ms_for(span_ms: int) -> int:
    """逐笔盖满一个交易日时用 30 分钟括号，否则按覆盖长度缩小。"""
    if span_ms >= 26 * 30 * 60_000:
        return 30 * 60_000
    target = max(int(span_ms) // 12, 15_000)
    for step in (15_000, 30_000, 60_000, 300_000, 900_000, 1_800_000):
        if target <= step:
            return step
    return 1_800_000


def fit_step(low: float, high: float, ref: float, rows: int = 24) -> float:
    """按这段价格的实际波动选档位，避免几毛钱的成交被收成几十美元一格。"""
    span = max(float(high) - float(low), 0.0)
    if ref >= 1000:
        floor = 0.1
    elif ref >= 100:
        floor = 0.01
    elif ref >= 1:
        floor = 0.001
    elif ref > 0:
        floor = ref * 1e-4
    else:
        floor = 0.01
    raw = span / max(rows, 1) if span > 0 else floor
    return nice_step(max(raw, floor))


def _bucket(price: float, step: float) -> float:
    if step <= 0:
        return price
    return round(price / step) * step


def footprint_board(trades, columns: int = 12, rows: int = 18) -> tuple[list[FootprintBar], float, int]:
    """多列足迹。一根合计柱不是订单流，跨度够就至少拆成 8 列。"""
    clean = []
    for trade in trades:
        price = float(getattr(trade, "price", 0) or 0)
        size = float(getattr(trade, "size", 0) or 0)
        ts = int(getattr(trade, "ts", 0) or 0)
        if price > 0 and size > 0 and ts > 0:
            clean.append(trade)
    if len(clean) < 2:
        return [], 0.0, 0
    clean.sort(key=lambda item: int(item.ts))
    span = int(clean[-1].ts) - int(clean[0].ts)
    step_ms = column_ms(span)
    if span >= 8_000:
        step_ms = min(step_ms, max(span // 8, 1_000))
    last = float(clean[-1].price)
    prices = [float(item.price) for item in clean]
    step = fit_step(min(prices), max(prices), last, rows=rows)
    bars = build_footprints(clean, step_ms, step, limit=columns)
    return bars, step, step_ms


def build_footprints(trades, tf_ms: int, step: float, limit: int = 14) -> list[FootprintBar]:
    if tf_ms <= 0:
        tf_ms = 60_000
    bars: dict[int, dict] = {}
    for trade in trades:
        price = float(getattr(trade, "price", 0) or 0)
        size = float(getattr(trade, "size", 0) or 0)
        ts = int(getattr(trade, "ts", 0) or 0)
        if price <= 0 or size <= 0 or ts <= 0:
            continue
        bar_ts = (ts // tf_ms) * tf_ms
        slot = bars.get(bar_ts)
        if slot is None:
            slot = {"o": price, "h": price, "l": price, "c": price, "cells": {}}
            bars[bar_ts] = slot
        else:
            slot["h"] = max(slot["h"], price)
            slot["l"] = min(slot["l"], price)
            slot["c"] = price
        cell = slot["cells"].setdefault(_bucket(price, step), [0.0, 0.0])
        if getattr(trade, "side", "buy") == "buy":
            cell[0] += size
        else:
            cell[1] += size
    ordered = sorted(bars)[-limit:]
    result = []
    for ts in ordered:
        slot = bars[ts]
        cells = [LevelVol(price, buy, sell) for price, (buy, sell) in sorted(slot["cells"].items())]
        result.append(FootprintBar(ts, slot["o"], slot["h"], slot["l"], slot["c"], cells))
    return result


def volume_profile(trades, step: float) -> list[LevelVol]:
    cells: dict[float, list[float]] = {}
    for trade in trades:
        price = float(getattr(trade, "price", 0) or 0)
        size = float(getattr(trade, "size", 0) or 0)
        if price <= 0 or size <= 0:
            continue
        cell = cells.setdefault(_bucket(price, step), [0.0, 0.0])
        if getattr(trade, "side", "buy") == "buy":
            cell[0] += size
        else:
            cell[1] += size
    return [LevelVol(price, buy, sell) for price, (buy, sell) in sorted(cells.items())]


def value_area(levels: list[LevelVol], fraction: float = 0.70) -> tuple[float, float, float]:
    """从成交最密的价格向两侧扩展，直到覆盖指定比例。返回 POC、下沿、上沿。"""
    ordered = [level for level in levels if level.total > 0]
    if not ordered:
        return 0.0, 0.0, 0.0
    ordered.sort(key=lambda level: level.price)
    poc_i = max(range(len(ordered)), key=lambda i: ordered[i].total)
    total = sum(level.total for level in ordered)
    target = total * fraction
    acc = ordered[poc_i].total
    lo = hi = poc_i
    while acc < target - 1e-12 and (lo > 0 or hi < len(ordered) - 1):
        left = ordered[lo - 1].total if lo > 0 else -1.0
        right = ordered[hi + 1].total if hi < len(ordered) - 1 else -1.0
        if right >= left:
            hi += 1
            acc += ordered[hi].total
        else:
            lo -= 1
            acc += ordered[lo].total
    return ordered[poc_i].price, ordered[lo].price, ordered[hi].price


def tpo_profile(trades, step: float, bracket_ms: int = 30 * 60_000, limit: int = 26) -> TpoProfile:
    seen: dict[int, set[float]] = {}
    for trade in trades:
        price = float(getattr(trade, "price", 0) or 0)
        ts = int(getattr(trade, "ts", 0) or 0)
        if price <= 0 or ts <= 0:
            continue
        bracket = (ts // bracket_ms) * bracket_ms
        seen.setdefault(bracket, set()).add(_bucket(price, step))
    brackets = sorted(seen)[-limit:]
    letters: dict[float, str] = {}
    for index, bracket in enumerate(brackets):
        letter = chr(ord("A") + (index % 26))
        for price in seen[bracket]:
            letters[price] = letters.get(price, "") + letter
    rows = [TpoRow(price, letters[price]) for price in sorted(letters)]
    if not rows:
        return TpoProfile([], 0.0, 0.0, 0.0, 0)
    levels = [LevelVol(row.price, buy=float(row.count)) for row in rows]
    poc, va_low, va_high = value_area(levels, 0.70)
    return TpoProfile(rows, poc, va_low, va_high, len(brackets))


def volume_by_hour(trades) -> list[tuple[int, float, float]]:
    buckets = {hour: [0.0, 0.0] for hour in range(24)}
    for trade in trades:
        price = float(getattr(trade, "price", 0) or 0)
        size = float(getattr(trade, "size", 0) or 0)
        ts = int(getattr(trade, "ts", 0) or 0)
        if price <= 0 or size <= 0 or ts <= 0:
            continue
        hour = datetime.fromtimestamp(ts / 1000, tz=_HK).hour
        notion = price * size
        if getattr(trade, "side", "buy") == "buy":
            buckets[hour][0] += notion
        else:
            buckets[hour][1] += notion
    return [(hour, buckets[hour][0], buckets[hour][1]) for hour in range(24)]


def session_volume(trades) -> list[tuple[str, float, float]]:
    """香港时间：亚盘 08–16，欧盘 16–24，美盘 00–08。"""
    names = (("亚盘", 8, 16), ("欧盘", 16, 24), ("美盘", 0, 8))
    totals = {name: [0.0, 0.0] for name, _lo, _hi in names}
    for trade in trades:
        price = float(getattr(trade, "price", 0) or 0)
        size = float(getattr(trade, "size", 0) or 0)
        ts = int(getattr(trade, "ts", 0) or 0)
        if price <= 0 or size <= 0 or ts <= 0:
            continue
        hour = datetime.fromtimestamp(ts / 1000, tz=_HK).hour
        notion = price * size
        side = 0 if getattr(trade, "side", "buy") == "buy" else 1
        for name, lo, hi in names:
            if lo <= hour < hi:
                totals[name][side] += notion
    return [(name, totals[name][0], totals[name][1]) for name, _lo, _hi in names]


def book_heatmap(books, step: float = 0, columns: int = 48, rows: int = 40) -> HeatGrid:
    if not books:
        return HeatGrid([], [], [])
    chosen = list(books)[-columns:]
    seen = [price for book in chosen for price, _size in list(book.bids) + list(book.asks)]
    if not seen:
        return HeatGrid([], [], [])
    if step <= 0:
        step = fit_step(min(seen), max(seen), seen[-1], rows=max(rows - 2, 8))
    mid = (min(seen) + max(seen)) / 2
    half = rows // 2
    prices = [mid + (i - half) * step for i in range(rows)]
    low = prices[0] - step / 2
    grid = []
    times = []
    for book in chosen:
        times.append(int(getattr(book, "ts", 0) or 0))
        column = [0.0] * rows
        for price, size in list(book.bids) + list(book.asks):
            index = int((price - low) / step)
            if 0 <= index < rows:
                column[index] += size
        grid.append(column)
    return HeatGrid(times, prices, grid, "盘口挂单量，每列一张快照")


def liq_heatmap(liqs, step: float = 0, bin_ms: int = 60_000, columns: int = 40, rows: int = 36) -> HeatGrid:
    prints = [item for item in liqs if getattr(item, "price", 0) and getattr(item, "size", 0)]
    if not prints:
        return HeatGrid([], [], [], "还没有强平推送")
    last_ts = max(int(item.ts) for item in prints)
    start = last_ts - columns * bin_ms
    window = [item for item in prints if int(item.ts) >= start]
    if not window:
        return HeatGrid([], [], [], "还没有强平推送")
    prices_seen = [item.price for item in window]
    if step <= 0:
        step = fit_step(min(prices_seen), max(prices_seen), window[-1].price, rows=max(rows - 2, 8))
    mid = (min(prices_seen) + max(prices_seen)) / 2
    half = rows // 2
    prices = [mid + (i - half) * step for i in range(rows)]
    low = prices[0] - step / 2
    times = [start + i * bin_ms for i in range(columns)]
    # 正数是空头强平（买入），负数是多头强平（卖出）。
    grid = [[0.0] * rows for _ in range(columns)]
    for item in window:
        col = int((int(item.ts) - start) / bin_ms)
        row = int((item.price - low) / step)
        if not (0 <= col < columns and 0 <= row < rows):
            continue
        signed = item.size if item.side == "buy" else -item.size
        grid[col][row] += signed
    return HeatGrid(times, prices, grid, "红为多头强平，绿为空头强平")


def depth_bands(book, last: float, pcts: tuple[float, ...] = (0.0002, 0.0005, 0.001, 0.002)) -> list[tuple[float, float, float, float]]:
    if book is None or last <= 0:
        return []
    rows = []
    for pct in pcts:
        bid = sum(size for price, size in book.bids if price >= last * (1 - pct))
        ask = sum(size for price, size in book.asks if price <= last * (1 + pct))
        imbalance = (bid - ask) / (bid + ask) if bid + ask else 0.0
        rows.append((pct, bid, ask, imbalance))
    return rows


def cumulative_depth(book) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    if book is None:
        return [], []
    bids = []
    acc = 0.0
    for price, size in sorted(book.bids, key=lambda item: -item[0]):
        acc += size
        bids.append((price, acc))
    asks = []
    acc = 0.0
    for price, size in sorted(book.asks, key=lambda item: item[0]):
        acc += size
        asks.append((price, acc))
    return bids, asks


def gex_book(spot: float, quotes: list[dict], source: str) -> GexBook:
    """quotes: strike, call(bool), gamma, oi_coin。做市商空头。"""
    by_strike: dict[float, GexStrike] = {}
    for quote in quotes:
        strike = float(quote.get("strike") or 0)
        gamma = float(quote.get("gamma") or 0)
        oi = float(quote.get("oi_coin") or 0)
        if strike <= 0 or oi <= 0 or gamma == 0 or spot <= 0:
            continue
        dollar = gamma * oi * spot * spot * 0.01
        row = by_strike.get(strike)
        if row is None:
            row = GexStrike(strike, 0.0, 0.0, 0.0, 0.0)
            by_strike[strike] = row
        if quote.get("call"):
            row.call_oi += oi
            row.call_gex += -dollar
        else:
            row.put_oi += oi
            row.put_gex += dollar
    strikes = [by_strike[key] for key in sorted(by_strike)]
    net = sum(row.net for row in strikes)
    flip = None
    if strikes:
        acc = 0.0
        prev = None
        for row in strikes:
            nxt = acc + row.net
            if prev is not None and acc == 0:
                flip = row.strike
                break
            if prev is not None and ((acc < 0 <= nxt) or (acc > 0 >= nxt)):
                span = nxt - acc
                weight = 0 if span == 0 else abs(acc) / abs(span)
                flip = prev + (row.strike - prev) * weight
                break
            prev = row.strike
            acc = nxt
    call_wall = max(strikes, key=lambda row: row.call_oi).strike if any(row.call_oi > 0 for row in strikes) else 0.0
    put_wall = max(strikes, key=lambda row: row.put_oi).strike if any(row.put_oi > 0 for row in strikes) else 0.0
    return GexBook(spot, strikes, net, flip, call_wall, put_wall, source)


def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "galaxy-cqt/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def _parse_okx_option(inst_id: str) -> tuple[float, bool] | None:
    parts = inst_id.split("-")
    if len(parts) < 5 or parts[-1] not in ("C", "P"):
        return None
    try:
        strike = float(parts[-2])
    except ValueError:
        return None
    return strike, parts[-1] == "C"


def fetch_okx_gex(base: str, spot: float) -> GexBook:
    uly = f"{base.upper()}-USD"
    summary = _get_json(f"https://www.okx.com/api/v5/public/opt-summary?uly={uly}")
    oi = _get_json(f"https://www.okx.com/api/v5/public/open-interest?instType=OPTION&uly={uly}")
    if summary.get("code") not in (None, "0") or oi.get("code") not in (None, "0"):
        raise RuntimeError(summary.get("msg") or oi.get("msg") or "OKX 期权接口失败")
    oi_coin = {}
    for row in oi.get("data") or []:
        inst = row.get("instId") or ""
        try:
            oi_coin[inst] = float(row.get("oiCcy") or 0)
        except (TypeError, ValueError):
            continue
    quotes = []
    for row in summary.get("data") or []:
        inst = row.get("instId") or ""
        if "_UM" in inst:
            continue
        parsed = _parse_okx_option(inst)
        coin = oi_coin.get(inst, 0.0)
        if parsed is None or coin <= 0:
            continue
        try:
            gamma = float(row.get("gammaBS") or row.get("gamma") or 0)
        except (TypeError, ValueError):
            gamma = 0.0
        strike, call = parsed
        quotes.append({"strike": strike, "call": call, "gamma": gamma, "oi_coin": coin})
    if not quotes:
        raise RuntimeError(f"{base.upper()} 没有可计算的 OKX 期权持仓")
    return gex_book(spot, quotes, "OKX 期权")
