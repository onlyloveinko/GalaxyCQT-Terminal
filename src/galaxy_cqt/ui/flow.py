"""订单流图。足迹、TPO、盘口热力图、量分布、清算、时段量和 GEX。"""

from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget

from galaxy_cqt.shell.tokens import TOKENS
from galaxy_cqt.core.orderflow import (
    book_heatmap,
    bracket_ms_for,
    build_footprints,
    column_ms,
    cumulative_depth,
    depth_bands,
    fetch_okx_gex,
    fit_step,
    footprint_board,
    liq_heatmap,
    session_volume,
    tpo_profile,
    value_area,
    volume_by_hour,
    volume_profile,
)
from galaxy_cqt.exchanges.symbols import TF_MS, base_asset
from galaxy_cqt.ui.formatters import px, qty
from galaxy_cqt.ui.theme import mono
from galaxy_cqt.ui.viewport import apply_price_window, slice_columns

_HK = ZoneInfo("Asia/Hong_Kong")


def _lot(value: float) -> str:
    av = abs(value)
    if av >= 100:
        text = f"{value:.0f}"
    elif av >= 1:
        text = f"{value:.2f}"
    elif av >= 0.01:
        text = f"{value:.3f}"
    else:
        text = f"{value:.4f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _money(value: float) -> str:
    sign = "+" if value > 0 else "-" if value < 0 else ""
    av = abs(value)
    if av >= 1e8:
        return f"{sign}{av / 1e8:.2f}亿"
    if av >= 1e4:
        return f"{sign}{av / 1e4:.1f}万"
    return f"{sign}{av:.0f}"


def _dur(ms: int) -> str:
    ms = max(int(ms), 0)
    if ms < 60_000:
        return f"{max(ms // 1000, 1)} 秒"
    if ms < 3_600_000:
        value = ms / 60_000
        return f"{value:.0f} 分钟" if ms % 60_000 == 0 else f"{value:.1f} 分钟"
    value = ms / 3_600_000
    return f"{value:.0f} 小时" if ms % 3_600_000 == 0 else f"{value:.1f} 小时"


def _empty(painter, rect, text: str) -> None:
    painter.setPen(QColor("#8B939F"))
    painter.setFont(mono(12))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


class FlowChart(QWidget):
    """中间图的足迹、TPO 和盘口热力图。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = "footprint"
        self.snap: dict | None = None
        self._zoom = 1.0
        self._price_offset = 0.0
        self._col_shift = 0.0
        self._span = 1.0
        self._drag = None
        self._symbol = ""
        self.setMinimumHeight(80)
        self.setMinimumWidth(160)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.WheelFocus)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.update()

    def set_snapshot(self, snap: dict) -> None:
        symbol = (snap or {}).get("symbol") or ""
        if symbol != self._symbol:
            self._symbol = symbol
            self._reset_view()
        self.snap = snap
        self.update()

    def _reset_view(self) -> None:
        self._zoom = 1.0
        self._price_offset = 0.0
        self._col_shift = 0.0

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag is None:
            return
        pos = event.position()
        dx = pos.x() - self._drag.x()
        dy = pos.y() - self._drag.y()
        self._drag = pos
        self._col_shift = max(0.0, self._col_shift + dx / 56.0)
        self._price_offset += -dy / max(self.height() - 52, 1) * self._span
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        self._drag = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        self._reset_view()
        self.update()
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:
        steps = event.angleDelta().y() / 120.0 or event.angleDelta().x() / 120.0
        if steps:
            self._zoom = min(6.0, max(0.5, self._zoom * (1.12 ** steps)))
            self.update()
        event.accept()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(TOKENS.canvas))
        painter.setFont(mono(11))
        snap = self.snap or {}
        if self.mode == "heat":
            self._heat(painter, snap)
        elif self.mode == "tpo":
            self._tpo(painter, snap)
        else:
            self._footprint(painter, snap)

    def _footprint(self, painter, snap) -> None:
        trades = [item for item in (snap.get("trades") or []) if item.price > 0 and item.size > 0 and item.ts > 0]
        if len(trades) < 2:
            _empty(painter, self.rect(), "正在回补公开逐笔。足迹只画真实成交，不用 K 线猜买卖。")
            return
        trades.sort(key=lambda item: item.ts)
        span = trades[-1].ts - trades[0].ts
        step_ms = column_ms(span)
        last = snap.get("last") or trades[-1].price
        prices = [item.price for item in trades]
        step = fit_step(min(prices), max(prices), last, rows=28)
        bars = build_footprints(trades, step_ms, step, limit=180)
        bars = slice_columns(bars, max(4, int(round(24 / self._zoom))), self._col_shift)
        levels = volume_profile(trades, step)
        poc, va_low, va_high = value_area(levels, 0.70)
        title = f"足迹  {_dur(step_ms)}一列  覆盖 {_dur(span)}  主动买 × 主动卖"
        self._ladder(painter, bars, step, levels, poc, va_low, va_high, last, title)

    def _tpo(self, painter, snap) -> None:
        trades = [item for item in (snap.get("trades") or []) if item.price > 0 and item.ts > 0]
        if len(trades) < 2:
            _empty(painter, self.rect(), "正在回补公开逐笔。TPO 的字母只来自真实成交。")
            return
        trades.sort(key=lambda item: item.ts)
        span = trades[-1].ts - trades[0].ts
        last = snap.get("last") or trades[-1].price
        prices = [item.price for item in trades]
        step = fit_step(min(prices), max(prices), last, rows=32)
        bracket = bracket_ms_for(span)
        profile = tpo_profile(trades, step, bracket_ms=bracket)
        if not profile.rows:
            _empty(painter, self.rect(), "TPO 还没有价格档")
            return
        rows = profile.rows
        if len(rows) > 36:
            mid = min(range(len(rows)), key=lambda i: abs(rows[i].price - last))
            rows = rows[max(0, mid - 18) : mid + 18]
        title = f"TPO  括号 {_dur(bracket)}  {profile.brackets} 段  POC {px(profile.poc)}  VAH {px(profile.va_high)}  VAL {px(profile.va_low)}"
        self._tpo_rows(painter, rows, profile, last, title)

    def _heat(self, painter, snap) -> None:
        books = snap.get("books") or []
        if len(books) < 2:
            _empty(painter, self.rect(), "盘口热力图等待快照。约两秒一列，只含当前档位。")
            return
        grid = book_heatmap(books, columns=36, rows=28)
        if not grid.values or len(grid.prices) < 2:
            _empty(painter, self.rect(), "盘口热力图还没有挂单")
            return
        frame = self._frame(profile=False)
        lo, hi = grid.prices[0], grid.prices[-1]
        if hi <= lo:
            hi = lo + 1
        data_lo, data_hi = lo, hi
        lo, hi, self._span = apply_price_window(lo, hi, self._zoom, self._price_offset)
        peak = max((value for column in grid.values for value in column), default=0) or 1
        painter.setPen(QColor("#8B939F"))
        painter.setFont(mono(11))
        painter.drawText(8, 16, "盘口热力图  越亮挂单越多  " + grid.note)
        self._grid(painter, frame, lo, hi)
        cols = len(grid.values)
        slot = frame["plot_w"] / cols
        price_step = (data_hi - data_lo) / max(len(grid.prices) - 1, 1)

        def y_of(price: float) -> float:
            return frame["top"] + (hi - price) / (hi - lo) * frame["plot_h"]

        for c, column in enumerate(grid.values):
            for r, value in enumerate(column):
                if value <= 0:
                    continue
                y1 = y_of(grid.prices[r] + price_step / 2)
                y2 = y_of(grid.prices[r] - price_step / 2)
                top_y = min(y1, y2)
                height = max(abs(y2 - y1), 2)
                if top_y > frame["top"] + frame["plot_h"] or top_y + height < frame["top"]:
                    continue
                alpha = int(70 + 185 * (value / peak) ** 0.45)
                painter.fillRect(int(frame["left"] + c * slot), int(top_y), max(int(slot), 2), int(height), QColor(76, 154, 255, alpha))
        self._axis(painter, frame, lo, hi, snap.get("last") or hi)
        painter.setPen(QColor("#6B7380"))
        painter.setFont(mono(10))
        if grid.times:
            for index in (0, len(grid.times) // 2, len(grid.times) - 1):
                stamp = datetime.fromtimestamp(grid.times[index] / 1000, tz=_HK).strftime("%H:%M:%S")
                x = frame["left"] + index * slot
                painter.drawText(int(x), self.height() - 16, 64, 14, Qt.AlignmentFlag.AlignLeft, stamp)

    def _ladder(self, painter, bars, step, levels, poc, va_low, va_high, last, title: str) -> None:
        prices = [cell.price for bar in bars for cell in bar.cells]
        if not prices:
            _empty(painter, self.rect(), "足迹还没有价位")
            return
        lo = min(prices) - step
        hi = max(prices) + step
        if hi <= lo:
            hi = lo + step
        lo, hi, self._span = apply_price_window(lo, hi, self._zoom, self._price_offset)
        frame = self._frame(profile=True)
        painter.setPen(QColor("#8B939F"))
        painter.setFont(mono(11))
        painter.drawText(8, 16, title)
        self._grid(painter, frame, lo, hi)
        self._va_band(painter, frame, lo, hi, va_low, va_high)
        self._hline(painter, frame, lo, hi, poc, "#D4A017", "POC")
        self._hline(painter, frame, lo, hi, va_high, "#6B7380", "VAH")
        self._hline(painter, frame, lo, hi, va_low, "#6B7380", "VAL")
        slot = frame["plot_w"] / max(len(bars), 1)
        peak = max((cell.total for bar in bars for cell in bar.cells), default=1) or 1

        def y_of(price: float) -> float:
            return frame["top"] + (hi - price) / (hi - lo) * frame["plot_h"]

        for index, bar in enumerate(bars):
            x = frame["left"] + index * slot
            if bar.high and bar.low:
                painter.setPen(QPen(QColor("#6B7380"), 1))
                painter.drawLine(int(x + slot / 2), int(y_of(bar.high)), int(x + slot / 2), int(y_of(bar.low)))
            for cell in bar.cells:
                y1 = y_of(cell.price + step / 2)
                y2 = y_of(cell.price - step / 2)
                weight = min(cell.total / peak, 1)
                alpha = int(55 + 185 * weight)
                color = QColor(61, 220, 151, alpha) if cell.delta >= 0 else QColor(240, 97, 109, alpha)
                painter.fillRect(int(x) + 1, int(min(y1, y2)), max(int(slot) - 2, 1), max(int(abs(y2 - y1)) - 1, 1), color)
                if slot >= 46 and abs(y2 - y1) >= 14:
                    painter.setPen(QColor(TOKENS.canvas))
                    painter.setFont(mono(9))
                    painter.drawText(int(x), int(min(y1, y2)), int(slot), int(abs(y2 - y1)), Qt.AlignmentFlag.AlignCenter, f"{_lot(cell.buy)}×{_lot(cell.sell)}")
            if slot >= 36:
                painter.setFont(mono(9))
                painter.setPen(QColor("#3DDC97") if bar.delta >= 0 else QColor("#F0616D"))
                painter.drawText(int(x), int(frame["top"] + frame["plot_h"]) + 1, int(slot), 12, Qt.AlignmentFlag.AlignCenter, _lot(bar.delta))
            if slot >= 48 or index % 2 == 0:
                painter.setPen(QColor("#6B7380"))
                painter.setFont(mono(9))
                stamp = datetime.fromtimestamp(bar.ts / 1000, tz=_HK).strftime("%H:%M:%S" if slot >= 52 else "%H:%M")
                painter.drawText(int(x), self.height() - 14, int(slot), 12, Qt.AlignmentFlag.AlignCenter, stamp)
        self._profile_rail(painter, frame, levels, poc, lo, hi)
        self._axis(painter, frame, lo, hi, last)

    def _tpo_rows(self, painter, rows, profile, last, title: str) -> None:
        frame = self._frame(profile=False)
        lo = rows[0].price
        hi = rows[-1].price
        pad = max((hi - lo) * 0.04, abs(last) * 0.0001)
        lo, hi = lo - pad, hi + pad
        if hi <= lo:
            hi = lo + 1
        lo, hi, self._span = apply_price_window(lo, hi, self._zoom, self._price_offset)
        painter.setPen(QColor("#8B939F"))
        painter.setFont(mono(11))
        painter.drawText(8, 16, title)
        self._grid(painter, frame, lo, hi)
        self._va_band(painter, frame, lo, hi, profile.va_low, profile.va_high)
        self._hline(painter, frame, lo, hi, profile.poc, "#D4A017", "POC")
        self._hline(painter, frame, lo, hi, profile.va_high, "#6B7380", "VAH")
        self._hline(painter, frame, lo, hi, profile.va_low, "#6B7380", "VAL")
        row_h = frame["plot_h"] / max(len(rows), 1)
        gutter = 70

        def y_of(price: float) -> float:
            return frame["top"] + (hi - price) / (hi - lo) * frame["plot_h"]

        for row in rows:
            y = y_of(row.price)
            cell_w = min(14, max((frame["plot_w"] - gutter) / max(len(row.letters), 1), 8))
            for index, letter in enumerate(row.letters):
                x = frame["left"] + gutter + index * cell_w
                if x > frame["left"] + frame["plot_w"] - 4:
                    break
                block = QColor("#2A2412") if abs(row.price - profile.poc) <= 1e-9 else QColor("#1C2128")
                painter.fillRect(int(x) + 1, int(y - row_h + 2), max(int(cell_w) - 2, 4), max(int(row_h) - 3, 4), block)
                painter.setPen(QColor("#D4A017") if row.count >= 3 else QColor("#E6E8EB"))
                painter.setFont(mono(9))
                painter.drawText(int(x), int(y - row_h), int(cell_w), int(row_h), Qt.AlignmentFlag.AlignCenter, letter)
        self._axis(painter, frame, lo, hi, last)

    def _frame(self, profile: bool) -> dict:
        profile_w = 96 if profile else 0
        left, top = 4, 24
        right = 72 + profile_w
        bottom = 28
        plot_w = max(self.width() - left - right, 1)
        plot_h = max(self.height() - top - bottom, 1)
        return {"left": left, "top": top, "plot_w": plot_w, "plot_h": plot_h, "profile_w": profile_w, "axis_x": left + plot_w + profile_w}

    def _y(self, frame, lo, hi, price: float) -> float:
        return frame["top"] + (hi - price) / (hi - lo) * frame["plot_h"]

    def _grid(self, painter, frame, lo, hi) -> None:
        painter.setPen(QColor("#161A20"))
        for index in range(1, 6):
            price = lo + (hi - lo) * index / 6
            y = int(self._y(frame, lo, hi, price))
            painter.drawLine(frame["left"], y, frame["left"] + frame["plot_w"], y)

    def _va_band(self, painter, frame, lo, hi, va_low, va_high) -> None:
        if va_high <= va_low:
            return
        y1 = self._y(frame, lo, hi, va_high)
        y2 = self._y(frame, lo, hi, va_low)
        painter.fillRect(frame["left"], int(min(y1, y2)), frame["plot_w"], max(int(abs(y2 - y1)), 1), QColor(212, 160, 23, 18))

    def _hline(self, painter, frame, lo, hi, price, color: str, label: str) -> None:
        if price <= 0 or not (lo <= price <= hi):
            return
        y = int(self._y(frame, lo, hi, price))
        pen = QPen(QColor(color))
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawLine(frame["left"], y, frame["left"] + frame["plot_w"], y)
        painter.setPen(QColor(color))
        painter.setFont(mono(9))
        painter.drawText(frame["left"] + frame["plot_w"] - 36, y - 11, 34, 12, Qt.AlignmentFlag.AlignRight, label)

    def _axis(self, painter, frame, lo, hi, last: float) -> None:
        painter.setFont(mono(10))
        x = frame["axis_x"]
        for index in range(7):
            price = lo + (hi - lo) * index / 6
            y = int(self._y(frame, lo, hi, price))
            painter.setPen(QColor("#8B939F"))
            painter.drawText(x + 4, y - 7, 64, 14, Qt.AlignmentFlag.AlignLeft, px(price))
        if lo <= last <= hi:
            y = int(self._y(frame, lo, hi, last))
            painter.fillRect(x, y - 8, 68, 16, QColor("#D4A017"))
            painter.setPen(QColor(TOKENS.canvas))
            painter.drawText(x + 2, y - 8, 64, 16, Qt.AlignmentFlag.AlignVCenter, px(last))

    def _profile_rail(self, painter, frame, levels, poc, lo, hi) -> None:
        if not levels or frame["profile_w"] <= 0:
            return
        rail_x = frame["left"] + frame["plot_w"]
        painter.fillRect(rail_x, frame["top"], frame["profile_w"], frame["plot_h"], QColor("#111418"))
        shown = [level for level in levels if lo <= level.price <= hi]
        peak = max((level.total for level in shown), default=1) or 1
        for level in shown:
            y1 = self._y(frame, lo, hi, level.price + (hi - lo) / 80)
            y2 = self._y(frame, lo, hi, level.price - (hi - lo) / 80)
            height = max(int(abs(y2 - y1)) - 1, 2)
            width = int((frame["profile_w"] - 8) * level.total / peak)
            color = QColor("#D4A017") if abs(level.price - poc) <= 1e-9 else QColor("#3DDC97") if level.delta >= 0 else QColor("#F0616D")
            painter.fillRect(rail_x + 2, int(min(y1, y2)), width, height, color)


class ProfileStrip(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.snap: dict | None = None
        self.setMinimumWidth(150)
        self.setMaximumWidth(190)

    def set_snapshot(self, snap: dict) -> None:
        self.snap = snap
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#111418"))
        painter.setFont(mono(11))
        trades = (self.snap or {}).get("trades") or []
        if len(trades) < 2:
            _empty(painter, self.rect(), "量分布")
            return
        last = (self.snap or {}).get("last") or trades[-1].price
        prices = [trade.price for trade in trades if trade.price > 0]
        step = fit_step(min(prices), max(prices), last, rows=16)
        levels = volume_profile(trades, step)
        poc, va_low, va_high = value_area(levels, 0.70)
        painter.setPen(QColor("#8B939F"))
        painter.drawText(6, 14, f"量分布  POC {px(poc)}")
        show = levels[-36:] if len(levels) > 36 else levels
        if not show:
            return
        peak = max(level.total for level in show) or 1
        height = max(self.height() - 36, 1)
        row_h = min(14, height / len(show))
        top = 20 + max(height - row_h * len(show), 0) / 2
        width = self.width() - 8
        for index, level in enumerate(reversed(show)):
            y = top + index * row_h
            if va_low <= level.price <= va_high:
                painter.fillRect(0, int(y), self.width(), max(int(row_h), 1), QColor("#161A20"))
            buy_w = int(width * 0.48 * level.buy / peak)
            sell_w = int(width * 0.48 * level.sell / peak)
            mid = self.width() // 2
            painter.fillRect(mid, int(y) + 1, buy_w, max(int(row_h) - 2, 1), QColor("#3DDC97"))
            painter.fillRect(mid - sell_w, int(y) + 1, sell_w, max(int(row_h) - 2, 1), QColor("#F0616D"))
            if abs(level.price - poc) < 1e-9:
                painter.setPen(QPen(QColor("#D4A017")))
                painter.drawLine(4, int(y + row_h / 2), self.width() - 4, int(y + row_h / 2))
        painter.setPen(QColor("#8B939F"))
        painter.drawText(6, self.height() - 6, f"VA {px(va_low)}–{px(va_high)}")


class OrderFlowRail(QWidget):
    """图右侧的足迹。每一列是一根 K 线拆开的主动卖 × 主动买，不是一根合计柱。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.snap: dict | None = None
        self._zoom = 1.0
        self._price_offset = 0.0
        self._col_shift = 0.0
        self._span = 1.0
        self._drag = None
        self._symbol = ""
        self.setMinimumWidth(96)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.WheelFocus)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def set_snapshot(self, snap: dict) -> None:
        symbol = (snap or {}).get("symbol") or ""
        if symbol != self._symbol:
            self._symbol = symbol
            self._zoom = 1.0
            self._price_offset = 0.0
            self._col_shift = 0.0
        self.snap = snap
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag is None:
            return
        pos = event.position()
        dx = pos.x() - self._drag.x()
        dy = pos.y() - self._drag.y()
        self._drag = pos
        self._col_shift = max(0.0, self._col_shift + dx / 64.0)
        self._price_offset += -dy / max(self.height() - 56, 1) * self._span
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        self._drag = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        self._zoom = 1.0
        self._price_offset = 0.0
        self._col_shift = 0.0
        self.update()
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:
        steps = event.angleDelta().y() / 120.0 or event.angleDelta().x() / 120.0
        if steps:
            self._zoom = min(6.0, max(0.5, self._zoom * (1.12 ** steps)))
            self.update()
        event.accept()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(TOKENS.canvas))
        trades = [item for item in ((self.snap or {}).get("trades") or []) if item.price > 0 and item.size > 0 and item.ts > 0]
        if len(trades) < 2:
            _empty(painter, self.rect(), "订单流在图右侧。正在回补逐笔，凑够多列才画。")
            return
        columns = max(4, min(12, int((self.width() - 70) / 72)))
        visible = max(3, int(round(columns / self._zoom)))
        bars, step, step_ms = footprint_board(trades, columns=max(visible + 24, 36), rows=max(12, int(16 * self._zoom)))
        bars = slice_columns(bars, visible, self._col_shift)
        if len(bars) < 2 or step <= 0:
            _empty(painter, self.rect(), "逐笔还挤在同一时刻，订单流需要多列。")
            return
        last = (self.snap or {}).get("last") or bars[-1].close
        self._paint_board(painter, bars, step, step_ms, last)

    def _paint_board(self, painter, bars, step: float, step_ms: int, last: float) -> None:
        prices = [cell.price for bar in bars for cell in bar.cells]
        lo = min(prices) - step
        hi = max(prices) + step
        if hi <= lo:
            hi = lo + step
        lo, hi, self._span = apply_price_window(lo, hi, self._zoom, self._price_offset)
        span = bars[-1].ts - bars[0].ts
        painter.setPen(QColor("#8B939F"))
        painter.setFont(mono(11))
        painter.drawText(8, 16, f"订单流  卖 × 买  {len(bars)} 列  {_dur(step_ms)}一列  覆盖 {_dur(max(span, step_ms))}")
        left, top, bottom, axis = 6, 24, 32, 62
        plot_w = max(self.width() - left - axis, 1)
        plot_h = max(self.height() - top - bottom, 1)
        slot = plot_w / len(bars)
        peak = max((max(cell.buy, cell.sell) for bar in bars for cell in bar.cells), default=1) or 1

        def y_of(price: float) -> float:
            return top + (hi - price) / (hi - lo) * plot_h

        painter.setPen(QColor("#161A20"))
        for index in range(1, 5):
            y = int(y_of(lo + (hi - lo) * index / 5))
            painter.drawLine(left, y, left + int(plot_w), y)
        for index, bar in enumerate(bars):
            x = left + index * slot
            cells = {round(cell.price / step) * step: cell for cell in bar.cells}
            poc_price = max(bar.cells, key=lambda cell: cell.total).price if bar.cells else 0
            if bar.high and bar.low:
                painter.setPen(QPen(QColor("#6B7380"), 1))
                painter.drawLine(int(x + slot / 2), int(y_of(bar.high)), int(x + slot / 2), int(y_of(bar.low)))
            for cell in bar.cells:
                y1 = y_of(cell.price + step / 2)
                y2 = y_of(cell.price - step / 2)
                top_y = int(min(y1, y2))
                height = max(int(abs(y2 - y1)) - 1, 1)
                sell_key = round((cell.price - step) / step) * step
                buy_key = round((cell.price + step) / step) * step
                sell_below = cells.get(sell_key).sell if cells.get(sell_key) else 0.0
                buy_above = cells.get(buy_key).buy if cells.get(buy_key) else 0.0
                buy_hot = sell_below > 0 and cell.buy >= sell_below * 3
                sell_hot = buy_above > 0 and cell.sell >= buy_above * 3
                half = max(int(slot / 2) - 1, 1)
                sell_a = int(36 + 180 * min(cell.sell / peak, 1))
                buy_a = int(36 + 180 * min(cell.buy / peak, 1))
                painter.fillRect(int(x) + 1, top_y, half, height, QColor(240, 97, 109, sell_a if cell.sell else 18))
                painter.fillRect(int(x) + 1 + half, top_y, half, height, QColor(61, 220, 151, buy_a if cell.buy else 18))
                if sell_hot or buy_hot:
                    painter.setPen(QPen(QColor("#F0616D" if sell_hot and not buy_hot else "#3DDC97"), 1))
                    painter.drawRect(int(x) + 1, top_y, max(int(slot) - 3, 1), height)
                if abs(cell.price - poc_price) <= step * 0.51:
                    painter.setPen(QPen(QColor("#D4A017"), 1))
                    painter.drawRect(int(x) + 1, top_y, max(int(slot) - 3, 1), height)
                if slot >= 56 and height >= 12:
                    painter.setFont(mono(8))
                    painter.setPen(QColor("#F0616D"))
                    painter.drawText(int(x) + 2, top_y, half - 2, height, Qt.AlignmentFlag.AlignCenter, _lot(cell.sell))
                    painter.setPen(QColor("#3DDC97"))
                    painter.drawText(int(x) + half, top_y, half - 2, height, Qt.AlignmentFlag.AlignCenter, _lot(cell.buy))
            painter.setFont(mono(9))
            painter.setPen(QColor("#3DDC97") if bar.delta >= 0 else QColor("#F0616D"))
            painter.drawText(int(x), top + plot_h + 1, int(slot), 12, Qt.AlignmentFlag.AlignCenter, _lot(bar.delta))
            painter.setPen(QColor("#6B7380"))
            stamp = datetime.fromtimestamp(bar.ts / 1000, tz=_HK).strftime("%H:%M:%S" if slot >= 70 else "%H:%M")
            painter.drawText(int(x), self.height() - 16, int(slot), 12, Qt.AlignmentFlag.AlignCenter, stamp)
        painter.setFont(mono(9))
        for index in range(6):
            price = lo + (hi - lo) * index / 5
            y = int(y_of(price))
            painter.setPen(QColor("#8B939F"))
            painter.drawText(left + int(plot_w) + 4, y - 7, 56, 14, Qt.AlignmentFlag.AlignLeft, px(price))
        if lo <= last <= hi:
            y = int(y_of(last))
            painter.fillRect(left + int(plot_w) + 2, y - 8, 56, 16, QColor("#D4A017"))
            painter.setPen(QColor(TOKENS.canvas))
            painter.drawText(left + int(plot_w) + 4, y - 8, 54, 16, Qt.AlignmentFlag.AlignVCenter, px(last))


class _Canvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.snap: dict | None = None
        self.extra = None

    def set_snapshot(self, snap: dict) -> None:
        self.snap = snap
        self.update()


class LiqCanvas(_Canvas):
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(TOKENS.canvas))
        painter.setFont(mono(11))
        liqs = (self.snap or {}).get("liqs") or []
        if not liqs:
            _empty(painter, self.rect(), "清算热力图等待强平推送。卖出是多头被平，买入是空头被平。")
            return
        grid = liq_heatmap(liqs)
        if not grid.values:
            _empty(painter, self.rect(), grid.note or "还没有强平")
            return
        peak = max((abs(value) for column in grid.values for value in column), default=0) or 1
        long_qty = sum(item.size for item in liqs if item.side == "sell")
        short_qty = sum(item.size for item in liqs if item.side == "buy")
        painter.setPen(QColor("#8B939F"))
        painter.drawText(8, 16, f"清算  多头 {qty(long_qty)}  空头 {qty(short_qty)}  {grid.note}")
        left, top = 8, 22
        width, height = max(self.width() - 16, 1), max(self.height() - 28, 1)
        cols, rows = len(grid.values), len(grid.prices)
        cw, rh = width / cols, height / max(rows, 1)
        for c, column in enumerate(grid.values):
            for r, value in enumerate(column):
                if value == 0:
                    continue
                alpha = int(40 + 190 * min(abs(value) / peak, 1))
                color = QColor(61, 220, 151, alpha) if value > 0 else QColor(240, 97, 109, alpha)
                y = top + (rows - 1 - r) * rh
                painter.fillRect(int(left + c * cw), int(y), max(int(cw) - 1, 1), max(int(rh) - 1, 1), color)


class SessionCanvas(_Canvas):
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(TOKENS.canvas))
        painter.setFont(mono(11))
        trades = (self.snap or {}).get("trades") or []
        if not trades:
            _empty(painter, self.rect(), "时段成交量等待逐笔。按香港时间。")
            return
        hours = volume_by_hour(trades)
        sessions = session_volume(trades)
        peak = max((buy + sell for _h, buy, sell in hours), default=0) or 1
        painter.setPen(QColor("#8B939F"))
        text = "  ".join(f"{name} {_money(buy + sell)}" for name, buy, sell in sessions)
        painter.drawText(8, 16, "时段成交额  " + text)
        left, top = 8, 24
        width = max(self.width() - 16, 1)
        height = max(self.height() - 42, 1)
        slot = width / 24
        for hour, buy, sell in hours:
            total = buy + sell
            if total <= 0:
                continue
            bar_h = height * total / peak
            x = left + hour * slot
            y = top + height - bar_h
            buy_h = bar_h * buy / total
            painter.fillRect(int(x) + 1, int(y), max(int(slot) - 2, 1), int(buy_h), QColor("#3DDC97"))
            painter.fillRect(int(x) + 1, int(y + buy_h), max(int(slot) - 2, 1), int(bar_h - buy_h), QColor("#F0616D"))
            painter.setPen(QColor("#6B7380"))
            painter.drawText(int(x), self.height() - 16, int(slot), 14, Qt.AlignmentFlag.AlignCenter, f"{hour:02d}")


class DepthCanvas(_Canvas):
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(TOKENS.canvas))
        painter.setFont(mono(12))
        book = (self.snap or {}).get("book")
        last = (self.snap or {}).get("last") or 0
        bands = depth_bands(book, last)
        if not bands:
            _empty(painter, self.rect(), "深度等待盘口")
            return
        painter.setPen(QColor("#8B939F"))
        saturated = len({(round(bid, 6), round(ask, 6)) for _pct, bid, ask, _imb in bands}) == 1
        capped = len(bands) >= 2 and bands[-1][1:3] == bands[-2][1:3]
        extra = "  公开档位都在最窄带内" if saturated else "  更宽带已到公开盘口边缘" if capped else ""
        painter.drawText(8, 16, "订单簿深度  买量 / 卖量 / 不平衡" + extra)
        y = 36
        for pct, bid, ask, imbalance in bands:
            painter.setPen(QColor("#C5CAD3"))
            painter.drawText(8, y, f"{pct * 100:.2f}%")
            painter.setPen(QColor("#3DDC97"))
            painter.drawText(70, y, qty(bid))
            painter.setPen(QColor("#F0616D"))
            painter.drawText(150, y, qty(ask))
            painter.setPen(QColor("#D4A017" if abs(imbalance) > 0.2 else "#E6E8EB"))
            painter.drawText(240, y, f"{imbalance * 100:+.1f}%")
            y += 18
        bids, asks = cumulative_depth(book)
        if not bids or not asks:
            return
        top = y + 8
        height = max(self.height() - top - 8, 20)
        width = max(self.width() - 16, 1)
        peak = max([size for _p, size in bids + asks] or [1])
        lo = min(bids[-1][0], asks[0][0])
        hi = max(bids[0][0], asks[-1][0])
        if hi <= lo:
            return

        def xy(price, size):
            return 8 + (price - lo) / (hi - lo) * width, top + height - size / peak * height

        painter.setPen(QPen(QColor("#3DDC97")))
        points = [xy(price, size) for price, size in reversed(bids)]
        for a, b in zip(points, points[1:]):
            painter.drawLine(int(a[0]), int(a[1]), int(b[0]), int(b[1]))
        painter.setPen(QPen(QColor("#F0616D")))
        points = [xy(price, size) for price, size in asks]
        for a, b in zip(points, points[1:]):
            painter.drawLine(int(a[0]), int(a[1]), int(b[0]), int(b[1]))


class GexCanvas(_Canvas):
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(TOKENS.canvas))
        painter.setFont(mono(11))
        book = self.extra
        if book is None:
            _empty(painter, self.rect(), self.snap.get("_gex_note") if self.snap else "GEX 读取 OKX 期权链")
            return
        if not book.strikes:
            _empty(painter, self.rect(), "这条期权链没有可计算的持仓")
            return
        spot = book.spot
        near = [row for row in book.strikes if spot * 0.85 <= row.strike <= spot * 1.15]
        near.sort(key=lambda row: abs(row.strike - spot))
        show = sorted(near[:12] or book.strikes[:12], key=lambda row: row.strike)
        flip = f"翻转 {px(book.flip)}" if book.flip else "未见翻转"
        painter.setPen(QColor("#8B939F"))
        painter.drawText(
            8,
            16,
            f"GEX {_money(book.net)}  {flip}  看涨墙 {px(book.call_wall)}  看跌墙 {px(book.put_wall)}  {book.source}  做市商空头假设",
        )
        peak = max((abs(row.net) for row in show), default=1) or 1
        height = max(self.height() - 36, 1)
        row_h = min(18, height / max(len(show), 1))
        top = 22 + max(height - row_h * len(show), 0) / 2
        gutter = 78
        mid = gutter + max(self.width() - gutter - 8, 1) // 2
        span = max(self.width() - mid - 8, 1)
        for index, row in enumerate(reversed(show)):
            y = top + index * row_h
            bar = int(span * abs(row.net) / peak)
            color = QColor("#3DDC97") if row.net >= 0 else QColor("#F0616D")
            if row.net >= 0:
                painter.fillRect(mid, int(y) + 1, bar, max(int(row_h) - 2, 1), color)
            else:
                painter.fillRect(mid - bar, int(y) + 1, bar, max(int(row_h) - 2, 1), color)
            label = f"{row.strike:,.0f}" if row.strike >= 100 else px(row.strike)
            painter.setPen(QColor("#D4A017" if abs(row.strike - spot) / spot < 0.01 else "#C5CAD3"))
            painter.drawText(6, int(y), gutter - 8, int(row_h), Qt.AlignmentFlag.AlignVCenter, label)


class _GexJob(QThread):
    finished_book = Signal(object, str)

    def __init__(self, base: str, spot: float, parent=None):
        super().__init__(parent)
        self.base = base
        self.spot = spot

    def run(self) -> None:
        try:
            book = fetch_okx_gex(self.base, self.spot)
            self.finished_book.emit(book, "")
        except Exception as exc:
            self.finished_book.emit(None, str(exc))


class FlowBoard(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._snap: dict = {}
        self._job: _GexJob | None = None
        self._gex_key = ""
        self._gex = None
        self._gex_retry_at = 0.0
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(6, 2, 6, 2)
        self.pick = QComboBox()
        self.pick.addItems(["清算热力图", "时段成交量", "GEX", "深度"])
        self.note = QLabel("订单流用本机收到的逐笔、盘口和强平。GEX 来自 OKX 期权，不是永续持仓。")
        self.note.setStyleSheet("color:#8B939F;")
        bar.addWidget(self.pick)
        bar.addWidget(self.note, 1)
        root.addLayout(bar)
        self.liq = LiqCanvas()
        self.session = SessionCanvas()
        self.gex = GexCanvas()
        self.depth = DepthCanvas()
        self.stack = QStackedWidget()
        for widget in (self.liq, self.session, self.gex, self.depth):
            self.stack.addWidget(widget)
        self.pick.currentIndexChanged.connect(self.stack.setCurrentIndex)
        root.addWidget(self.stack, 1)

    def set_snapshot(self, snap: dict) -> None:
        self._snap = dict(snap)
        self._snap["_gex_note"] = self.note.text()
        for widget in (self.liq, self.session, self.depth):
            widget.set_snapshot(self._snap)
        self.gex.extra = self._gex
        self.gex.set_snapshot(self._snap)
        self._maybe_gex()

    def _maybe_gex(self) -> None:
        symbol = self._snap.get("symbol") or ""
        spot = float(self._snap.get("last") or 0)
        if not symbol or spot <= 0:
            return
        base = base_asset(symbol)
        if self._job is not None and self._job.isRunning():
            return
        if time.monotonic() < self._gex_retry_at:
            return
        # 现货变了 0.5% 或换了币种才重拉，避免每秒打期权接口。
        if self._gex is not None and self._gex_key.startswith(base + ":") and abs(self._gex.spot - spot) / spot < 0.005:
            return
        self._gex_key = f"{base}:{int(spot)}"
        self._gex_retry_at = time.monotonic() + 25
        self._job = _GexJob(base, spot, self)
        self._job.finished_book.connect(self._gex_done)
        self._job.start()

    def stop(self) -> None:
        job = self._job
        if job is not None and job.isRunning():
            job.wait(1500)

    def _gex_done(self, book, error: str) -> None:
        if error:
            self.note.setText(error)
            self._gex = None
            self._gex_retry_at = time.monotonic() + 25
        else:
            self._gex = book
            flip = px(book.flip) if book.flip else "—"
            self.note.setText(f"GEX {_money(book.net)}  翻转 {flip}  {book.source}。假设做市商空头，不是交易所公布值。")
        self.gex.extra = self._gex
        self.gex.update()
