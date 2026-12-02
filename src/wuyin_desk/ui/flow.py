"""订单流图。足迹、TPO、盘口热力图、量分布、清算、时段量和 GEX。"""

from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget

from wuyin_desk.core.orderflow import (
    book_heatmap,
    build_footprints,
    cumulative_depth,
    depth_bands,
    fetch_okx_gex,
    fit_step,
    liq_heatmap,
    session_volume,
    tpo_profile,
    value_area,
    volume_by_hour,
    volume_profile,
)
from wuyin_desk.exchanges.symbols import TF_MS, base_asset
from wuyin_desk.ui.formatters import px, qty
from wuyin_desk.ui.theme import mono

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
        self.setMinimumHeight(240)

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.update()

    def set_snapshot(self, snap: dict) -> None:
        self.snap = snap
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0A0C0F"))
        painter.setFont(mono(11))
        snap = self.snap or {}
        if self.mode == "heat":
            self._heat(painter, snap)
        elif self.mode == "tpo":
            self._tpo(painter, snap)
        else:
            self._footprint(painter, snap)

    def _footprint(self, painter, snap) -> None:
        trades = snap.get("trades") or []
        if len(trades) < 2:
            _empty(painter, self.rect(), "足迹等待逐笔。只统计本机收到的成交，不回补历史。")
            return
        last = snap.get("last") or trades[-1].price
        prices = [trade.price for trade in trades if trade.price > 0]
        step = fit_step(min(prices), max(prices), last, rows=18)
        tf = TF_MS.get(snap.get("timeframe") or "15m", 900_000)
        bars = build_footprints(trades, tf, step, limit=12)
        self._columns(painter, bars, step, "足迹  买绿卖红  格内是主动买 × 主动卖")

    def _tpo(self, painter, snap) -> None:
        trades = snap.get("trades") or []
        if len(trades) < 2:
            _empty(painter, self.rect(), "TPO 等待逐笔。每 30 分钟一个字母。")
            return
        last = snap.get("last") or trades[-1].price
        prices = [trade.price for trade in trades if trade.price > 0]
        step = fit_step(min(prices), max(prices), last, rows=12)
        profile = tpo_profile(trades, step)
        if not profile.rows:
            _empty(painter, self.rect(), "TPO 还没有价格档")
            return
        rows = profile.rows
        if len(rows) > 28:
            mid = min(range(len(rows)), key=lambda i: abs(rows[i].price - last))
            rows = rows[max(0, mid - 14) : mid + 14]
        height = max(self.height() - 36, 1)
        row_h = min(16, height / max(len(rows), 1))
        top = 22 + max(height - row_h * len(rows), 0) / 2
        painter.setPen(QColor("#8B939F"))
        painter.drawText(8, 16, f"TPO  {profile.brackets} 段  POC {px(profile.poc)}  VA {px(profile.va_low)}–{px(profile.va_high)}")
        for index, row in enumerate(reversed(rows)):
            y = top + index * row_h
            if profile.va_low <= row.price <= profile.va_high:
                painter.fillRect(0, int(y), self.width(), max(int(row_h) - 1, 1), QColor("#161A20"))
            if abs(row.price - profile.poc) < 1e-9:
                painter.fillRect(0, int(y), 4, max(int(row_h) - 1, 1), QColor("#D4A017"))
            painter.setPen(QColor("#E6E8EB"))
            painter.drawText(8, int(y), 72, int(row_h), Qt.AlignmentFlag.AlignVCenter, px(row.price))
            color = "#D4A017" if row.count >= 3 else "#C5CAD3"
            painter.setPen(QColor(color))
            painter.drawText(84, int(y), self.width() - 90, int(row_h), Qt.AlignmentFlag.AlignVCenter, row.letters)

    def _heat(self, painter, snap) -> None:
        books = snap.get("books") or []
        if len(books) < 2:
            _empty(painter, self.rect(), "盘口热力图等待快照。约两秒一列，只含当前档位。")
            return
        grid = book_heatmap(books, columns=60, rows=36)
        if not grid.values:
            _empty(painter, self.rect(), "盘口热力图还没有挂单")
            return
        peak = max((value for column in grid.values for value in column), default=0) or 1
        left, top, width, height = 8, 22, max(self.width() - 72, 1), max(self.height() - 30, 1)
        cols, rows = len(grid.values), len(grid.prices)
        cw, rh = width / cols, height / rows
        for c, column in enumerate(grid.values):
            for r, value in enumerate(column):
                if value <= 0:
                    continue
                alpha = int(30 + 200 * (value / peak) ** 0.6)
                y = top + (rows - 1 - r) * rh
                painter.fillRect(int(left + c * cw), int(y), max(int(cw) - 1, 1), max(int(rh) - 1, 1), QColor(212, 160, 23, alpha))
        painter.setPen(QColor("#8B939F"))
        painter.drawText(8, 16, "盘口热力图  颜色越亮挂单越多  " + grid.note)
        painter.setPen(QColor("#E6E8EB"))
        painter.drawText(self.width() - 68, 16, px(grid.prices[-1]))
        painter.drawText(self.width() - 68, self.height() - 8, px(grid.prices[0]))

    def _columns(self, painter, bars, step, title: str) -> None:
        prices = [cell.price for bar in bars for cell in bar.cells]
        if not prices:
            _empty(painter, self.rect(), "足迹还没有价位")
            return
        data_lo, data_hi = min(prices), max(prices)
        window = max(data_hi - data_lo, step * 16)
        mid = (data_hi + data_lo) / 2
        lo, hi = mid - window / 2, mid + window / 2
        left, top = 8, 22
        width, height = max(self.width() - 76, 1), max(self.height() - 30, 1)
        slot = min(width / len(bars), 110)
        peak = max((cell.total for bar in bars for cell in bar.cells), default=1) or 1

        def y_of(price: float) -> float:
            return top + (hi - price) / (hi - lo) * height

        painter.setPen(QColor("#8B939F"))
        painter.drawText(8, 16, title)
        for index, bar in enumerate(bars):
            x = left + index * slot
            for cell in bar.cells:
                y1 = y_of(cell.price + step / 2)
                y2 = y_of(cell.price - step / 2)
                alpha = int(50 + 180 * min(cell.total / peak, 1))
                color = QColor(61, 220, 151, alpha) if cell.delta >= 0 else QColor(240, 97, 109, alpha)
                painter.fillRect(int(x) + 1, int(y1), max(int(slot) - 2, 1), max(int(y2 - y1), 1), color)
                if slot > 72 and (y2 - y1) >= 18:
                    painter.setPen(QColor("#E6E8EB"))
                    painter.setFont(mono(10))
                    painter.drawText(int(x) + 2, int(y1), int(slot) - 4, int(y2 - y1), Qt.AlignmentFlag.AlignCenter, f"{_lot(cell.buy)}×{_lot(cell.sell)}")
                    painter.setFont(mono(11))
            painter.setPen(QColor("#6B7380"))
            stamp = datetime.fromtimestamp(bar.ts / 1000, tz=_HK).strftime("%H:%M")
            painter.drawText(int(x), self.height() - 16, int(slot), 14, Qt.AlignmentFlag.AlignCenter, stamp)
        painter.setPen(QColor("#8B939F"))
        painter.drawText(self.width() - 68, 28, px(hi))
        painter.drawText(self.width() - 68, self.height() - 24, px(lo))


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
        painter.fillRect(self.rect(), QColor("#0A0C0F"))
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
        painter.fillRect(self.rect(), QColor("#0A0C0F"))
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
        painter.fillRect(self.rect(), QColor("#0A0C0F"))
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
        painter.fillRect(self.rect(), QColor("#0A0C0F"))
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
