from __future__ import annotations

import csv
from pathlib import Path

from wuyin_desk.core.models import Candle, FundingPoint
from wuyin_desk.exchanges.symbols import base_asset, display_symbol
from wuyin_desk.paths import sample_dir


def load_candles_csv(path: Path) -> list[Candle]:
    candles: list[Candle] = []
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            candles.append(
                Candle(
                    ts=int(float(row["ts"])),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row["volume"]),
                    closed=True,
                )
            )
    candles.sort(key=lambda c: c.ts)
    return candles


def load_funding_csv(path: Path) -> list[FundingPoint]:
    points: list[FundingPoint] = []
    if not path.exists():
        return points
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            points.append(FundingPoint(ts=int(float(row["ts"])), rate=float(row["rate"])))
    points.sort(key=lambda p: p.ts)
    return points


def bundled_sample(symbol: str, timeframe: str) -> tuple[list[Candle], list[FundingPoint]] | None:
    """内置 OKX 公共历史。目前提供 BTC/ETH 的 15m 与 1h。"""
    name = display_symbol(symbol)
    if base_asset(symbol) not in ("BTC", "ETH"):
        return None
    if timeframe not in ("15m", "1h"):
        return None
    candle_path = sample_dir() / f"{name}_{timeframe}.csv"
    if not candle_path.exists():
        return None
    funding_path = sample_dir() / f"{name}_funding.csv"
    return load_candles_csv(candle_path), load_funding_csv(funding_path)
