"""K 线。默认是 TradingView Lightweight Charts（QWebEngineView），失败时用 Qt 自绘。"""

from __future__ import annotations

import json
import math
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from galaxy_cqt.core.models import Candle
from galaxy_cqt.exchanges.symbols import TIMEFRAMES, TF_MS, display_symbol
from galaxy_cqt.paths import asset_dir, font_dir
from galaxy_cqt.ui.drawings import COLORS, clean_drawing, fib_prices, ray_end, segment_distance
from galaxy_cqt.ui.flow import FlowChart
from galaxy_cqt.ui.formatters import px
from galaxy_cqt.shell.tokens import TOKENS
from galaxy_cqt.ui.theme import mono

os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

_HK = ZoneInfo("Asia/Hong_Kong")

_TOOLS = (
    ("cross", "＋", "十字线。拖动平移，滚轮缩放。"),
    ("select", "▢", "选中画线，拖端点改位置。Delete 删除。"),
    ("trend", "╱", "趋势线。点起点，再点终点。"),
    ("ray", "→", "射线。从起点穿过第二点，向一端延伸。"),
    ("hline", "―", "水平线。锁在价格上。"),
    ("hray", "⟶", "水平射线。从一点向右延伸。"),
    ("rect", "▭", "矩形。两点围成。"),
    ("fib", "φ", "斐波那契回撤。0 在第二点，1 回到第一点。"),
    ("text", "T", "文字。在价格上写标注，回车确认。"),
    ("measure", "↔", "测量。价格差、百分比和 K 线根数。"),
)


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
    drawings = Signal(str)
    tool = Signal(str)
    crosshair = Signal(int, float)

    @Slot()
    def onReady(self) -> None:
        self.ready.emit()

    @Slot(float)
    def onChartClick(self, price: float) -> None:
        self.clicked.emit(float(price))

    @Slot(str)
    def onDrawings(self, payload: str) -> None:
        self.drawings.emit(payload)

    @Slot(str)
    def onTool(self, name: str) -> None:
        self.tool.emit(name)

    @Slot(int, float)
    def onCrosshair(self, time: int, price: float) -> None:
        self.crosshair.emit(int(time), float(price))


class WebChart(QWidget):
    failed = Signal(str)
    clicked = Signal(float)
    drawings_changed = Signal(list)
    tool_changed = Signal(str)
    crosshair_moved = Signal(int, float)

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
        self._bridge.drawings.connect(self._on_drawings)
        self._bridge.tool.connect(self.tool_changed)
        self._bridge.crosshair.connect(self.crosshair_moved)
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

    def show_time(self, ts_sec: int) -> None:
        self._js(f"if(window.desk&&window.desk.showTime) window.desk.showTime({int(ts_sec)})")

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

    def set_meta(self, symbol: str, timeframe: str) -> None:
        self._js(f"window.desk.setMeta({json.dumps(display_symbol(symbol))}, {json.dumps(timeframe)})")

    def set_tool(self, name: str) -> None:
        self._js(f"window.desk.setTool({json.dumps(name)})")

    def set_magnet(self, on: bool) -> None:
        self._js(f"window.desk.setMagnet({'true' if on else 'false'})")

    def set_color(self, color: str) -> None:
        self._js(f"window.desk.setColor({json.dumps(color)})")

    def set_drawings(self, rows: list) -> None:
        self._js(f"window.desk.setDrawings({json.dumps(rows)})")

    def remove_selected(self) -> None:
        self._js("window.desk.removeSelected()")

    def _on_drawings(self, payload: str) -> None:
        try:
            raw = json.loads(payload)
        except json.JSONDecodeError:
            return
        if not isinstance(raw, list):
            return
        cleaned = []
        for row in raw:
            item = clean_drawing(row)
            if item is not None:
                cleaned.append(item)
        self.drawings_changed.emit(cleaned)


class CandlePane(QWidget):
    """Qt 自绘 K 线，WebEngine 不可用时仍是一张能看的盘面。"""

    clicked = Signal(float)
    drawings_changed = Signal(list)
    crosshair = Signal(int, float)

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
        self.timeframe = "15m"
        self.tool = "cross"
        self.magnet = False
        self.color = COLORS[0]
        self.drawings: list[dict] = []
        self._selected = ""
        self._draft: dict | None = None
        self._hover: dict | None = None
        self._shape_drag: dict | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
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

    def set_tool(self, name: str) -> None:
        self.tool = name if name in ("cross", "select", "trend", "ray", "hline", "hray", "rect", "fib", "text", "measure") else "cross"
        self._draft = None
        self._hover = None
        self.setCursor(Qt.CursorShape.CrossCursor if self.tool not in ("cross", "select") else Qt.CursorShape.ArrowCursor)
        self.update()

    def set_magnet(self, on: bool) -> None:
        self.magnet = on

    def set_color(self, color: str) -> None:
        self.color = color if color in COLORS else COLORS[0]

    def set_drawings(self, rows: list) -> None:
        self.drawings = [item for item in (clean_drawing(row) for row in rows) if item]
        self.update()

    def remove_selected(self) -> None:
        if not self._selected:
            return
        self.drawings = [item for item in self.drawings if item["id"] != self._selected]
        self._selected = ""
        self.drawings_changed.emit(self.drawings)
        self.update()

    def wheelEvent(self, event) -> None:
        step = -12 if event.angleDelta().y() > 0 else 12
        self.view_count = max(20, min(len(self.candles) or 20, self.view_count + step))
        self.view_end = max(self.view_count, min(len(self.candles), self.view_end))
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.setFocus()
        x = event.position().x()
        y = event.position().y()
        if self.tool == "cross":
            self._drag_x = x
            self._drag_end = self.view_end
            return
        point = self._point_at(x, y)
        if point is None:
            return
        if self.tool == "select":
            found = self._hit(x, y)
            self._selected = found["id"] if found else ""
            if found:
                item = next(row for row in self.drawings if row["id"] == found["id"])
                self._shape_drag = {"id": found["id"], "which": found["which"], "x": x, "y": y, "points": [dict(pt) for pt in item["points"]]}
            else:
                self._drag_x = x
                self._drag_end = self.view_end
            self.update()
            return
        if self.tool == "hline":
            self._commit({"type": "hline", "points": [point], "color": self.color, "text": ""})
            return
        if self.tool == "text":
            text, ok = QInputDialog.getText(self, "文字", "标注")
            if ok and text.strip():
                self._commit({"type": "text", "points": [point], "color": self.color, "text": text.strip()})
            return
        if self._draft is None:
            self._draft = {"type": self.tool, "points": [point], "color": self.color, "text": ""}
            self._hover = point
        else:
            self._commit({"type": self._draft["type"], "points": [self._draft["points"][0], point], "color": self.color, "text": ""})
            self._draft = None
            self._hover = None
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._shape_drag is not None:
            self.drawings_changed.emit(self.drawings)
        self._drag_x = None
        self._shape_drag = None

    def mouseMoveEvent(self, event) -> None:
        self._cross_y = event.position().y()
        self._cross_i = self._index_at(event.position().x())
        x = event.position().x()
        y = event.position().y()
        if self._shape_drag is not None:
            self._move_shape(x, y)
        elif self._drag_x is not None and self.candles:
            slot = self._slot()
            if slot > 0:
                bars = int((x - self._drag_x) / slot)
                self.view_end = max(self.view_count, min(len(self.candles), self._drag_end - bars))
        elif self._draft is not None:
            self._hover = self._point_at(x, y)
        if self._cross_i is not None:
            price = self._price_at(y)
            rows = self._window()
            if price and 0 <= self._cross_i < len(rows):
                self.crosshair.emit(int(rows[self._cross_i].ts // 1000), float(price))
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.remove_selected()
            return
        super().keyPressEvent(event)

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
        self._paint_drawings(painter, left, body_top, width, body_h, lo, hi)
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

    def _commit(self, row: dict) -> None:
        item = clean_drawing({**row, "id": f"d{int(time.time() * 1000):x}"})
        if item is None:
            return
        self.drawings.append(item)
        self._selected = item["id"]
        self.drawings_changed.emit(self.drawings)
        self.update()

    def _point_at(self, x: float, y: float) -> dict | None:
        rows = self._window()
        index = self._index_at(x)
        price = self._price_at(y)
        if index is None or price is None or not rows:
            return None
        candle = rows[index]
        if self.magnet:
            price = min((candle.open, candle.high, candle.low, candle.close), key=lambda value: abs(value - price))
        return {"time": int(candle.ts // 1000), "price": float(price)}

    def _xy(self, point: dict, left: int, top: int, width: int, height: int, lo: float, hi: float) -> tuple[float, float] | None:
        rows = self._window()
        if not rows:
            return None
        slot = width / len(rows)
        origin = rows[0].ts / 1000
        if len(rows) >= 2:
            step = (rows[-1].ts - rows[0].ts) / 1000 / (len(rows) - 1)
        else:
            step = TF_MS.get(self.timeframe, 900_000) / 1000
        if step <= 0:
            step = 60
        i = (point["time"] - origin) / step
        x = left + (i + 0.5) * slot
        y = self._y(point["price"], lo, hi, top, height)
        return x, y

    def _hit(self, x: float, y: float) -> dict | None:
        left, top, width, height = self._plot()
        vol_h = int(height * 0.22)
        body_h = height - vol_h
        rows = self._window()
        if not rows:
            return None
        lo, hi = self._bounds(rows)
        for item in reversed(self.drawings):
            pts = [self._xy(point, left, top, width, body_h, lo, hi) for point in item["points"]]
            for index, pt in enumerate(pts):
                if pt and abs(pt[0] - x) <= 6 and abs(pt[1] - y) <= 6:
                    return {"id": item["id"], "which": index}
            if self._body_hit(item, pts, x, y):
                return {"id": item["id"], "which": "body"}
        return None

    def _body_hit(self, item: dict, pts: list, x: float, y: float) -> bool:
        if item["type"] == "hline" and pts and pts[0]:
            return abs(pts[0][1] - y) <= 5
        if item["type"] == "text" and pts and pts[0]:
            return abs(pts[0][0] - x) <= 48 and abs(pts[0][1] - y) <= 12
        if item["type"] in ("rect", "measure") and len(pts) == 2 and pts[0] and pts[1]:
            left = min(pts[0][0], pts[1][0])
            right = max(pts[0][0], pts[1][0])
            top = min(pts[0][1], pts[1][1])
            bottom = max(pts[0][1], pts[1][1])
            return left <= x <= right and top <= y <= bottom
        if len(pts) == 2 and pts[0] and pts[1]:
            return segment_distance(x, y, pts[0][0], pts[0][1], pts[1][0], pts[1][1]) <= 5
        return False

    def _move_shape(self, x: float, y: float) -> None:
        drag = self._shape_drag
        if not drag:
            return
        item = next((row for row in self.drawings if row["id"] == drag["id"]), None)
        now = self._point_at(x, y)
        origin = self._point_at(drag["x"], drag["y"])
        if item is None or now is None or origin is None:
            return
        if drag["which"] == "body":
            dt = now["time"] - origin["time"]
            dp = now["price"] - origin["price"]
            item["points"] = [{"time": pt["time"] + dt, "price": pt["price"] + dp} for pt in drag["points"]]
        else:
            item["points"] = [now if index == drag["which"] else dict(pt) for index, pt in enumerate(drag["points"])]

    def _paint_drawings(self, painter, left, top, width, height, lo, hi) -> None:
        items = list(self.drawings)
        if self._draft and self._draft.get("points"):
            points = list(self._draft["points"])
            if self._hover and len(points) == 1:
                points.append(self._hover)
            items.append({"id": "", "type": self._draft["type"], "points": points, "color": self.color, "text": ""})
        painter.save()
        painter.setClipRect(left, top, width, height)
        for item in items:
            self._paint_one(painter, item, left, top, width, height, lo, hi)
        painter.restore()

    def _paint_one(self, painter, item, left, top, width, height, lo, hi) -> None:
        pts = [self._xy(point, left, top, width, height, lo, hi) for point in item["points"]]
        color = QColor(item.get("color") or COLORS[0])
        pen = QPen(color, 1.6 if item.get("id") and item["id"] == self._selected else 1)
        if not item.get("id"):
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setFont(mono(10))
        kind = item["type"]
        if kind == "hline" and pts and pts[0]:
            painter.drawLine(left, int(pts[0][1]), left + width, int(pts[0][1]))
        elif kind == "hray" and pts and pts[0]:
            painter.drawLine(int(pts[0][0]), int(pts[0][1]), left + width, int(pts[0][1]))
        elif kind == "trend" and len(pts) == 2 and pts[0] and pts[1]:
            painter.drawLine(int(pts[0][0]), int(pts[0][1]), int(pts[1][0]), int(pts[1][1]))
        elif kind == "ray" and len(pts) == 2 and pts[0] and pts[1]:
            x1, y1 = ray_end(pts[0][0], pts[0][1], pts[1][0], pts[1][1], left + width, top + height, left, top)
            painter.drawLine(int(pts[0][0]), int(pts[0][1]), int(x1), int(y1))
        elif kind in ("rect", "measure") and len(pts) == 2 and pts[0] and pts[1]:
            fill = QColor(color)
            fill.setAlpha(28)
            painter.fillRect(int(min(pts[0][0], pts[1][0])), int(min(pts[0][1], pts[1][1])), int(abs(pts[1][0] - pts[0][0])), int(abs(pts[1][1] - pts[0][1])), fill)
            painter.setPen(pen)
            painter.drawRect(int(min(pts[0][0], pts[1][0])), int(min(pts[0][1], pts[1][1])), int(abs(pts[1][0] - pts[0][0])), int(abs(pts[1][1] - pts[0][1])))
            if kind == "measure":
                dp = item["points"][1]["price"] - item["points"][0]["price"]
                base = item["points"][0]["price"] or 1
                bars = abs(item["points"][1]["time"] - item["points"][0]["time"])
                step = TF_MS.get(self.timeframe, 900_000) / 1000
                painter.setPen(QColor("#E6E8EB"))
                painter.drawText(int(min(pts[0][0], pts[1][0])) + 4, int(min(pts[0][1], pts[1][1])) + 14, f"{dp:+.1f}  {dp / base * 100:+.2f}%  {int(bars / step)} 根")
        elif kind == "fib" and len(item["points"]) == 2:
            for ratio, price in fib_prices(item["points"][0]["price"], item["points"][1]["price"]):
                y = self._y(price, lo, hi, top, height)
                painter.setPen(pen)
                painter.drawLine(left, int(y), left + width, int(y))
                painter.drawText(left + 6, int(y) - 2, f"{ratio:.3f}")
        elif kind == "text" and pts and pts[0]:
            painter.setPen(color)
            painter.drawText(int(pts[0][0]) + 4, int(pts[0][1]) - 2, item.get("text") or "文字")
        if item.get("id") and item["id"] == self._selected:
            painter.setPen(QPen(color, 1))
            for pt in pts:
                if pt:
                    painter.drawRect(int(pt[0]) - 3, int(pt[1]) - 3, 6, 6)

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


def _group_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet(f"color:{TOKENS.muted};")
    return label


class ChartPanel(QWidget):
    timeframe_changed = Signal(str)
    view_changed = Signal(str)
    hline_clicked = Signal(float)
    drawings_changed = Signal(list)
    crosshair_moved = Signal(int, float)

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
        bar.addWidget(_group_label("周期"))
        self._tf_buttons: dict[str, QPushButton] = {}
        for tf in TIMEFRAMES:
            button = QPushButton(tf)
            button.setObjectName("flat")
            button.setCheckable(True)
            button.clicked.connect(lambda _=False, value=tf: self.timeframe_changed.emit(value))
            self._tf_buttons[tf] = button
            bar.addWidget(button)
        bar.addWidget(_group_label("图"))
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
        bar.addWidget(_group_label("指标"))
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
        bar.addWidget(self.ema_btn)
        bar.addWidget(self.vwap_btn)
        bar.addStretch(1)
        root.addLayout(bar)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        rail = QVBoxLayout()
        rail.setContentsMargins(0, 4, 0, 4)
        rail.setSpacing(0)
        self._tool = "cross"
        self._color = COLORS[0]
        self._drawings: list[dict] = []
        self._tool_buttons: dict[str, QPushButton] = {}
        tools = QButtonGroup(self)
        tools.setExclusive(True)
        for key, text, tip in _TOOLS:
            button = QPushButton(text)
            button.setObjectName("tool")
            button.setCheckable(True)
            button.setChecked(key == "cross")
            button.setToolTip(tip)
            button.clicked.connect(lambda _checked=False, value=key: self.set_tool(value))
            tools.addButton(button)
            self._tool_buttons[key] = button
            rail.addWidget(button)
        rail.addStretch(1)
        self.magnet_btn = QPushButton("磁铁")
        self.magnet_btn.setObjectName("tool")
        self.magnet_btn.setCheckable(True)
        self.magnet_btn.setToolTip("吸附到最近一根 K 线的开高低收")
        self.magnet_btn.clicked.connect(self._toggle_magnet)
        rail.addWidget(self.magnet_btn)
        self._color_buttons: dict[str, QPushButton] = {}
        colors = QButtonGroup(self)
        colors.setExclusive(True)
        for color in COLORS:
            chip = QPushButton("")
            chip.setObjectName("tool")
            chip.setCheckable(True)
            chip.setChecked(color == COLORS[0])
            chip.setFixedHeight(14)
            chip.setStyleSheet(f"background:{color}; border:none; min-height:8px; max-height:10px;")
            chip.clicked.connect(lambda _checked=False, value=color: self.set_color(value))
            colors.addButton(chip)
            self._color_buttons[color] = chip
            rail.addWidget(chip)
        remove = QPushButton("删除")
        remove.setObjectName("tool")
        remove.setToolTip("删除选中的画线")
        remove.clicked.connect(self.delete_selected)
        clear = QPushButton("清除")
        clear.setObjectName("tool")
        clear.setToolTip("清除这个合约上的全部画线")
        clear.clicked.connect(self.clear_drawings)
        rail.addWidget(remove)
        rail.addWidget(clear)
        body.addLayout(rail)
        self.stack = QStackedWidget()
        self.pane = CandlePane()
        self.pane.clicked.connect(self.hline_clicked)
        self.pane.drawings_changed.connect(self._from_pane)
        self.pane.crosshair.connect(self.crosshair_moved)
        self.web: WebChart | None = None
        self.stack.addWidget(self.pane)
        self.flow = FlowChart()
        self.stack.addWidget(self.flow)
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)
        self._engine = "qt"
        try:
            self.web = WebChart()
            self.web.failed.connect(self._web_failed)
            self.web.clicked.connect(self.hline_clicked)
            self.web.drawings_changed.connect(self._from_web)
            self.web.tool_changed.connect(self.set_tool)
            self.web.crosshair_moved.connect(self.crosshair_moved)
            self.stack.addWidget(self.web)
            self._engine = "web"
            self.stack.setCurrentWidget(self.web)
        except Exception:
            self._engine = "qt"
        esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        esc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        esc.activated.connect(lambda: self.set_tool("cross"))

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
        if self.web is not None:
            self.web.set_meta(symbol, self._tf)

    def set_timeframe(self, tf: str) -> None:
        self._tf = tf
        self.pane.timeframe = tf
        for key, button in self._tf_buttons.items():
            button.setChecked(key == tf)
        if self.web is not None:
            self.web.set_meta(self._symbol, tf)

    def set_flow(self, snap: dict) -> None:
        self.flow.set_snapshot(snap)

    def set_view(self, mode: str) -> None:
        self._set_view(mode)

    def view(self) -> str:
        return self._view

    def _set_view(self, mode: str) -> None:
        self._view = mode
        for key, button in self._view_buttons.items():
            button.setChecked(key == mode)
        self.view_changed.emit(mode)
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

    def set_tool(self, name: str) -> None:
        if name not in self._tool_buttons:
            name = "cross"
        if self._tool == name and self._tool_buttons[name].isChecked():
            self.pane.set_tool(name)
            if self.web is not None:
                self.web.set_tool(name)
            return
        self._tool = name
        self._tool_buttons[name].setChecked(True)
        self.pane.set_tool(name)
        if self.web is not None:
            self.web.set_tool(name)

    def focus_time(self, ts_ms: int) -> None:
        self._set_view("kline")
        if self._candles:
            target = int(ts_ms // 1000)
            index = len(self._candles) - 1
            for i, candle in enumerate(self._candles):
                if int(candle.ts // 1000) >= target:
                    index = i
                    break
            self.pane.view_count = min(120, max(len(self._candles), 1))
            self.pane.view_end = min(len(self._candles), max(self.pane.view_count, index + 15))
            self.pane.update()
        if self.web is not None:
            self.web.show_time(int(ts_ms // 1000))

    def set_color(self, color: str) -> None:
        if color not in COLORS:
            return
        self._color = color
        self.pane.set_color(color)
        if self.web is not None:
            self.web.set_color(color)

    def _toggle_magnet(self) -> None:
        on = self.magnet_btn.isChecked()
        self.pane.set_magnet(on)
        if self.web is not None:
            self.web.set_magnet(on)

    def load_drawings(self, rows: list) -> None:
        cleaned = [item for item in (clean_drawing(row) for row in rows) if item]
        self._drawings = cleaned
        self.pane.set_drawings(cleaned)
        if self.web is not None:
            self.web.set_drawings(cleaned)

    def delete_selected(self) -> None:
        if self._view == "kline" and self._engine == "web" and self.web is not None:
            self.web.remove_selected()
            return
        self.pane.remove_selected()

    def clear_drawings(self) -> None:
        self._drawings = []
        self.pane.set_drawings([])
        if self.web is not None:
            self.web.set_drawings([])
        self.drawings_changed.emit([])

    def _from_web(self, rows: list) -> None:
        self._drawings = rows
        self.pane.set_drawings(rows)
        self.drawings_changed.emit(rows)

    def _from_pane(self, rows: list) -> None:
        self._drawings = rows
        if self.web is not None:
            self.web.set_drawings(rows)
        self.drawings_changed.emit(rows)
