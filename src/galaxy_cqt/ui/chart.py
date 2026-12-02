"""K 线。默认是 TradingView Lightweight Charts（QWebEngineView），失败时用 Qt 自绘。"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

from galaxy_cqt.core.models import Candle
from galaxy_cqt.exchanges.symbols import TIMEFRAMES, display_symbol
from galaxy_cqt.paths import asset_dir, font_dir
from galaxy_cqt.ui.flow import FlowChart
from galaxy_cqt.ui.formatters import px
from galaxy_cqt.ui.theme import mono

os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

_HK = ZoneInfo("Asia/Hong_Kong")


def _time(candle: Candle) -> int:
    return int(candle.ts // 1000)


def _bars(candles: list[Candle]) -> list[dict]:
    rows = []
    for candle in candles:
        rows.append({"time": _time(candle), "open": candle.open, "high": candle.high, "low": candle.low, "close": candle.close})
    return rows


def _vols(candles: list[Candle]) -> list[dict]:
    rows = []
    for candle in candles:
        color = "#2C6B52" if candle.close >= candle.open else "#6E3038"
        rows.append({"time": _time(candle), "value": max(candle.volume, 0.0), "color": color})
    return rows


def _line(candles: list[Candle], values: list[float]) -> list[dict]:
    rows = []
    for candle, value in zip(candles, values):
        if value is None or not math.isfinite(value):
            continue
        rows.append({"time": _time(candle), "value": float(value)})
    return rows


class ChartBridge(QObject):
    ready = Signal()
    clicked = Signal(float)

    @Slot()
    def onReady(self) -> None:
        self.ready.emit()

    @Slot(float)
    def onChartClick(self, price: float) -> None:
        self.clicked.emit(float(price))


class WebChart(QWidget):
    failed = Signal(str)
    clicked = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ready = False
        self._queue: list[str] = []
        self._view = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        try:
            from PySide6.QtWebChannel import QWebChannel
            from PySide6.QtWebEngineCore import QWebEngineSettings
            from PySide6.QtWebEngineWidgets import QWebEngineView
            from PySide6.QtGui import QColor as _QColor
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self._view = QWebEngineView(self)
        self._view.page().setBackgroundColor(_QColor("#0A0C0F"))
        settings = self._view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        self._bridge = ChartBridge()
        self._bridge.ready.connect(self._on_ready)
        self._bridge.clicked.connect(self.clicked)
        channel = QWebChannel(self._view.page())
        channel.registerObject("bridge", self._bridge)
        self._view.page().setWebChannel(channel)
        self._channel = channel
        layout.addWidget(self._view)
        html = asset_dir() / "chart.html"
        self._view.load(QUrl.fromLocalFile(str(html)))
        QTimer.singleShot(5000, self._check_ready)

    def _check_ready(self) -> None:
        if not self._ready:
            self.failed.emit("图表页面没有就绪")

    def _on_ready(self) -> None:
        self._ready = True
        font = font_dir() / "IBMPlexMono-Regular.ttf"
        if font.exists() and self._view is not None:
            url = QUrl.fromLocalFile(str(font)).toString()
            self._js(f"if(window.desk&&window.desk.setFont) window.desk.setFont({json.dumps(url)})")
        queued = self._queue
        self._queue = []
        for script in queued:
            self._js(script)
        self._resize()

    def _js(self, script: str) -> None:
        if self._view is None:
            return
        if not self._ready:
            self._queue.append(script)
            return
        self._view.page().runJavaScript(script)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._resize()

    def _resize(self) -> None:
        if self._view is None:
            return
        self._js(f"if(window.desk) window.desk.resize({self.width()}, {max(self.height(), 1)})")

    def set_candles(self, candles: list[Candle], overlays: dict) -> None:
        self._js(f"window.desk.setCandles({json.dumps(_bars(candles))})")
        self._js(f"window.desk.setVolume({json.dumps(_vols(candles))})")
        for name in ("ema20", "ema60", "vwap"):
            self._js(f"window.desk.setLine({json.dumps(name)}, {json.dumps(_line(candles, overlays.get(name) or []))})")
        self._js("window.desk.fit()")

    def update_candle(self, candle: Candle, tail: dict) -> None:
        bar = {"time": _time(candle), "open": candle.open, "high": candle.high, "low": candle.low, "close": candle.close}
        vol = {"time": _time(candle), "value": max(candle.volume, 0.0), "color": "#2C6B52" if candle.close >= candle.open else "#6E3038"}
        self._js(f"window.desk.updateCandle({json.dumps(bar)})")
        self._js(f"window.desk.updateVolume({json.dumps(vol)})")
        for name in ("ema20", "ema60", "vwap"):
            value = tail.get(name)
            if value is None:
                continue
            self._js(f"window.desk.updateLine({json.dumps(name)}, {json.dumps({'time': _time(candle), 'value': float(value)})})")

    def set_visible(self, name: str, on: bool) -> None:
        self._js(f"window.desk.setVisible({json.dumps(name)}, {'true' if on else 'false'})")

    def set_price_lines(self, lines: list[dict]) -> None:
        self._js(f"window.desk.setPriceLines({json.dumps(lines)})")

    def set_armed(self, on: bool) -> None:
        self._js(f"window.desk.setArmed({'true' if on else 'false'})")


class CandlePane(QWidget):
    """Qt 自绘 K 线，WebEngine 不可用时仍是一张能看的盘面。"""

    clicked = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.candles: list[Candle] = []
        self.ema20: list[float] = []
        self.ema60: list[float] = []
        self.vwap: list[float] = []
        self.show_ema = True
        self.show_vwap = True
        self.lines: list[dict] = []
        self.view_count = 160
        self.view_end = 0
        self._cross_i: int | None = None
        self._cross_y = 0
        self._armed = False
        self._drag_x = None
        self._drag_end = 0
        self.setMouseTracking(True)
        self.setMinimumHeight(240)

    def set_candles(self, candles: list[Candle], overlays: dict) -> None:
        self.candles = list(candles)
        self.ema20 = list(overlays.get("ema20") or [])
        self.ema60 = list(overlays.get("ema60") or [])
        self.vwap = list(overlays.get("vwap") or [])
        self.view_end = len(self.candles)
        self.view_count = min(160, max(len(self.candles), 1))
        self.update()

    def update_candle(self, candle: Candle, tail: dict) -> None:
        if self.candles and self.candles[-1].ts == candle.ts:
            self.candles[-1] = candle
            self._put_tail(tail, replace=True)
        else:
            follow = self.view_end >= len(self.candles)
            self.candles.append(candle)
            self._put_tail(tail, replace=False)
            if follow:
                self.view_end = len(self.candles)
        self.update()

    def _put_tail(self, tail: dict, replace: bool) -> None:
        for name in ("ema20", "ema60", "vwap"):
            series = getattr(self, name)
            value = tail.get(name)
            if value is None:
                continue
            if replace and series:
                series[-1] = float(value)
            else:
                series.append(float(value))

    def set_visible(self, name: str, on: bool) -> None:
        if name in ("ema20", "ema60"):
            self.show_ema = on
        elif name == "vwap":
            self.show_vwap = on
        self.update()

    def set_price_lines(self, lines: list[dict]) -> None:
        self.lines = list(lines)
        self.update()

    def set_armed(self, on: bool) -> None:
        self._armed = on
        self.setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)

    def wheelEvent(self, event) -> None:
        step = -12 if event.angleDelta().y() > 0 else 12
        self.view_count = max(20, min(len(self.candles) or 20, self.view_count + step))
        self.view_end = max(self.view_count, min(len(self.candles), self.view_end))
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._armed:
            price = self._price_at(event.position().y())
            if price:
                self.clicked.emit(price)
            return
        self._drag_x = event.position().x()
        self._drag_end = self.view_end

    def mouseReleaseEvent(self, event) -> None:
        self._drag_x = None

    def mouseMoveEvent(self, event) -> None:
        self._cross_y = event.position().y()
        self._cross_i = self._index_at(event.position().x())
        if self._drag_x is not None and self.candles:
            slot = self._slot()
            if slot > 0:
                bars = int((event.position().x() - self._drag_x) / slot)
                self.view_end = max(self.view_count, min(len(self.candles), self._drag_end - bars))
        self.update()

    def leaveEvent(self, event) -> None:
        self._cross_i = None
        self.update()

    def _plot(self):
        right = 72
        bottom = 18
        top = 4
        return 0, top, max(1, self.width() - right), max(1, self.height() - bottom - top)

    def _slot(self) -> float:
        _, _, width, _ = self._plot()
        count = max(1, min(self.view_count, len(self.candles) or 1))
        return width / count

    def _window(self) -> list[Candle]:
        if not self.candles:
            return []
        end = max(1, min(len(self.candles), self.view_end))
        start = max(0, end - self.view_count)
        return self.candles[start:end]

    def _bounds(self, rows: list[Candle]):
        if not rows:
            return 0, 1
        lo = min(c.low for c in rows)
        hi = max(c.high for c in rows)
        if hi <= lo:
            hi = lo + 1
        pad = (hi - lo) * 0.06
        return lo - pad, hi + pad

    def _y(self, price: float, lo: float, hi: float, top: int, height: int) -> float:
        return top + (hi - price) / (hi - lo) * height

    def _price_at(self, y: float) -> float | None:
        rows = self._window()
        if not rows:
            return None
        _, top, _, height = self._plot()
        vol_h = int(height * 0.22)
        body_h = height - vol_h
        lo, hi = self._bounds(rows)
        if y < top or y > top + body_h:
            return None
        return hi - (y - top) / body_h * (hi - lo)

    def _index_at(self, x: float) -> int | None:
        rows = self._window()
        if not rows:
            return None
        left, _, width, _ = self._plot()
        if x < left or x > left + width:
            return None
        slot = width / len(rows)
        return max(0, min(len(rows) - 1, int((x - left) / slot)))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0A0C0F"))
        rows = self._window()
        if not rows:
            painter.setPen(QColor("#8B939F"))
            painter.setFont(mono(12))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "无 K 线")
            return
        left, top, width, height = self._plot()
        vol_h = int(height * 0.22)
        body_top = top
        body_h = height - vol_h
        lo, hi = self._bounds(rows)
        painter.setFont(mono(11))
        grid = QPen(QColor("#1A1F27"))
        grid.setWidth(1)
        painter.setPen(grid)
        ticks = _ticks(lo, hi)
        for tick in ticks:
            y = self._y(tick, lo, hi, body_top, body_h)
            painter.drawLine(left, int(y), left + width, int(y))
            painter.setPen(QColor("#8B939F"))
            painter.drawText(left + width + 4, int(y) + 4, px(tick))
            painter.setPen(grid)
        start = max(0, min(len(self.candles), self.view_end) - len(rows))
        slot = width / len(rows)
        max_vol = max((c.volume for c in rows), default=1) or 1
        for i, candle in enumerate(rows):
            x = left + i * slot
            up = candle.close >= candle.open
            color = QColor("#3DDC97" if up else "#F0616D")
            painter.setPen(QPen(color, 1))
            cx = int(x + slot / 2)
            y_high = self._y(candle.high, lo, hi, body_top, body_h)
            y_low = self._y(candle.low, lo, hi, body_top, body_h)
            painter.drawLine(cx, int(y_high), cx, int(y_low))
            y1 = self._y(max(candle.open, candle.close), lo, hi, body_top, body_h)
            y2 = self._y(min(candle.open, candle.close), lo, hi, body_top, body_h)
            bw = max(1, int(slot * 0.62))
            if abs(y2 - y1) < 1:
                painter.drawLine(cx - bw // 2, int(y1), cx + bw // 2, int(y1))
            else:
                painter.fillRect(cx - bw // 2, int(y1), bw, max(1, int(y2 - y1)), color)
            vh = max(1, int(candle.volume / max_vol * (vol_h - 4)))
            painter.fillRect(cx - bw // 2, top + height - vh, bw, vh, QColor("#2C6B52" if up else "#6E3038"))
        if self.show_ema:
            self._stroke(painter, self.ema20, start, rows, lo, hi, body_top, body_h, left, slot, "#D4A017")
            self._stroke(painter, self.ema60, start, rows, lo, hi, body_top, body_h, left, slot, "#7E8C9A")
        if self.show_vwap:
            self._stroke(painter, self.vwap, start, rows, lo, hi, body_top, body_h, left, slot, "#C9842A")
        for line in self.lines:
            price = line.get("price") or 0
            if price <= 0:
                continue
            y = self._y(price, lo, hi, body_top, body_h)
            pen = QPen(QColor(line.get("color") or "#8B939F"))
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(left, int(y), left + width, int(y))
            painter.setPen(QColor(line.get("color") or "#8B939F"))
            painter.drawText(left + 6, int(y) - 2, line.get("title") or "")
        if self._cross_i is not None and 0 <= self._cross_i < len(rows):
            candle = rows[self._cross_i]
            cx = int(left + self._cross_i * slot + slot / 2)
            pen = QPen(QColor("#D4A017"))
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(cx, body_top, cx, body_top + body_h)
            y = int(self._cross_y)
            painter.drawLine(left, y, left + width, y)
            up = candle.close >= candle.open
            painter.setPen(QColor("#3DDC97" if up else "#F0616D"))
            painter.setFont(mono(12))
            stamp = datetime.fromtimestamp(candle.ts / 1000, tz=_HK).strftime("%m-%d %H:%M")
            painter.drawText(8, 16, f"{stamp}  O {px(candle.open)}  H {px(candle.high)}  L {px(candle.low)}  C {px(candle.close)}")
        else:
            last = rows[-1]
            up = last.close >= last.open
            painter.setPen(QColor("#3DDC97" if up else "#F0616D"))
            painter.setFont(mono(12))
            painter.drawText(8, 16, f"O {px(last.open)}  H {px(last.high)}  L {px(last.low)}  C {px(last.close)}")

    def _stroke(self, painter, series, start, rows, lo, hi, top, height, left, slot, color) -> None:
        pen = QPen(QColor(color))
        pen.setWidth(1)
        painter.setPen(pen)
        prev = None
        for i in range(len(rows)):
            idx = start + i
            if idx >= len(series):
                continue
            y = self._y(series[idx], lo, hi, top, height)
            x = left + i * slot + slot / 2
            if prev:
                painter.drawLine(int(prev[0]), int(prev[1]), int(x), int(y))
            prev = (x, y)


def _ticks(lo: float, hi: float, count: int = 6) -> list[float]:
    span = hi - lo
    if span <= 0:
        return [lo]
    raw = span / count
    step = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 2.5, 5, 10):
        if raw / (step * mult) <= 1:
            step *= mult
            break
    if step <= 0:
        return [lo, hi]
    value = math.ceil(lo / step) * step
    ticks = []
    guard = 0
    while value <= hi and guard < 20:
        ticks.append(value)
        value += step
        guard += 1
    return ticks


class ChartPanel(QWidget):
    timeframe_changed = Signal(str)
    hline_clicked = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._symbol = "BTC/USDT:USDT"
        self._tf = "15m"
        self._armed = False
        self._view = "kline"
        self._show_ema = True
        self._show_vwap = True
        self._candles: list[Candle] = []
        self._overlays: dict = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(6, 2, 6, 2)
        bar.setSpacing(2)
        self.symbol_label = QLabel("BTCUSDT")
        self.symbol_label.setFont(mono(13, medium=True))
        bar.addWidget(self.symbol_label)
        self._tf_buttons: dict[str, QPushButton] = {}
        for tf in TIMEFRAMES:
            button = QPushButton(tf)
            button.setObjectName("flat")
            button.setCheckable(True)
            button.clicked.connect(lambda _=False, value=tf: self.timeframe_changed.emit(value))
            self._tf_buttons[tf] = button
            bar.addWidget(button)
        bar.addSpacing(8)
        self._view_buttons: dict[str, QPushButton] = {}
        views = QButtonGroup(self)
        views.setExclusive(True)
        for key, text in (("kline", "K线"), ("footprint", "足迹"), ("tpo", "TPO"), ("heat", "热力图")):
            button = QPushButton(text)
            button.setObjectName("flat")
            button.setCheckable(True)
            button.setChecked(key == "kline")
            button.clicked.connect(lambda _checked=False, value=key: self._set_view(value))
            views.addButton(button)
            self._view_buttons[key] = button
            bar.addWidget(button)
        bar.addSpacing(8)
        self.ema_btn = QPushButton("EMA")
        self.ema_btn.setObjectName("flat")
        self.ema_btn.setCheckable(True)
        self.ema_btn.setChecked(True)
        self.ema_btn.clicked.connect(self._toggle_ema)
        self.vwap_btn = QPushButton("VWAP")
        self.vwap_btn.setObjectName("flat")
        self.vwap_btn.setCheckable(True)
        self.vwap_btn.setChecked(True)
        self.vwap_btn.clicked.connect(self._toggle_vwap)
        self.line_btn = QPushButton("水平线")
        self.line_btn.setObjectName("flat")
        self.line_btn.setCheckable(True)
        self.line_btn.clicked.connect(self._toggle_arm)
        clear = QPushButton("清除")
        clear.setObjectName("flat")
        clear.clicked.connect(lambda: self.hline_clicked.emit(-1))
        bar.addWidget(self.ema_btn)
        bar.addWidget(self.vwap_btn)
        bar.addWidget(self.line_btn)
        bar.addWidget(clear)
        bar.addStretch(1)
        root.addLayout(bar)
        self.stack = QStackedWidget()
        self.pane = CandlePane()
        self.pane.clicked.connect(self.hline_clicked)
        self.web: WebChart | None = None
        self.stack.addWidget(self.pane)
        self.flow = FlowChart()
        self.stack.addWidget(self.flow)
        root.addWidget(self.stack, 1)
        self._engine = "qt"
        try:
            self.web = WebChart()
            self.web.failed.connect(self._web_failed)
            self.web.clicked.connect(self.hline_clicked)
            self.stack.addWidget(self.web)
            self._engine = "web"
            self.stack.setCurrentWidget(self.web)
        except Exception:
            self._engine = "qt"

    def set_engine(self, engine: str) -> None:
        if engine == "web" and self.web is not None:
            self._engine = "web"
            self.stack.setCurrentWidget(self.web)
        else:
            self._engine = "qt"
            self.stack.setCurrentWidget(self.pane)
        if self._view != "kline":
            self.stack.setCurrentWidget(self.flow)
        self._push_all()

    def engine(self) -> str:
        return self._engine

    def _web_failed(self, _reason: str) -> None:
        if self._engine == "web":
            self.set_engine("qt")

    def set_symbol(self, symbol: str) -> None:
        self._symbol = symbol
        self.symbol_label.setText(display_symbol(symbol))

    def set_timeframe(self, tf: str) -> None:
        self._tf = tf
        for key, button in self._tf_buttons.items():
            button.setChecked(key == tf)

    def set_flow(self, snap: dict) -> None:
        self.flow.set_snapshot(snap)

    def _set_view(self, mode: str) -> None:
        self._view = mode
        for key, button in self._view_buttons.items():
            button.setChecked(key == mode)
        if mode == "kline":
            self.stack.setCurrentWidget(self.web if self._engine == "web" and self.web is not None else self.pane)
            return
        self.flow.set_mode(mode)
        self.stack.setCurrentWidget(self.flow)

    def set_candles(self, candles: list[Candle], overlays: dict) -> None:
        self._candles = list(candles)
        self._overlays = overlays
        self._push_all()

    def update_candle(self, candle: Candle, tail: dict) -> None:
        if self._candles and self._candles[-1].ts == candle.ts:
            self._candles[-1] = candle
        elif not self._candles or candle.ts > self._candles[-1].ts:
            self._candles.append(candle)
        for name, value in tail.items():
            series = self._overlays.setdefault(name, [])
            if series and self._candles and len(series) >= len(self._candles):
                series[-1] = value
            else:
                series.append(value)
        target = self.web if self._engine == "web" and self.web is not None else self.pane
        target.update_candle(candle, tail)

    def set_price_lines(self, lines: list[dict]) -> None:
        self.pane.set_price_lines(lines)
        if self.web is not None:
            self.web.set_price_lines(lines)

    def _push_all(self) -> None:
        target = self.web if self._engine == "web" and self.web is not None else self.pane
        target.set_candles(self._candles, self._overlays)
        target.set_visible("ema20", self._show_ema)
        target.set_visible("ema60", self._show_ema)
        target.set_visible("vwap", self._show_vwap)

    def _toggle_ema(self) -> None:
        self._show_ema = self.ema_btn.isChecked()
        self.pane.set_visible("ema20", self._show_ema)
        if self.web is not None:
            self.web.set_visible("ema20", self._show_ema)
            self.web.set_visible("ema60", self._show_ema)

    def _toggle_vwap(self) -> None:
        self._show_vwap = self.vwap_btn.isChecked()
        self.pane.set_visible("vwap", self._show_vwap)
        if self.web is not None:
            self.web.set_visible("vwap", self._show_vwap)

    def _toggle_arm(self) -> None:
        self._armed = self.line_btn.isChecked()
        self.pane.set_armed(self._armed)
        if self.web is not None:
            self.web.set_armed(self._armed)
