"""把行情、模拟撮合和实盘通道接到界面信号上。界面不直接碰 websocket。"""

from __future__ import annotations

import random
import threading
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from galaxy_cqt.backtest.data import bundled_sample
from galaxy_cqt.core.config import AppConfig
from galaxy_cqt.core.models import Book, Candle, LiqPrint, OrderRequest, Ticker, TradePrint, now_ms
from galaxy_cqt.core.risk import RiskLimits
from galaxy_cqt.core.secrets import SecretStore
from galaxy_cqt.exchanges.ccxt_rest import CcxtRest
from galaxy_cqt.exchanges.live import LiveBroker
from galaxy_cqt.exchanges.market import MarketFeed
from galaxy_cqt.exchanges.paper import PaperBroker
from galaxy_cqt.exchanges.prints import fetch_public_prints
from galaxy_cqt.exchanges.symbols import TF_MS, VENUES, base_asset, unified
from galaxy_cqt.paths import app_data_dir
from galaxy_cqt.shell.flowmem import FlowMemory

_HK = ZoneInfo("Asia/Hong_Kong")
_FAILOVER = ("binance", "okx", "bybit")


def ema(values: list[float], span: int) -> list[float]:
    if not values:
        return []
    k = 2 / (span + 1)
    prev = values[0]
    out = []
    for value in values:
        prev = value * k + prev * (1 - k)
        out.append(prev)
    return out


def vwap(candles: list[Candle]) -> list[float]:
    out = []
    pv = 0.0
    vol = 0.0
    day = None
    for candle in candles:
        current = datetime.fromtimestamp(candle.ts / 1000, tz=_HK).date()
        if current != day:
            day = current
            pv = 0.0
            vol = 0.0
        typical = (candle.high + candle.low + candle.close) / 3
        pv += typical * max(candle.volume, 0.0)
        vol += max(candle.volume, 0.0)
        out.append(pv / vol if vol else candle.close)
    return out


def overlays(candles: list[Candle]) -> dict[str, list[float]]:
    closes = [c.close for c in candles]
    return {"ema20": ema(closes, 20), "ema60": ema(closes, 60), "vwap": vwap(candles)}


class _Job(QThread):
    done = Signal(int, object, str)

    def __init__(self, token: int, venue: str, symbol: str, timeframe: str, sandbox: bool):
        super().__init__()
        self.token = token
        self.venue = venue
        self.symbol = symbol
        self.timeframe = timeframe
        self.sandbox = sandbox

    def run(self) -> None:
        try:
            rest = CcxtRest(self.venue, sandbox=self.sandbox)
            candles = rest.fetch_ohlcv(self.symbol, self.timeframe, limit=500)
            self.done.emit(self.token, candles, "")
        except Exception as exc:
            self.done.emit(self.token, [], str(exc))


class _PrintJob(QThread):
    done = Signal(int, object, str)

    def __init__(self, token: int, venue: str, symbol: str):
        super().__init__()
        self.token = token
        self.venue = venue
        self.symbol = symbol

    def run(self) -> None:
        try:
            trades = fetch_public_prints(self.venue, self.symbol)
            self.done.emit(self.token, trades, "")
        except Exception as exc:
            self.done.emit(self.token, [], str(exc))


class _Markets(QThread):
    done = Signal(object)

    def __init__(self, venue: str, symbols: list[str], sandbox: bool):
        super().__init__()
        self.venue = venue
        self.symbols = symbols
        self.sandbox = sandbox

    def run(self) -> None:
        try:
            rest = CcxtRest(self.venue, sandbox=self.sandbox)
            self.done.emit(rest.contract_sizes(self.symbols))
        except Exception:
            self.done.emit({})


class FeedBridge(QObject):
    event = Signal(str, object)

    def handle(self, kind: str, payload) -> None:
        self.event.emit(kind, payload)


class Session(QObject):
    quotes = Signal(object)
    ticker = Signal(object)
    book = Signal(object)
    tape = Signal(object)
    candles_reset = Signal(object, object)
    candle_tick = Signal(object, object)
    account = Signal(object)
    connection = Signal(str)
    log = Signal(str, str)
    venue_changed = Signal(str)

    def __init__(self, config: AppConfig):
        super().__init__()
        self.cfg = config
        self.secrets = SecretStore()
        self.symbol = config.symbol
        self.timeframe = config.timeframe if config.timeframe else "15m"
        self.mode = config.mode
        self.user_locked = False
        self.connected = False
        self.replaying = False
        self.quotes_map: dict[str, Ticker] = {}
        self.cache: dict[tuple[str, str], list[Candle]] = {}
        self.lines: dict[str, list[float]] = {}
        self.tape_rows = []
        self.flow_trades: deque = deque(maxlen=24000)
        self._flows = FlowMemory()
        self._print_token = 0
        self.flow_books: deque = deque(maxlen=180)
        self.flow_liqs: deque = deque(maxlen=2000)
        self._book_sample_ms = 0
        self._book = None
        self._log_cursor = 0
        self._token = 0
        self._gen = 0
        self._tried: list[str] = []
        self._history: _Job | None = None
        self._markets: _Markets | None = None
        self._inflight: list[QThread] = []
        self._lock = threading.Lock()
        self.demo: PaperBroker | None = None
        self.paper: PaperBroker | None = None
        self.live: LiveBroker | None = None
        self.replay_timer = QTimer(self)
        self.replay_timer.setInterval(250)
        self.replay_timer.timeout.connect(self._replay_tick)
        self._rng = random.Random(7)
        self.live_timer = QTimer(self)
        self.live_timer.setInterval(2000)
        self.live_timer.timeout.connect(self._refresh_live)
        self.broker = self._activate(self.mode)
        self.bridge = FeedBridge()
        self.feed = MarketFeed(self.bridge.handle)
        self.bridge.event.connect(self._on_feed)
        self._flush = QTimer(self)
        self._flush.setInterval(100)
        self._flush.timeout.connect(self._flush_ui)
        self._flush.start()
        self._dirty = False
        self._seed_cache()
        self._emit_chart()
        self._push_account()

    def _limits(self) -> RiskLimits:
        return self.cfg.risk

    def _new_paper(self, mode: str, path=None) -> PaperBroker:
        kwargs = dict(
            wallet=self.cfg.demo_balance,
            limits=self._limits(),
            maker_fee=self.cfg.maker_fee,
            taker_fee=self.cfg.taker_fee,
            slippage_bps=self.cfg.slippage_bps,
            mode=mode,
        )
        if path is not None:
            broker = PaperBroker.load(path, **kwargs)
            broker.path = path
            return broker
        return PaperBroker(**kwargs)

    def _activate(self, mode: str):
        self.mode = mode
        self.cfg.mode = mode
        if mode == "paper":
            if self.paper is None:
                self.paper = self._new_paper("paper", app_data_dir() / "paper_account.json")
            self._retarget_fees(self.paper)
            return self.paper
        if mode == "live":
            creds = self.secrets.resolve(self.cfg.venue)
            rest = CcxtRest(self.cfg.venue, creds, sandbox=self.cfg.sandbox)
            self.live = LiveBroker(rest, self._limits(), armed=False)
            self.live_timer.start()
            return self.live
        self.live_timer.stop()
        if self.demo is None:
            self.demo = self._new_paper("demo")
        self._retarget_fees(self.demo)
        return self.demo

    def _retarget_fees(self, broker: PaperBroker) -> None:
        broker.limits = self._limits()
        broker.maker_fee = self.cfg.maker_fee
        broker.taker_fee = self.cfg.taker_fee
        broker.slippage_bps = self.cfg.slippage_bps
        broker.mode = self.mode

    def _seed_cache(self) -> None:
        for base in ("BTC", "ETH"):
            for tf in ("15m", "1h"):
                sample = bundled_sample(unified(base), tf)
                if sample:
                    self.cache[(unified(base), tf)] = sample[0]
        for symbol in self.cfg.watchlist:
            candles = self.cache.get((symbol, "15m")) or self.cache.get((symbol, "1h"))
            if not candles:
                continue
            last = candles[-1]
            day = datetime.fromtimestamp(last.ts / 1000, tz=_HK).date()
            open_ = last.open
            for candle in candles:
                if datetime.fromtimestamp(candle.ts / 1000, tz=_HK).date() == day:
                    open_ = candle.open
                    break
            change = ((last.close - open_) / open_ * 100) if open_ else 0.0
            self.quotes_map[symbol] = Ticker(
                symbol=symbol,
                last=last.close,
                mark=last.close,
                index=last.close,
                bid=last.close,
                ask=last.close,
                change_pct=change,
                high_24h=max(c.high for c in candles[-24:]),
                low_24h=min(c.low for c in candles[-24:]),
                ts=last.ts,
            )
        if isinstance(self.broker, PaperBroker):
            for quote in self.quotes_map.values():
                self.broker.on_ticker(quote)

    def publish(self) -> None:
        """把已经有的缓存推给界面。构造函数里的首次推送发生在信号连接之前。"""
        self._emit_chart()
        self.quotes.emit(dict(self.quotes_map))
        quote = self.quotes_map.get(self.symbol)
        if quote:
            self.ticker.emit(quote)
        if self._book is not None:
            self.book.emit(self._book)
        if self.tape_rows:
            self.tape.emit(list(self.tape_rows[-40:]))
        self._push_account()

    def start(self) -> None:
        self._tried = []
        self.user_locked = False
        self._connect(self.cfg.venue)
        self._load_history()
        self._load_prints()
        self.log.emit("info", f"GalaxyCQT Terminal 启动 · {VENUES[self.cfg.venue]['label']} · {self.mode_label()}")

    def shutdown(self) -> None:
        self._gen += 1
        self.replay_timer.stop()
        self.live_timer.stop()
        self._flush.stop()
        self.feed.stop()
        for job in list(self._inflight):
            if job.isRunning():
                job.wait(400)
            if job.isRunning():
                job.terminate()
                job.wait(400)
        self._inflight.clear()
        if isinstance(self.broker, PaperBroker) and self.mode == "paper":
            self.broker.save()
        self.cfg.symbol = self.symbol
        self.cfg.timeframe = self.timeframe
        self.cfg.save()

    def _keep(self, job: QThread) -> None:
        job.setParent(self)
        self._inflight.append(job)

        def _done(j=job) -> None:
            if j in self._inflight:
                self._inflight.remove(j)

        job.finished.connect(_done)
        job.start()

    def _connect(self, venue: str) -> None:
        self._gen += 1
        gen = self._gen
        self.cfg.venue = venue
        self.connected = False
        self.replaying = False
        self.replay_timer.stop()
        if venue not in self._tried:
            self._tried.append(venue)
        self.connection.emit("连接中")
        self.venue_changed.emit(venue)
        symbols = list(dict.fromkeys(self.cfg.watchlist + [self.symbol]))
        self.feed.start(venue, symbols, self.symbol, self.timeframe, self.feed.contract_sizes)
        QTimer.singleShot(5000, lambda: self._consider_failover(gen))
        self._load_markets()

    def _consider_failover(self, gen: int) -> None:
        if gen != self._gen or self.connected:
            return
        if not self.user_locked:
            for venue in _FAILOVER:
                if venue not in self._tried:
                    self.log.emit("warning", f"{VENUES[self.cfg.venue]['label']} 无行情，切换 {VENUES[venue]['label']}")
                    self._connect(venue)
                    return
        self._start_replay()

    def _start_replay(self) -> None:
        if self.connected:
            return
        self.replaying = True
        self.connection.emit("样本回放")
        self.log.emit("warning", "公共行情不可用，盘面改为样本回放。委托只在本地成交。")
        if not self.replay_timer.isActive():
            self.replay_timer.start()

    def set_venue(self, venue: str) -> None:
        self.user_locked = True
        self._tried = []
        self._flows.clear()
        self.flow_trades.clear()
        self.flow_books.clear()
        self.flow_liqs.clear()
        self._connect(venue)
        self._load_history()
        self._load_prints()

    def set_mode(self, mode: str) -> None:
        if mode == self.mode:
            return
        if isinstance(self.broker, PaperBroker) and self.mode == "paper":
            self.broker.save()
        self.broker = self._activate(mode)
        self._seed_quotes_into_broker()
        self._push_account()
        self.log.emit("info", f"切换到{self.mode_label()}")
        if mode == "live" and not self.secrets.resolve(self.cfg.venue):
            self.log.emit("warning", "实盘没有密钥。可在设置里保存，或使用环境变量。允许发单前不会发单。")

    def _seed_quotes_into_broker(self) -> None:
        if not isinstance(self.broker, PaperBroker):
            return
        for quote in self.quotes_map.values():
            self.broker.on_ticker(quote)

    def set_symbol(self, symbol: str) -> None:
        if symbol == self.symbol:
            self._emit_chart()
            return
        self._flows.remember(self.cfg.venue, self.symbol, self.flow_trades, self.flow_books, self.flow_liqs)
        self.symbol = symbol
        self.cfg.symbol = symbol
        if symbol not in self.cfg.watchlist:
            self.cfg.watchlist.append(symbol)
        self.tape_rows.clear()
        saved = self._flows.recall(self.cfg.venue, symbol)
        if saved is None:
            self.flow_trades = deque(maxlen=24000)
            self.flow_books = deque(maxlen=180)
            self.flow_liqs = deque(maxlen=2000)
        else:
            self.flow_trades = deque(saved[0], maxlen=24000)
            self.flow_books = deque(saved[1], maxlen=180)
            self.flow_liqs = deque(saved[2], maxlen=2000)
        self._book_sample_ms = 0
        self._book = None
        self._emit_chart()
        self._load_history()
        self._load_prints()
        symbols = list(dict.fromkeys(self.cfg.watchlist + [self.symbol]))
        self.feed.start(self.cfg.venue, symbols, self.symbol, self.timeframe, self.feed.contract_sizes)
        self._arm_watch()

    def set_timeframe(self, tf: str) -> None:
        self.timeframe = tf
        self.cfg.timeframe = tf
        self._emit_chart()
        self._load_history()
        symbols = list(dict.fromkeys(self.cfg.watchlist + [self.symbol]))
        self.feed.start(self.cfg.venue, symbols, self.symbol, self.timeframe, self.feed.contract_sizes)
        self._arm_watch()

    def _arm_watch(self) -> None:
        self._gen += 1
        gen = self._gen
        self.connected = False
        self.connection.emit("连接中")
        QTimer.singleShot(5000, lambda g=gen: self._consider_failover(g))

    def add_watch(self, symbol: str) -> None:
        if symbol not in self.cfg.watchlist:
            self.cfg.watchlist.append(symbol)
        self.set_symbol(symbol)

    def reset_demo(self) -> None:
        if not isinstance(self.broker, PaperBroker) or self.mode != "demo":
            return
        self.broker.reset(self.cfg.demo_balance)
        self._seed_quotes_into_broker()
        self._push_account()
        self.log.emit("info", "演示账户已重置")

    def reconnect_live(self) -> None:
        if self.mode != "live":
            return
        self.broker = self._activate("live")
        self._seed_quotes_into_broker()
        self._push_account()

    def order_book(self):
        return self._book

    def mode_label(self) -> str:
        return self._mode_label()

    def arm_live(self, armed: bool) -> None:
        if isinstance(self.broker, LiveBroker):
            self.broker.set_armed(armed)
            self.log.emit("warning" if armed else "info", "本次运行已允许发单" if armed else "已停止发单")

    def live_armed(self) -> bool:
        return isinstance(self.broker, LiveBroker) and self.broker.armed

    def place(self, req: OrderRequest):
        if isinstance(self.broker, LiveBroker):
            with self._lock:
                order = self.broker.place(req)
                snap = self.broker.snapshot()
            self.account.emit(snap)
            if order.reason:
                self.log.emit("warning", order.reason)
            elif order.status != "rejected":
                self.log.emit("info", f"实盘委托已发送 {order.id}")
            return order
        order = self.broker.place(req)
        if self.mode == "paper":
            self.broker.save()
        self._drain_logs()
        self._push_account()
        return order

    def cancel(self, order_id: str, symbol: str) -> None:
        if isinstance(self.broker, LiveBroker):
            try:
                with self._lock:
                    self.broker.cancel(order_id, symbol)
            except Exception as exc:
                self.log.emit("warning", str(exc))
            return
        self.broker.cancel(order_id)
        if self.mode == "paper":
            self.broker.save()
        self._push_account()

    def cancel_all(self) -> None:
        if isinstance(self.broker, LiveBroker):
            try:
                with self._lock:
                    self.broker.cancel_all(None)
            except Exception as exc:
                self.log.emit("warning", str(exc))
            return
        self.broker.cancel_all(None)
        if self.mode == "paper":
            self.broker.save()
        self._push_account()

    def flatten(self, symbol: str | None = None) -> None:
        if isinstance(self.broker, LiveBroker):
            try:
                with self._lock:
                    self.broker.flatten(symbol)
                    snap = self.broker.snapshot()
                self.account.emit(snap)
                self.log.emit("warning", "实盘全平指令已发送")
            except Exception as exc:
                self.log.emit("warning", str(exc))
            return
        self.broker.flatten(symbol)
        if self.mode == "paper":
            self.broker.save()
        self._drain_logs()
        self._push_account()
        self.log.emit("warning", "已市价平仓并撤销委托")

    def preview(self, req: OrderRequest) -> dict:
        if isinstance(self.broker, PaperBroker):
            return self.broker.preview(req)
        return {"price": 0, "margin": 0, "notional": 0, "fee": 0, "liq": 0, "available": 0, "error": ""}

    def chart_candles(self) -> list[Candle]:
        return list(self.cache.get((self.symbol, self.timeframe), []))

    def flow_snapshot(self) -> dict:
        quote = self.quotes_map.get(self.symbol)
        return {
            "trades": list(self.flow_trades),
            "books": list(self.flow_books),
            "liqs": list(self.flow_liqs),
            "timeframe": self.timeframe,
            "symbol": self.symbol,
            "last": quote.last if quote else 0.0,
            "book": self._book,
        }

    def apply_runtime(self) -> None:
        if isinstance(self.broker, PaperBroker):
            self._retarget_fees(self.broker)
        elif isinstance(self.broker, LiveBroker):
            self.broker.limits = self._limits()

    def _mode_label(self) -> str:
        if self.mode == "live":
            armed = "可发单" if self.live_armed() else "不可发单"
            sand = "·测试网" if self.cfg.sandbox else ""
            return f"实盘{sand}·{armed}"
        return "演示" if self.mode == "demo" else "模拟"

    def _load_history(self) -> None:
        self._token += 1
        token = self._token
        job = _Job(token, self.cfg.venue, self.symbol, self.timeframe, self.cfg.sandbox)
        job.done.connect(self._history_done)
        self._history = job
        self._keep(job)

    def _history_done(self, token: int, candles: object, error: str) -> None:
        if token != self._token:
            return
        if error:
            self.log.emit("warning", f"历史 K 线：{error}")
            if not self.cache.get((self.symbol, self.timeframe)):
                self._emit_chart()
            return
        if not candles:
            return
        self.cache[(self.symbol, self.timeframe)] = list(candles)
        self._emit_chart()

    def _load_prints(self) -> None:
        self._print_token += 1
        token = self._print_token
        job = _PrintJob(token, self.cfg.venue, self.symbol)
        job.done.connect(self._prints_done)
        self._keep(job)

    def _prints_done(self, token: int, trades: object, error: str) -> None:
        if token != self._print_token:
            return
        if error:
            self.log.emit("warning", f"逐笔回补：{error}")
            return
        if not isinstance(trades, list) or not trades:
            return
        self._merge_prints(trades)
        span = max(item.ts for item in trades) - min(item.ts for item in trades)
        minutes = max(span / 60_000, 0)
        self.log.emit("info", f"已回补 {len(trades)} 笔公开成交，约 {minutes:.1f} 分钟。更早的买卖拆分没有。")

    def _merge_prints(self, trades: list[TradePrint]) -> None:
        seen = {(item.ts, item.price, item.size, item.side) for item in self.flow_trades}
        for item in trades:
            if item.symbol != self.symbol:
                continue
            key = (item.ts, item.price, item.size, item.side)
            if key in seen:
                continue
            seen.add(key)
            self.flow_trades.append(item)
        ordered = sorted(self.flow_trades, key=lambda item: item.ts)
        self.flow_trades.clear()
        self.flow_trades.extend(ordered)

    def _load_markets(self) -> None:
        symbols = list(dict.fromkeys(self.cfg.watchlist + [self.symbol]))
        job = _Markets(self.cfg.venue, symbols, self.cfg.sandbox)
        job.done.connect(self._markets_done)
        self._markets = job
        self._keep(job)

    def _markets_done(self, sizes: object) -> None:
        if isinstance(sizes, dict) and sizes:
            self.feed.contract_sizes.update(sizes)

    def _emit_chart(self) -> None:
        candles = self.cache.get((self.symbol, self.timeframe), [])
        self.candles_reset.emit(list(candles), overlays(candles) if candles else {"ema20": [], "ema60": [], "vwap": []})

    def _on_feed(self, kind: str, payload) -> None:
        if kind == "status":
            if payload == "已连接":
                self.connected = True
                self.replaying = False
                self.replay_timer.stop()
                self.connection.emit("已连上")
            elif payload == "已断开":
                self.connected = False
                gen = self._gen
                QTimer.singleShot(400, lambda: self._consider_failover(gen))
            else:
                self.connection.emit(str(payload))
            return
        if kind == "log":
            level, message = payload
            self.log.emit(level, message)
            return
        if kind == "ticker":
            self.quotes_map[payload.symbol] = payload
            if payload.symbol == self.symbol and payload.last:
                rows = self.cache.get((self.symbol, self.timeframe))
                tf_ms = TF_MS.get(self.timeframe, 900_000)
                if rows and now_ms() - rows[-1].ts < tf_ms * 1.5:
                    last = rows[-1]
                    last.high = max(last.high, payload.last)
                    last.low = min(last.low, payload.last)
                    last.close = payload.last
            if isinstance(self.broker, PaperBroker):
                self.broker.on_ticker(payload)
            elif isinstance(self.broker, LiveBroker):
                self.broker.on_ticker(payload.symbol, payload.mark, payload.last)
            self._dirty = True
            return
        if kind == "book" and payload.symbol == self.symbol:
            self._book = payload
            if isinstance(self.broker, PaperBroker):
                self.broker.on_book(payload)
            if payload.ts - self._book_sample_ms >= 2000:
                self._book_sample_ms = payload.ts or now_ms()
                self.flow_books.append(payload)
            self._dirty = True
            return
        if kind == "trade" and payload.symbol == self.symbol:
            self.tape_rows.append(payload)
            self.flow_trades.append(payload)
            if len(self.tape_rows) > 80:
                del self.tape_rows[:40]
            self._dirty = True
            return
        if kind == "liq" and isinstance(payload, LiqPrint) and payload.symbol == self.symbol:
            self.flow_liqs.append(payload)
            self._dirty = True
            return
        if kind == "candle":
            self._merge_candle(payload)

    def _merge_candle(self, candle: Candle) -> None:
        key = (self.symbol, self.timeframe)
        rows = self.cache.setdefault(key, [])
        if rows and candle.ts == rows[-1].ts:
            rows[-1] = candle
        elif not rows or candle.ts > rows[-1].ts:
            rows.append(candle)
            if len(rows) > 2000:
                del rows[:500]
        else:
            return
        self._dirty = True

    def _flush_ui(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        self.quotes.emit(dict(self.quotes_map))
        quote = self.quotes_map.get(self.symbol)
        if quote:
            self.ticker.emit(quote)
        if self._book is not None:
            self.book.emit(self._book)
        if self.tape_rows:
            self.tape.emit(list(self.tape_rows[-40:]))
        candles = self.cache.get((self.symbol, self.timeframe))
        if candles:
            full = overlays(candles)
            tail = {name: (series[-1] if series else None) for name, series in full.items()}
            self.candle_tick.emit(candles[-1], tail)
        self._drain_logs()
        if not isinstance(self.broker, LiveBroker):
            self._push_account()

    def _drain_logs(self) -> None:
        if not isinstance(self.broker, PaperBroker):
            return
        while self._log_cursor < len(self.broker.logs):
            _ts, level, message = self.broker.logs[self._log_cursor]
            self._log_cursor += 1
            self.log.emit(level, message)

    def _push_account(self) -> None:
        if isinstance(self.broker, LiveBroker):
            with self._lock:
                snap = self.broker.snapshot()
        else:
            snap = self.broker.snapshot()
        snap.mode = self.mode
        self.account.emit(snap)

    def _refresh_live(self) -> None:
        if not isinstance(self.broker, LiveBroker):
            return
        symbols = list(dict.fromkeys(self.cfg.watchlist + [self.symbol]))

        def work():
            try:
                with self._lock:
                    self.broker.refresh(symbols)
                    snap = self.broker.snapshot()
                snap.mode = "live"
                self.account.emit(snap)
            except Exception as exc:
                self.log.emit("warning", f"实盘同步失败：{exc}")

        threading.Thread(target=work, daemon=True).start()

    def _replay_tick(self) -> None:
        if self.connected:
            self.replay_timer.stop()
            self.replaying = False
            return
        candles = self.cache.get((self.symbol, self.timeframe))
        if not candles:
            return
        last = candles[-1]
        shock = self._rng.uniform(-0.00035, 0.00035)
        price = max(last.close * (1 + shock), 1e-8)
        updated = Candle(
            ts=last.ts,
            open=last.open,
            high=max(last.high, price),
            low=min(last.low, price),
            close=price,
            volume=last.volume + abs(shock) * 10,
            closed=False,
        )
        candles[-1] = updated
        quote = self.quotes_map.get(self.symbol) or Ticker(symbol=self.symbol)
        self._book = Book(
            symbol=self.symbol,
            bids=[(price * (1 - 0.00008 * i), round(0.4 + i * 0.07, 4)) for i in range(1, 13)],
            asks=[(price * (1 + 0.00008 * i), round(0.35 + i * 0.06, 4)) for i in range(1, 13)],
            ts=int(datetime.now().timestamp() * 1000),
        )
        self.tape_rows.append(
            TradePrint(
                symbol=self.symbol,
                ts=self._book.ts,
                price=price,
                size=round(abs(shock) * 80 + 0.01, 4),
                side="buy" if shock >= 0 else "sell",
            )
        )
        self.flow_trades.append(self.tape_rows[-1])
        if self._book.ts - self._book_sample_ms >= 2000:
            self._book_sample_ms = self._book.ts
            self.flow_books.append(self._book)
        quote.last = price
        quote.mark = price
        quote.index = price
        quote.bid = price * 0.9999
        quote.ask = price * 1.0001
        quote.ts = int(datetime.now().timestamp() * 1000)
        self.quotes_map[self.symbol] = quote
        for symbol, existing in list(self.quotes_map.items()):
            if symbol == self.symbol or not existing.last:
                continue
            bump = existing.last * (1 + self._rng.uniform(-0.0002, 0.0002))
            existing.last = bump
            existing.mark = bump
            self.quotes_map[symbol] = existing
        if isinstance(self.broker, PaperBroker):
            self.broker.on_ticker(quote)
        self._dirty = True

    def active_base(self) -> str:
        return base_asset(self.symbol)
