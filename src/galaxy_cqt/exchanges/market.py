"""实时行情。

默认走交易所公共 WebSocket（标记价、指数、资金费、盘口、成交、K 线）。
GALAXY_CQT_FEED=pro 时改用 ccxt.pro；auto 模式下若原生平断，再尝试 ccxt.pro。
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from typing import Callable

from galaxy_cqt.core.models import Book, Candle, LiqPrint, Ticker, TradePrint, now_ms
from galaxy_cqt.exchanges.symbols import (
    OKX_CONTRACT,
    TIMEFRAMES,
    VENUES,
    base_asset,
    binance_stream_symbol,
    bybit_symbol,
    display_symbol,
    from_binance,
    from_bybit,
    from_okx,
    okx_index,
    okx_swap,
)

EventCallback = Callable[[str, object], None]

_BINANCE_TF = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"}
_BYBIT_TF = {"1m": "1", "5m": "5", "15m": "15", "1h": "60", "4h": "240", "1d": "D"}
_OKX_TF = {"1m": "candle1m", "5m": "candle5m", "15m": "candle15m", "1h": "candle1H", "4h": "candle4H", "1d": "candle1D"}


def _num(value, default=0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


class MarketFeed:
    def __init__(self, on_event: EventCallback):
        self.on_event = on_event
        self.contract_sizes: dict[str, float] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._cfg: dict = {}
        self._tickers: dict[str, Ticker] = {}
        self._books: dict[str, dict] = {}
        self._book_emit_ms: dict[str, int] = {}
        self._seen = False

    def start(self, venue: str, symbols: list[str], active: str, timeframe: str, contract_sizes: dict[str, float] | None = None) -> None:
        self.stop()
        self._stop = threading.Event()
        self._seen = False
        self._tickers = {}
        self._books = {}
        self._book_emit_ms = {}
        self.contract_sizes = dict(contract_sizes or {})
        if timeframe not in TIMEFRAMES:
            timeframe = "15m"
        self._cfg = {
            "venue": venue,
            "symbols": list(dict.fromkeys(symbols)),
            "active": active,
            "timeframe": timeframe,
        }
        self._thread = threading.Thread(target=self._run, name="galaxy-cqt-md", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(lambda: None)
        thread = self._thread
        if thread and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=2)
        self._thread = None

    def _emit(self, kind: str, payload) -> None:
        try:
            self.on_event(kind, payload)
        except Exception:
            pass

    def _run(self) -> None:
        try:
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_until_complete(self._main())
        except Exception as exc:
            self._emit("log", ("warning", f"行情线程退出：{exc}"))
        finally:
            loop = self._loop
            self._loop = None
            if loop is not None:
                loop.close()

    async def _main(self) -> None:
        prefer = os.environ.get("GALAXY_CQT_FEED", "auto")
        native_error = ""
        if prefer != "pro":
            try:
                await self._run_native()
                return
            except Exception as exc:
                native_error = str(exc)
                if self._stop.is_set():
                    return
                self._emit("log", ("warning", f"交易所 WebSocket 中断：{exc}"))
        if prefer == "native":
            self._emit("status", "已断开")
            return
        try:
            self._emit("log", ("info", "改用 ccxt.pro"))
            await self._run_pro()
        except Exception as exc:
            self._emit("status", "已断开")
            self._emit("log", ("warning", f"ccxt.pro 不可用：{exc}；原生平：{native_error or '无'}"))

    def _size(self, symbol: str, contracts: float) -> float:
        if self._cfg.get("venue") != "okx":
            return contracts
        size = self.contract_sizes.get(symbol)
        if not size:
            size = OKX_CONTRACT.get(base_asset(symbol), 1.0)
        return contracts * size

    def _touch(self, symbol: str, **fields) -> None:
        ticker = self._tickers.get(symbol) or Ticker(symbol=symbol)
        for key, value in fields.items():
            if value is None:
                continue
            setattr(ticker, key, value)
        ticker.ts = now_ms()
        self._tickers[symbol] = ticker
        if not self._seen and (ticker.last or ticker.mark):
            self._seen = True
            self._emit("status", "已连接")
        self._emit("ticker", ticker)

    async def _run_native(self) -> None:
        venue = self._cfg["venue"]
        self._emit("status", "连接中")
        self._emit("log", ("info", f"连接 {VENUES[venue]['label']} 公共行情"))
        if venue == "binance":
            await self._binance()
        elif venue == "bybit":
            await self._bybit()
        elif venue == "okx":
            await self._okx()
        else:
            raise RuntimeError(f"未知交易所 {venue}")

    async def _binance(self) -> None:
        import websockets

        symbols = self._cfg["symbols"]
        active = self._cfg["active"]
        tf = _BINANCE_TF[self._cfg["timeframe"]]
        streams = []
        for symbol in symbols:
            raw = binance_stream_symbol(symbol)
            streams.append(f"{raw}@miniTicker")
            streams.append(f"{raw}@markPrice@1s")
        active_raw = binance_stream_symbol(active)
        streams.append(f"{active_raw}@depth20@100ms")
        streams.append(f"{active_raw}@aggTrade")
        streams.append(f"{active_raw}@forceOrder")
        streams.append(f"{active_raw}@kline_{tf}")
        url = "wss://fstream.binance.com/stream?streams=" + "/".join(dict.fromkeys(streams))
        async with websockets.connect(url, ping_interval=20, ping_timeout=20, max_size=2**22) as ws:
            while not self._stop.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                except asyncio.TimeoutError:
                    continue
                msg = json.loads(raw)
                data = msg.get("data") or msg
                event = data.get("e")
                if event == "24hrMiniTicker":
                    symbol = from_binance(data["s"])
                    last = _num(data.get("c"))
                    open_ = _num(data.get("o"))
                    change = ((last - open_) / open_ * 100) if open_ else 0.0
                    self._touch(symbol, last=last, open_24h=open_, change_pct=change, high_24h=_num(data.get("h")), low_24h=_num(data.get("l")), quote_volume=_num(data.get("q")))
                elif event == "markPriceUpdate":
                    symbol = from_binance(data["s"])
                    self._touch(
                        symbol,
                        mark=_num(data.get("p")),
                        index=_num(data.get("i")),
                        funding_rate=_num(data.get("r")),
                        next_funding_ts=int(_num(data.get("T"))),
                    )
                elif event == "depthUpdate":
                    symbol = from_binance(data.get("s") or active_raw.upper())
                    bids = [(_num(p), _num(q)) for p, q in data.get("b") or [] if _num(q) > 0]
                    asks = [(_num(p), _num(q)) for p, q in data.get("a") or [] if _num(q) > 0]
                    self._emit("book", Book(symbol=symbol, bids=bids[:20], asks=asks[:20], ts=now_ms()))
                elif event == "forceOrder":
                    order = data.get("o") or {}
                    symbol = from_binance(order.get("s") or active_raw.upper())
                    side = "sell" if str(order.get("S")).upper() == "SELL" else "buy"
                    self._emit(
                        "liq",
                        LiqPrint(
                            symbol=symbol,
                            ts=int(_num(order.get("T"))),
                            price=_num(order.get("ap") or order.get("p")),
                            size=_num(order.get("q")),
                            side=side,
                        ),
                    )
                elif event == "aggTrade":
                    symbol = from_binance(data["s"])
                    price = _num(data.get("p"))
                    self._emit(
                        "trade",
                        TradePrint(symbol=symbol, ts=int(_num(data.get("T"))), price=price, size=_num(data.get("q")), side="sell" if data.get("m") else "buy"),
                    )
                    self._touch(symbol, last=price)
                elif event == "kline":
                    k = data.get("k") or {}
                    symbol = from_binance(k.get("s") or data.get("s"))
                    self._emit(
                        "candle",
                        Candle(
                            ts=int(_num(k.get("t"))),
                            open=_num(k.get("o")),
                            high=_num(k.get("h")),
                            low=_num(k.get("l")),
                            close=_num(k.get("c")),
                            volume=_num(k.get("v")),
                            closed=bool(k.get("x")),
                        ),
                    )

    async def _bybit(self) -> None:
        import websockets

        symbols = self._cfg["symbols"]
        active = self._cfg["active"]
        interval = _BYBIT_TF[self._cfg["timeframe"]]
        args = [f"tickers.{bybit_symbol(s)}" for s in symbols]
        active_raw = bybit_symbol(active)
        args += [
            f"orderbook.50.{active_raw}",
            f"publicTrade.{active_raw}",
            f"allLiquidation.{active_raw}",
            f"kline.{interval}.{active_raw}",
        ]
        url = "wss://stream.bybit.com/v5/public/linear"

        async with websockets.connect(url, ping_interval=None, max_size=2**22) as ws:
            await ws.send(json.dumps({"op": "subscribe", "args": args}))

            async def heartbeat():
                while not self._stop.is_set():
                    await asyncio.sleep(20)
                    try:
                        await ws.send(json.dumps({"op": "ping"}))
                    except Exception:
                        return

            task = asyncio.create_task(heartbeat())
            try:
                while not self._stop.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    except asyncio.TimeoutError:
                        continue
                    msg = json.loads(raw)
                    topic = msg.get("topic") or ""
                    data = msg.get("data")
                    if topic.startswith("tickers.") and isinstance(data, dict):
                        symbol = from_bybit(data.get("symbol") or topic.split(".")[-1])
                        fields = {}
                        if "lastPrice" in data:
                            fields["last"] = _num(data.get("lastPrice"))
                        if "markPrice" in data:
                            fields["mark"] = _num(data.get("markPrice"))
                        if "indexPrice" in data:
                            fields["index"] = _num(data.get("indexPrice"))
                        if "fundingRate" in data:
                            fields["funding_rate"] = _num(data.get("fundingRate"))
                        if "nextFundingTime" in data:
                            fields["next_funding_ts"] = int(_num(data.get("nextFundingTime")))
                        if "price24hPcnt" in data:
                            fields["change_pct"] = _num(data.get("price24hPcnt")) * 100
                        if "bid1Price" in data:
                            fields["bid"] = _num(data.get("bid1Price"))
                        if "ask1Price" in data:
                            fields["ask"] = _num(data.get("ask1Price"))
                        if "highPrice24h" in data:
                            fields["high_24h"] = _num(data.get("highPrice24h"))
                        if "lowPrice24h" in data:
                            fields["low_24h"] = _num(data.get("lowPrice24h"))
                        self._touch(symbol, **fields)
                    elif topic.startswith("orderbook.") and isinstance(data, dict):
                        symbol = from_bybit(data.get("s") or active_raw)
                        state = self._books.setdefault(symbol, {"bids": {}, "asks": {}})
                        if msg.get("type") == "snapshot":
                            state["bids"] = {}
                            state["asks"] = {}
                        for price, size in data.get("b") or []:
                            px, sz = _num(price), _num(size)
                            if sz <= 0:
                                state["bids"].pop(px, None)
                            else:
                                state["bids"][px] = sz
                        for price, size in data.get("a") or []:
                            px, sz = _num(price), _num(size)
                            if sz <= 0:
                                state["asks"].pop(px, None)
                            else:
                                state["asks"][px] = sz
                        bids = sorted(state["bids"].items(), key=lambda x: -x[0])[:20]
                        asks = sorted(state["asks"].items(), key=lambda x: x[0])[:20]
                        self._emit("book", Book(symbol=symbol, bids=bids, asks=asks, ts=now_ms()))
                    elif topic.startswith("allLiquidation.") and isinstance(data, list):
                        for row in data[-8:]:
                            symbol = from_bybit(row.get("s") or active_raw)
                            side = "buy" if str(row.get("S")).lower() == "buy" else "sell"
                            self._emit(
                                "liq",
                                LiqPrint(
                                    symbol=symbol,
                                    ts=int(_num(row.get("T"))),
                                    price=_num(row.get("p")),
                                    size=_num(row.get("v")),
                                    side=side,
                                ),
                            )
                    elif topic.startswith("publicTrade.") and isinstance(data, list):
                        for row in data[-8:]:
                            symbol = from_bybit(row.get("s") or active_raw)
                            price = _num(row.get("p"))
                            side = "buy" if str(row.get("S")).lower() == "buy" else "sell"
                            self._emit("trade", TradePrint(symbol=symbol, ts=int(_num(row.get("T"))), price=price, size=_num(row.get("v")), side=side))
                            self._touch(symbol, last=price)
                    elif topic.startswith("kline.") and isinstance(data, list):
                        for row in data[-2:]:
                            self._emit(
                                "candle",
                                Candle(
                                    ts=int(_num(row.get("start"))),
                                    open=_num(row.get("open")),
                                    high=_num(row.get("high")),
                                    low=_num(row.get("low")),
                                    close=_num(row.get("close")),
                                    volume=_num(row.get("volume")),
                                    closed=bool(row.get("confirm")),
                                ),
                            )
            finally:
                task.cancel()

    async def _okx(self) -> None:
        symbols = self._cfg["symbols"]
        active = self._cfg["active"]
        channel = _OKX_TF[self._cfg["timeframe"]]
        public_args = []
        for symbol in symbols:
            inst = okx_swap(symbol)
            public_args.append({"channel": "tickers", "instId": inst})
            public_args.append({"channel": "mark-price", "instId": inst})
            public_args.append({"channel": "funding-rate", "instId": inst})
            public_args.append({"channel": "index-tickers", "instId": okx_index(symbol)})
        inst = okx_swap(active)
        public_args.append({"channel": "books", "instId": inst})
        public_args.append({"channel": "trades", "instId": inst})
        public_args.append({"channel": "liquidation-orders", "instType": "SWAP"})
        business_args = [{"channel": channel, "instId": inst}]
        await asyncio.gather(
            self._okx_socket("wss://ws.okx.com/ws/v5/public", public_args),
            self._okx_socket("wss://ws.okx.com/ws/v5/business", business_args),
        )

    async def _okx_socket(self, url: str, args: list) -> None:
        import websockets

        async with websockets.connect(url, ping_interval=None, max_size=2**22) as ws:
            await ws.send(json.dumps({"op": "subscribe", "args": args}))

            async def heartbeat():
                while not self._stop.is_set():
                    await asyncio.sleep(20)
                    try:
                        await ws.send("ping")
                    except Exception:
                        return

            task = asyncio.create_task(heartbeat())
            try:
                while not self._stop.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    except asyncio.TimeoutError:
                        continue
                    if raw == "pong":
                        continue
                    msg = json.loads(raw)
                    arg = msg.get("arg") or {}
                    ch = arg.get("channel") or ""
                    inst_id = arg.get("instId") or ""
                    rows = msg.get("data") or []
                    if not rows or not ch:
                        continue
                    if ch == "tickers":
                        row = rows[0]
                        symbol = from_okx(inst_id)
                        last = _num(row.get("last"))
                        open_ = _num(row.get("open24h"))
                        change = ((last - open_) / open_ * 100) if open_ else 0.0
                        self._touch(
                            symbol,
                            last=last,
                            bid=_num(row.get("bidPx")),
                            ask=_num(row.get("askPx")),
                            open_24h=open_,
                            change_pct=change,
                            high_24h=_num(row.get("high24h")),
                            low_24h=_num(row.get("low24h")),
                            quote_volume=_num(row.get("volCcy24h")),
                        )
                    elif ch == "mark-price":
                        self._touch(from_okx(inst_id), mark=_num(rows[0].get("markPx")))
                    elif ch == "index-tickers":
                        self._touch(from_okx(inst_id), index=_num(rows[0].get("idxPx")))
                    elif ch == "funding-rate":
                        row = rows[0]
                        nxt = int(_num(row.get("nextFundingTime") or row.get("fundingTime")))
                        self._touch(from_okx(inst_id), funding_rate=_num(row.get("fundingRate")), next_funding_ts=nxt)
                    elif ch == "books":
                        symbol = from_okx(inst_id)
                        row = rows[0]
                        state = self._books.setdefault(symbol, {"bids": {}, "asks": {}})
                        if msg.get("action") == "snapshot":
                            state["bids"] = {}
                            state["asks"] = {}
                        for level in row.get("bids") or []:
                            price, size = _num(level[0]), self._size(symbol, _num(level[1]))
                            if size <= 0:
                                state["bids"].pop(price, None)
                            else:
                                state["bids"][price] = size
                        for level in row.get("asks") or []:
                            price, size = _num(level[0]), self._size(symbol, _num(level[1]))
                            if size <= 0:
                                state["asks"].pop(price, None)
                            else:
                                state["asks"][price] = size
                        bids = sorted(state["bids"].items(), key=lambda item: -item[0])[:400]
                        asks = sorted(state["asks"].items(), key=lambda item: item[0])[:400]
                        ts = int(_num(row.get("ts"))) or now_ms()
                        if msg.get("action") == "snapshot" or ts - self._book_emit_ms.get(symbol, 0) >= 150:
                            self._book_emit_ms[symbol] = ts
                            self._emit("book", Book(symbol=symbol, bids=bids, asks=asks, ts=ts))
                    elif ch == "liquidation-orders":
                        for row in rows:
                            symbol = from_okx(row.get("instId") or inst_id)
                            for detail in row.get("details") or []:
                                side = "buy" if str(detail.get("side")).lower() == "buy" else "sell"
                                self._emit(
                                    "liq",
                                    LiqPrint(
                                        symbol=symbol,
                                        ts=int(_num(detail.get("ts"))),
                                        price=_num(detail.get("bkPx")),
                                        size=self._size(symbol, _num(detail.get("sz"))),
                                        side=side,
                                    ),
                                )
                    elif ch == "trades":
                        symbol = from_okx(inst_id)
                        for row in rows[-8:]:
                            price = _num(row.get("px"))
                            self._emit(
                                "trade",
                                TradePrint(
                                    symbol=symbol,
                                    ts=int(_num(row.get("ts"))),
                                    price=price,
                                    size=self._size(symbol, _num(row.get("sz"))),
                                    side="buy" if row.get("side") == "buy" else "sell",
                                ),
                            )
                            self._touch(symbol, last=price)
                    elif ch.startswith("candle"):
                        symbol = from_okx(inst_id)
                        for row in rows[-2:]:
                            self._emit(
                                "candle",
                                Candle(
                                    ts=int(_num(row[0])),
                                    open=_num(row[1]),
                                    high=_num(row[2]),
                                    low=_num(row[3]),
                                    close=_num(row[4]),
                                    volume=_num(row[6]) if len(row) > 6 else self._size(symbol, _num(row[5])),
                                    closed=str(row[8]) == "1" if len(row) > 8 else True,
                                ),
                            )
            finally:
                task.cancel()

    async def _run_pro(self) -> None:
        import ccxt.pro as ccxtpro

        venue = self._cfg["venue"]
        spec = VENUES[venue]
        klass = getattr(ccxtpro, spec["ccxt"])
        ex = klass({"enableRateLimit": True, "timeout": 20_000, "options": dict(spec.get("options") or {})})
        symbols = self._cfg["symbols"]
        active = self._cfg["active"]
        timeframe = self._cfg["timeframe"]
        self._emit("status", "连接中")
        try:
            async def tickers():
                while not self._stop.is_set():
                    if getattr(ex, "has", {}).get("watchTickers"):
                        data = await ex.watch_tickers(symbols)
                        rows = data.values() if isinstance(data, dict) else data
                    else:
                        rows = [await ex.watch_ticker(active)]
                    for row in rows:
                        self._emit_ccxt_ticker(row)

            async def book():
                while not self._stop.is_set():
                    row = await ex.watch_order_book(active, 20)
                    self._emit_ccxt_book(active, row)

            async def trades():
                while not self._stop.is_set():
                    rows = await ex.watch_trades(active)
                    for row in (rows or [])[-5:]:
                        self._emit_ccxt_trade(active, row)

            async def ohlcv():
                while not self._stop.is_set():
                    rows = await ex.watch_ohlcv(active, timeframe)
                    if not rows:
                        continue
                    ts, o, h, l, c, v = rows[-1][:6]
                    self._emit("candle", Candle(ts=int(ts), open=float(o), high=float(h), low=float(l), close=float(c), volume=float(v or 0), closed=False))

            async def watchdog():
                for _ in range(10):
                    if self._stop.is_set():
                        return
                    await asyncio.sleep(0.5)
                if not self._seen:
                    raise TimeoutError("ccxt.pro 5 秒内没有行情")
                while not self._stop.is_set():
                    await asyncio.sleep(3)

            await asyncio.gather(tickers(), book(), trades(), ohlcv(), watchdog())
        finally:
            try:
                await ex.close()
            except Exception:
                pass

    def _emit_ccxt_ticker(self, row: dict) -> None:
        symbol = row.get("symbol") or self._cfg.get("active")
        if not symbol:
            return
        last = _num(row.get("last"))
        open_ = _num(row.get("open") or row.get("previousClose"))
        change = row.get("percentage")
        if change is None and open_:
            change = (last - open_) / open_ * 100
        info = row.get("info") or {}
        self._touch(
            symbol,
            last=last,
            bid=_num(row.get("bid")),
            ask=_num(row.get("ask")),
            high_24h=_num(row.get("high")),
            low_24h=_num(row.get("low")),
            quote_volume=_num(row.get("quoteVolume")),
            change_pct=_num(change),
            mark=_num(info.get("markPrice") or info.get("markPx")) or None,
            index=_num(info.get("indexPrice") or info.get("idxPx")) or None,
            funding_rate=_num(info.get("fundingRate")) if "fundingRate" in info else None,
        )

    def _emit_ccxt_book(self, symbol: str, row: dict) -> None:
        bids = [(_num(p), _num(a)) for p, a in (row.get("bids") or [])[:20]]
        asks = [(_num(p), _num(a)) for p, a in (row.get("asks") or [])[:20]]
        self._emit("book", Book(symbol=symbol, bids=bids, asks=asks, ts=now_ms()))

    def _emit_ccxt_trade(self, symbol: str, row: dict) -> None:
        price = _num(row.get("price"))
        side = (row.get("side") or "").lower() or "buy"
        self._emit("trade", TradePrint(symbol=symbol, ts=int(row.get("timestamp") or now_ms()), price=price, size=_num(row.get("amount")), side=side))
        if price:
            self._touch(symbol, last=price)


def describe_feed() -> str:
    mode = os.environ.get("GALAXY_CQT_FEED", "auto")
    return f"feed={mode} venues={','.join(VENUES)} active_label_example={display_symbol('BTC/USDT:USDT')}"
