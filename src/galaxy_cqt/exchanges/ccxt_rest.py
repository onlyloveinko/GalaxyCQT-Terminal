"""CCXT REST：行情历史、资金费、市场精度，以及实盘下单用的同一客户端。"""

from __future__ import annotations

import ccxt

from galaxy_cqt.core.models import Candle, FundingPoint
from galaxy_cqt.exchanges.symbols import OKX_CONTRACT, VENUES, base_asset


class CcxtRest:
    def __init__(self, venue: str, credentials: dict | None = None, sandbox: bool = False):
        spec = VENUES[venue]
        self.venue = venue
        self.spec = spec
        klass = getattr(ccxt, spec["ccxt"])
        creds = credentials or {}
        config: dict = {
            "enableRateLimit": True,
            "timeout": 20_000,
            "options": dict(spec.get("options") or {}),
        }
        if creds.get("key") and creds.get("secret"):
            config["apiKey"] = creds["key"]
            config["secret"] = creds["secret"]
            if creds.get("password"):
                config["password"] = creds["password"]
        self.ex = klass(config)
        self.sandbox = sandbox
        if sandbox and spec.get("sandbox"):
            self.ex.set_sandbox_mode(True)
        self._markets = False

    def load_markets(self) -> None:
        if not self._markets:
            self.ex.load_markets()
            self._markets = True

    def market(self, symbol: str) -> dict:
        self.load_markets()
        return self.ex.market(symbol)

    def contract_size(self, symbol: str) -> float:
        try:
            size = float(self.market(symbol).get("contractSize") or 0)
            if size > 0:
                return size
        except Exception:
            pass
        if self.venue == "okx":
            return OKX_CONTRACT.get(base_asset(symbol), 1.0)
        return 1.0

    def contract_sizes(self, symbols: list[str]) -> dict[str, float]:
        out: dict[str, float] = {}
        for symbol in symbols:
            out[symbol] = self.contract_size(symbol)
        return out

    def fetch_ohlcv(self, symbol: str, timeframe: str, limit: int = 500) -> list[Candle]:
        rows = self.ex.fetch_ohlcv(symbol, timeframe, limit=limit)
        candles = [
            Candle(ts=int(r[0]), open=float(r[1]), high=float(r[2]), low=float(r[3]), close=float(r[4]), volume=float(r[5] or 0))
            for r in rows
        ]
        candles.sort(key=lambda c: c.ts)
        if candles:
            candles[-1].closed = False
        return candles

    def fetch_ohlcv_history(self, symbol: str, timeframe: str, bars: int = 1500) -> list[Candle]:
        """向后翻页。CCXT 的 since 在各所含义不完全一样，这里用返回批次的最早时间往回走。"""
        collected: dict[int, Candle] = {}
        since = None
        pages = 0
        while len(collected) < bars and pages < 20:
            params_limit = min(500, bars)
            rows = self.ex.fetch_ohlcv(symbol, timeframe, since=since, limit=params_limit)
            pages += 1
            if not rows:
                break
            for r in rows:
                collected[int(r[0])] = Candle(
                    ts=int(r[0]),
                    open=float(r[1]),
                    high=float(r[2]),
                    low=float(r[3]),
                    close=float(r[4]),
                    volume=float(r[5] or 0),
                )
            earliest = min(int(r[0]) for r in rows)
            # 下一次要更早的数据。若交易所把 since 解释成起点，则改为 None 并停止，避免死循环。
            if since == earliest:
                break
            nxt = earliest - 1
            if since is not None and nxt >= since:
                break
            since = nxt
            if len(rows) < 2:
                break
        ordered = [collected[k] for k in sorted(collected)]
        if len(ordered) > bars:
            ordered = ordered[-bars:]
        if ordered:
            ordered[-1].closed = False
        return ordered

    def fetch_funding_rate(self, symbol: str) -> dict:
        if not self.ex.has.get("fetchFundingRate"):
            return {}
        row = self.ex.fetch_funding_rate(symbol)
        return row or {}

    def fetch_funding_history(self, symbol: str, limit: int = 400) -> list[FundingPoint]:
        if not self.ex.has.get("fetchFundingRateHistory"):
            return []
        rows = self.ex.fetch_funding_rate_history(symbol, limit=limit)
        points = []
        for row in rows or []:
            ts = row.get("timestamp")
            rate = row.get("fundingRate")
            if ts is None or rate is None:
                continue
            points.append(FundingPoint(ts=int(ts), rate=float(rate)))
        points.sort(key=lambda p: p.ts)
        return points

    def fetch_balance_usdt(self) -> float:
        bal = self.ex.fetch_balance()
        usdt = bal.get("USDT") or {}
        total = usdt.get("total")
        if total is None:
            total = usdt.get("free") or 0
        return float(total or 0)

    def fetch_positions(self, symbols: list[str] | None = None) -> list[dict]:
        if symbols and self.ex.has.get("fetchPositions"):
            try:
                return self.ex.fetch_positions(symbols)
            except Exception:
                return self.ex.fetch_positions()
        return self.ex.fetch_positions()

    def fetch_open_orders(self, symbol: str | None = None) -> list[dict]:
        return self.ex.fetch_open_orders(symbol)

    def fetch_my_trades(self, symbol: str, limit: int = 50) -> list[dict]:
        if not self.ex.has.get("fetchMyTrades"):
            return []
        return self.ex.fetch_my_trades(symbol, limit=limit)

    def set_leverage(self, symbol: str, leverage: float) -> None:
        self.ex.set_leverage(leverage, symbol)

    def set_margin_mode(self, symbol: str, mode: str) -> None:
        self.ex.set_margin_mode(mode, symbol)

    def create_order(self, symbol: str, type_: str, side: str, amount: float, price, params: dict) -> dict:
        return self.ex.create_order(symbol, type_, side, amount, price, params)

    def cancel_order(self, order_id: str, symbol: str) -> dict:
        return self.ex.cancel_order(order_id, symbol)

    def close(self) -> None:
        close = getattr(self.ex, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
