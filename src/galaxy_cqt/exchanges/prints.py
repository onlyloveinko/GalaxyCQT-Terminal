"""回补最近的公开逐笔。只保存交易所真正成交过的价和方向。"""

from __future__ import annotations

import json
import time
import urllib.request

from galaxy_cqt.core.models import TradePrint
from galaxy_cqt.exchanges.symbols import OKX_CONTRACT, base_asset, bybit_symbol, okx_swap


def fetch_public_prints(venue: str, symbol: str, pages: int = 40, budget_s: float = 7.0) -> list[TradePrint]:
    if venue == "okx":
        return _okx(symbol, pages, budget_s)
    if venue == "binance":
        return _binance(symbol, budget_s)
    if venue == "bybit":
        return _bybit(symbol, budget_s)
    return []


def _get(url: str) -> dict | list:
    request = urllib.request.Request(url, headers={"User-Agent": "galaxy-cqt/1.1", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=8) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return payload


def _okx(symbol: str, pages: int, budget_s: float) -> list[TradePrint]:
    inst = okx_swap(symbol)
    scale = OKX_CONTRACT.get(base_asset(symbol), 1.0)
    found: list[TradePrint] = []
    after = ""
    deadline = time.monotonic() + budget_s
    for _ in range(max(pages, 1)):
        if time.monotonic() > deadline:
            break
        url = f"https://www.okx.com/api/v5/market/history-trades?instId={inst}&limit=100"
        if after:
            url += f"&after={after}"
        payload = _get(url)
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not rows:
            break
        for row in rows:
            price = float(row.get("px") or 0)
            size = float(row.get("sz") or 0) * scale
            ts = int(float(row.get("ts") or 0))
            if price <= 0 or size <= 0 or ts <= 0:
                continue
            side = "buy" if str(row.get("side")).lower() == "buy" else "sell"
            found.append(TradePrint(symbol, ts, price, size, side))
        after = str(rows[-1].get("tradeId") or "")
        if not after:
            break
    found.sort(key=lambda item: item.ts)
    return found


def _binance(symbol: str, budget_s: float) -> list[TradePrint]:
    del budget_s
    raw = base_asset(symbol) + "USDT"
    payload = _get(f"https://fapi.binance.com/fapi/v1/aggTrades?symbol={raw}&limit=1000")
    if not isinstance(payload, list):
        return []
    found = []
    for row in payload:
        price = float(row.get("p") or 0)
        size = float(row.get("q") or 0)
        ts = int(row.get("T") or 0)
        if price <= 0 or size <= 0 or ts <= 0:
            continue
        side = "sell" if row.get("m") else "buy"
        found.append(TradePrint(symbol, ts, price, size, side))
    found.sort(key=lambda item: item.ts)
    return found


def _bybit(symbol: str, budget_s: float) -> list[TradePrint]:
    if budget_s < 0:
        return []
    raw = bybit_symbol(symbol)
    payload = _get(f"https://api.bybit.com/v5/market/recent-trade?category=linear&symbol={raw}&limit=1000")
    rows = ((payload.get("result") or {}).get("list") if isinstance(payload, dict) else None) or []
    found = []
    for row in rows:
        price = float(row.get("price") or 0)
        size = float(row.get("size") or 0)
        ts = int(row.get("time") or 0)
        if price <= 0 or size <= 0 or ts <= 0:
            continue
        side = "buy" if str(row.get("side")).lower() == "buy" else "sell"
        found.append(TradePrint(symbol, ts, price, size, side))
    found.sort(key=lambda item: item.ts)
    return found
