from __future__ import annotations

import math

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from galaxy_cqt.core.models import OrderRequest
from galaxy_cqt.exchanges.symbols import base_asset, display_symbol, parse_user_symbol
from galaxy_cqt.core.margin import cross_liq, isolated_liq
from galaxy_cqt.shell.tokens import TOKENS
from galaxy_cqt.ui.formatters import change_pct, countdown, funding, pnl_color, px, qty, ratio, usd
from galaxy_cqt.ui.theme import mono

_UP = "#143028"
_DN = "#3A1C22"


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(22)
    table.setShowGrid(False)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    table.horizontalHeader().setStretchLastSection(True)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    table.setFont(mono(12))
    return table


def _book_qty(value: float) -> str:
    av = abs(value)
    if av >= 1000:
        return f"{value:,.1f}"
    if av >= 10:
        return f"{value:,.2f}"
    if av >= 1:
        return f"{value:,.3f}"
    return f"{value:.4f}"


def _cell(table: QTableWidget, row: int, col: int, text: str, color: str | None = None, right: bool = False) -> None:
    item = table.item(row, col)
    if item is None:
        item = QTableWidgetItem()
        item.setFont(mono(12))
        table.setItem(row, col, item)
    if item.text() != text:
        item.setText(text)
    item.setForeground(QColor(color or "#E6E8EB"))
    item.setTextAlignment((Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter)
    item.setBackground(QColor(0, 0, 0, 0))


class TickerBar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(46)
        self._next = 0
        self._last = 0.0
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 2, 8, 2)
        root.setSpacing(0)
        top = QHBoxLayout()
        top.setSpacing(12)
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        self.symbol = QLabel("BTCUSDT")
        self.symbol.setFont(mono(14, medium=True))
        self.last = QLabel("—")
        self.last.setFont(mono(16, medium=True))
        self.change = QLabel("—")
        self.change.setFont(mono(12))
        self.mark = self._pair("Mark")
        self.index = self._pair("Index")
        self.fund = self._pair("Funding")
        self.count = self._pair("倒计时")
        self.high = self._pair("24h H")
        self.low = self._pair("24h L")
        top.addWidget(self.symbol)
        top.addWidget(self.last)
        top.addWidget(self.change)
        top.addStretch(1)
        for label in (self.mark, self.index, self.fund, self.count, self.high, self.low):
            bottom.addWidget(label[0])
            bottom.addWidget(label[1])
        bottom.addStretch(1)
        root.addLayout(top)
        root.addLayout(bottom)
        timer = QTimer(self)
        timer.setInterval(1000)
        timer.timeout.connect(self._tick)
        timer.start()

    def _pair(self, name: str):
        title = QLabel(name)
        title.setStyleSheet("color:#8B939F;")
        value = QLabel("—")
        value.setFont(mono(12))
        return title, value

    def set_ticker(self, symbol: str, ticker) -> None:
        self.symbol.setText(display_symbol(symbol))
        if ticker is None:
            return
        self._next = ticker.next_funding_ts or 0
        if self._last and ticker.last:
            self.last.setStyleSheet(f"color:{'#3DDC97' if ticker.last >= self._last else '#F0616D'};")
        self._last = ticker.last or self._last
        self.last.setText(px(ticker.last))
        self.change.setText(change_pct(ticker.change_pct))
        self.change.setStyleSheet(f"color:{pnl_color(ticker.change_pct)};")
        self.mark[1].setText(px(ticker.mark))
        self.index[1].setText(px(ticker.index))
        self.fund[1].setText(funding(ticker.funding_rate))
        self.fund[1].setStyleSheet(f"color:{pnl_color(-ticker.funding_rate)};")
        self.high[1].setText(px(ticker.high_24h))
        self.low[1].setText(px(ticker.low_24h))
        self._tick()

    def _tick(self) -> None:
        self.count[1].setText(countdown(self._next))


class Watchlist(QWidget):
    selected = Signal(str)
    added = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[str] = []
        self._prev: dict[str, float] = {}
        self._active = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        add = QHBoxLayout()
        add.setContentsMargins(4, 4, 4, 4)
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("添加合约，如 SOL")
        button = QPushButton("添加")
        button.clicked.connect(self._add)
        self.entry.returnPressed.connect(self._add)
        add.addWidget(self.entry, 1)
        add.addWidget(button)
        layout.addLayout(add)
        self.table = _table(["合约", "最新", "涨跌%", "Funding"])
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.cellClicked.connect(self._activate)
        layout.addWidget(self.table, 1)

    def _add(self) -> None:
        text = self.entry.text().strip()
        if not text:
            return
        try:
            symbol = parse_user_symbol(text)
        except ValueError as exc:
            self.entry.setPlaceholderText(str(exc))
            return
        self.entry.clear()
        self.added.emit(symbol)

    def _activate(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._rows):
            self.selected.emit(self._rows[row])

    def set_quotes(self, symbols: list[str], quotes: dict, active: str) -> None:
        if symbols != self._rows:
            self._rows = list(symbols)
            self.table.setRowCount(len(self._rows))
        for row, symbol in enumerate(self._rows):
            quote = quotes.get(symbol)
            last = quote.last if quote else 0
            prev = self._prev.get(symbol)
            _cell(self.table, row, 0, display_symbol(symbol), TOKENS.accent if symbol == active else TOKENS.text)
            _cell(self.table, row, 1, px(last) if quote else "—", pnl_color((last - prev) if prev else 0), True)
            _cell(self.table, row, 2, change_pct(quote.change_pct) if quote else "—", pnl_color(quote.change_pct if quote else 0), True)
            _cell(self.table, row, 3, funding(quote.funding_rate) if quote else "—", pnl_color(-(quote.funding_rate if quote else 0)), True)
            if prev and last and prev != last:
                item = self.table.item(row, 1)
                if item is not None:
                    item.setBackground(QColor(_UP if last > prev else _DN))
                    QTimer.singleShot(160, lambda r=row: self._clear(r))
            if last:
                self._prev[symbol] = last
            if symbol == active and active != self._active:
                self.table.selectRow(row)
        self._active = active

    def _clear(self, row: int) -> None:
        item = self.table.item(row, 1)
        if item is not None:
            item.setBackground(QColor(0, 0, 0, 0))


class BookLadder(QWidget):
    price_picked = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bids: list[tuple[float, float]] = []
        self.asks: list[tuple[float, float]] = []
        self.last = 0.0
        self.bucket = 1
        self._hits: list[tuple[int, float]] = []
        self.setMinimumWidth(220)

    def set_bucket(self, bucket: int) -> None:
        self.bucket = max(1, int(bucket or 1))
        self.update()

    def _tick(self) -> float:
        prices = sorted({price for price, _size in self.asks[:12] + self.bids[:12] if price > 0})
        diffs = [b - a for a, b in zip(prices, prices[1:]) if b - a > 0]
        return min(diffs) if diffs else 0.1

    def _aggregate(self, rows: list[tuple[float, float]], bids: bool) -> list[tuple[float, float]]:
        if self.bucket <= 1 or not rows:
            return list(rows)
        width = self._tick() * self.bucket
        if width <= 0:
            return list(rows)
        grouped: dict[float, float] = {}
        for price, size in rows:
            key = math.floor(price / width) * width
            grouped[key] = grouped.get(key, 0.0) + size
        return sorted(grouped.items(), key=lambda item: item[0], reverse=bids)

    def imbalance_text(self) -> str:
        if not self.last:
            return "0.05% —   0.10% —"
        parts = []
        for band in (0.0005, 0.001):
            span = self.last * band
            bid = sum(size for price, size in self.bids if price >= self.last - span)
            ask = sum(size for price, size in self.asks if price <= self.last + span)
            total = bid + ask
            if total <= 0:
                parts.append(f"{band * 100:.2f}% —")
            else:
                parts.append(f"{band * 100:.2f}% {(bid - ask) / total * 100:+.0f}%")
        return "  ".join(parts)

    def mousePressEvent(self, event) -> None:
        y = event.position().y()
        for top, price in self._hits:
            if top <= y < top + 18:
                self.price_picked.emit(float(price))
                return

    def set_book(self, book, last: float) -> None:
        self.bids = list(book.bids[:40]) if book else []
        self.asks = list(book.asks[:40]) if book else []
        self.last = last or self.last
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(TOKENS.panel))
        painter.setFont(mono(12))
        width = max(self.width(), 1)
        row_h = 18
        slots = max(3, (max(self.height(), row_h) - row_h) // row_h)
        levels = max(4, (slots - 1) // 2)
        price_w = int(width * 0.42)
        qty_w = int(width * 0.26)
        cum_w = width - price_w - qty_w
        header = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        painter.setPen(QColor(TOKENS.muted))
        painter.drawText(4, 0, price_w - 4, row_h, header, "价格")
        painter.drawText(price_w, 0, qty_w - 4, row_h, right, "数量")
        painter.drawText(price_w + qty_w, 0, cum_w - 6, row_h, right, "累计")
        self._hits = []
        shown_asks = self._aggregate(self.asks, False)[:levels]
        shown_bids = self._aggregate(self.bids, True)[:levels]
        asks = list(reversed(shown_asks))
        top = row_h
        max_size = max([s for _, s in shown_bids + shown_asks] or [1])
        cum = 0.0
        ask_cums = []
        for _p, size in shown_asks:
            cum += size
            ask_cums.append(cum)
        ask_cums = list(reversed(ask_cums))

        def row(y, price, size, total, color, bar_color) -> None:
            bar = int(width * 0.36 * (size / max_size))
            painter.fillRect(width - bar, y, bar, row_h - 1, bar_color)
            painter.setPen(QColor(color))
            painter.drawText(4, y, price_w - 4, row_h, header, px(price))
            painter.setPen(QColor(TOKENS.text))
            painter.drawText(price_w, y, qty_w - 4, row_h, right, _book_qty(size))
            painter.drawText(price_w + qty_w, y, cum_w - 6, row_h, right, _book_qty(total))

        for i, (price, size) in enumerate(asks):
            y = top + i * row_h
            self._hits.append((y, price))
            row(y, price, size, ask_cums[i] if i < len(ask_cums) else size, TOKENS.negative, QColor(240, 91, 100, 42))
        mid = top + len(asks) * row_h
        painter.fillRect(0, mid, width, row_h + 2, QColor(TOKENS.raised))
        painter.setPen(QColor(TOKENS.text))
        painter.drawText(4, mid, price_w - 4, row_h + 2, header, px(self.last) if self.last else "—")
        spread = (shown_asks[0][0] - shown_bids[0][0]) if shown_asks and shown_bids else 0
        painter.setPen(QColor(TOKENS.muted))
        painter.drawText(price_w, mid, width - price_w - 6, row_h + 2, right, f"价差 {px(spread) if spread else '—'}")
        cum = 0.0
        y0 = mid + row_h + 2
        for price, size in shown_bids:
            cum += size
            self._hits.append((y0, price))
            row(y0, price, size, cum, TOKENS.positive, QColor(38, 194, 129, 42))
            y0 += row_h
        if not self.asks and not self.bids:
            painter.setPen(QColor(TOKENS.muted))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "等待盘口")


class BookPanel(QWidget):
    price_picked = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(4, 2, 4, 2)
        title = QLabel("聚合")
        title.setStyleSheet(f"color:{TOKENS.muted};")
        self.step = QComboBox()
        for size in (1, 5, 10, 50):
            self.step.addItem(f"{size}×", size)
        self.bias = QLabel("0.05% —   0.10% —")
        self.bias.setFont(mono(11))
        bar.addWidget(title)
        bar.addWidget(self.step)
        bar.addWidget(self.bias, 1)
        self.ladder = BookLadder()
        self.step.currentIndexChanged.connect(lambda: self.ladder.set_bucket(int(self.step.currentData() or 1)))
        self.ladder.price_picked.connect(self.price_picked)
        layout.addLayout(bar)
        layout.addWidget(self.ladder, 1)

    def set_book(self, book, last: float) -> None:
        self.ladder.set_book(book, last)
        self.bias.setText(self.ladder.imbalance_text())


class TradesTape(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = _table(["时间", "方向", "价格", "数量"])
        layout.addWidget(self.table)

    def set_trades(self, rows: list) -> None:
        show = list(reversed(rows[-30:]))
        if self.table.rowCount() != len(show):
            self.table.setRowCount(len(show))
        from galaxy_cqt.ui.formatters import clock_text

        for i, trade in enumerate(show):
            color = TOKENS.positive if trade.side == "buy" else TOKENS.negative
            side = "买" if trade.side == "buy" else "卖"
            _cell(self.table, i, 0, clock_text(trade.ts), TOKENS.muted)
            _cell(self.table, i, 1, side, color)
            _cell(self.table, i, 2, px(trade.price), color, True)
            _cell(self.table, i, 3, qty(trade.size), color, True)


class OrderTicket(QWidget):
    submitted = Signal(object)
    leverage_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.symbol = "BTC/USDT:USDT"
        self._side = "buy"
        self._qty_edited = False
        self._price_edited = False
        self._last = 0.0
        self._context = None
        self._edge = TOKENS.warning
        self._mmr = 0.004
        grid = QGridLayout(self)
        grid.setContentsMargins(10, 6, 8, 6)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        self.buy = QPushButton("买入")
        self.sell = QPushButton("卖出")
        self.buy.setObjectName("buy")
        self.sell.setObjectName("sell")
        self.buy.setCheckable(True)
        self.sell.setCheckable(True)
        self.buy.setChecked(True)
        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.buy)
        group.addButton(self.sell)
        self.buy.clicked.connect(lambda: self._set_side("buy"))
        self.sell.clicked.connect(lambda: self._set_side("sell"))
        grid.addWidget(self.buy, 0, 0)
        grid.addWidget(self.sell, 0, 1)
        self.pos_label = QLabel("无持仓")
        self.pos_label.setStyleSheet(f"color:{TOKENS.muted};")
        grid.addWidget(self.pos_label, 0, 2, 1, 2)
        grid.addWidget(QLabel("类型"), 1, 0)
        self.kind = QComboBox()
        self.kind.addItems(["市价", "限价", "止损", "止损限价"])
        grid.addWidget(self.kind, 1, 1, 1, 3)
        grid.addWidget(QLabel("数量"), 2, 0)
        self.qty_edit = QLineEdit("0.01")
        self.qty_edit.setFont(mono(12))
        self.qty_edit.textEdited.connect(self._qty_touched)
        self.unit = QLabel("BTC")
        grid.addWidget(self.qty_edit, 2, 1)
        grid.addWidget(self.unit, 2, 2)
        self.risk = QDoubleSpinBox()
        self.risk.setRange(0, 5)
        self.risk.setDecimals(2)
        self.risk.setSingleStep(0.1)
        self.risk.setSuffix("%")
        self.risk.valueChanged.connect(lambda _v: self._preview())
        grid.addWidget(self.risk, 2, 3)
        grid.addWidget(QLabel("止损"), 3, 0)
        self.sl = QLineEdit()
        self.sl.setFont(mono(12))
        self.sl.setPlaceholderText("止损价")
        self.sl.textEdited.connect(lambda _t: self._preview())
        self.loss = QLabel("最多亏 —")
        self.loss.setStyleSheet(f"color:{TOKENS.warning};")
        grid.addWidget(self.sl, 3, 1)
        grid.addWidget(self.loss, 3, 2, 1, 2)
        self.price_label = QLabel("价格")
        self.price = QLineEdit()
        self.price.setFont(mono(12))
        self.price.textEdited.connect(lambda _t: self._mark_price())
        grid.addWidget(self.price_label, 4, 0)
        grid.addWidget(self.price, 4, 1, 1, 3)
        self.margin_value = QLabel("保证金 —")
        self.liq_value = QLabel("强平 —")
        self.fee_value = QLabel("手续费 —")
        for label in (self.margin_value, self.liq_value, self.fee_value):
            label.setFont(mono(11))
        grid.addWidget(self.margin_value, 5, 0, 1, 2)
        grid.addWidget(self.liq_value, 5, 2)
        grid.addWidget(self.fee_value, 5, 3)
        self.submit = QPushButton("市价买入 BTCUSDT")
        self.submit.setObjectName("submitBuy")
        self.submit.clicked.connect(self._submit)
        grid.addWidget(self.submit, 6, 0, 1, 4)
        self.error = QLabel("")
        self.error.setStyleSheet(f"color:{TOKENS.negative};")
        self.error.setWordWrap(True)
        grid.addWidget(self.error, 7, 0, 1, 4)
        self.more = QPushButton("高级")
        self.more.setObjectName("flat")
        self.more.setCheckable(True)
        self.more.toggled.connect(self._toggle_more)
        grid.addWidget(self.more, 8, 0, 1, 4)
        self.advanced = QWidget()
        extra = QGridLayout(self.advanced)
        extra.setContentsMargins(0, 0, 0, 0)
        extra.setHorizontalSpacing(6)
        extra.setVerticalSpacing(4)
        extra.addWidget(QLabel("杠杆"), 0, 0)
        self.lev = QDoubleSpinBox()
        self.lev.setRange(1, 125)
        self.lev.setDecimals(0)
        self.lev.setValue(5)
        self.lev.valueChanged.connect(lambda v: self.leverage_changed.emit(float(v)))
        extra.addWidget(self.lev, 0, 1)
        self.cross = QPushButton("全仓")
        self.iso = QPushButton("逐仓")
        self.cross.setCheckable(True)
        self.iso.setCheckable(True)
        self.cross.setChecked(True)
        modes = QButtonGroup(self)
        modes.setExclusive(True)
        modes.addButton(self.cross)
        modes.addButton(self.iso)
        self.cross.clicked.connect(lambda: self._preview())
        self.iso.clicked.connect(lambda: self._preview())
        extra.addWidget(self.cross, 0, 2)
        extra.addWidget(self.iso, 0, 3)
        self.reduce = QCheckBox("只减仓")
        self.post = QCheckBox("只做 Maker")
        extra.addWidget(self.reduce, 1, 0, 1, 2)
        extra.addWidget(self.post, 1, 2, 1, 2)
        self.stop_label = QLabel("触发价")
        self.stop = QLineEdit()
        self.stop.setFont(mono(12))
        extra.addWidget(self.stop_label, 2, 0)
        extra.addWidget(self.stop, 2, 1)
        extra.addWidget(QLabel("止盈"), 2, 2)
        self.tp = QLineEdit()
        self.tp.setFont(mono(12))
        extra.addWidget(self.tp, 2, 3)
        extra.addWidget(QLabel("名义"), 3, 0)
        self.notional = QLineEdit()
        self.notional.setFont(mono(12))
        self.notional.textEdited.connect(self._notional_edited)
        extra.addWidget(self.notional, 3, 1, 1, 3)
        self.limit_note = QLabel("本地撮合，单一维持保证金率，单向净头寸。")
        self.limit_note.setWordWrap(True)
        self.limit_note.setStyleSheet(f"color:{TOKENS.muted};")
        extra.addWidget(self.limit_note, 4, 0, 1, 4)
        self.advanced.setVisible(False)
        grid.addWidget(self.advanced, 9, 0, 1, 4)
        grid.setRowStretch(10, 1)
        self._sync_fields()
        self.kind.currentIndexChanged.connect(self._sync_fields)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.fillRect(0, 0, 3, self.height(), QColor(self._edge))

    def set_desk_mode(self, mode: str) -> None:
        edges = {"demo": TOKENS.warning, "paper": TOKENS.accent, "live": TOKENS.negative}
        self._edge = edges.get(mode, TOKENS.line)
        self.update()

    def _toggle_more(self, on: bool) -> None:
        self.advanced.setVisible(on)

    def _qty_touched(self, _text: str) -> None:
        self._qty_edited = True
        if self.risk.value() > 0:
            self.risk.blockSignals(True)
            self.risk.setValue(0)
            self.risk.blockSignals(False)

    def fill_limit(self, price: float) -> None:
        self.kind.setCurrentText("限价")
        self._price_edited = True
        self.price.setText(f"{price:.4f}".rstrip("0").rstrip(".") if price < 10 else f"{price:.2f}")
        self._sync_fields()
        self._preview()

    def _mark_price(self) -> None:
        self._price_edited = True

    def _set_side(self, side: str) -> None:
        self._side = side
        self.submit.setObjectName("submitBuy" if side == "buy" else "submitSell")
        verb = "买入" if side == "buy" else "卖出"
        self.submit.setText(f"{self.kind.currentText()}{verb} {display_symbol(self.symbol)}")
        self.submit.style().unpolish(self.submit)
        self.submit.style().polish(self.submit)
        self._preview()

    def set_symbol(self, symbol: str) -> None:
        self.symbol = symbol
        self.unit.setText(base_asset(symbol))
        self._qty_edited = False
        self._price_edited = False
        self._set_side(self._side)

    def set_market(self, ticker, snapshot, leverage: float, margin_mode: str) -> None:
        self._context = (ticker, snapshot)
        if ticker and ticker.last:
            self._last = ticker.last
            if not self._price_edited:
                self.price.setText(px(ticker.last).replace(",", ""))
        if abs(self.lev.value() - leverage) > 0.1 and not self.lev.hasFocus():
            self.lev.setValue(leverage)
        if margin_mode == "isolated":
            self.iso.setChecked(True)
        elif not self.cross.hasFocus():
            self.cross.setChecked(True)
        pos = None
        if snapshot:
            for item in snapshot.positions:
                if item.symbol == self.symbol:
                    pos = item
                    break
        if pos:
            side = "多" if pos.side == "long" else "空"
            self.pos_label.setText(f"{side} {qty(pos.qty)} @ {px(pos.entry)}")
            self.pos_label.setStyleSheet(f"color:{TOKENS.positive if pos.side == 'long' else TOKENS.negative};")
        else:
            self.pos_label.setText("无持仓")
            self.pos_label.setStyleSheet(f"color:{TOKENS.muted};")
        self._preview(snapshot)

    def _preview(self, snapshot=None) -> None:
        if snapshot is None and self._context:
            snapshot = self._context[1]
        price = self._float(self.price.text()) or self._last
        equity = snapshot.equity if snapshot else 0
        stop_px = self._float(self.sl.text())
        entry = price or self._last
        if self.risk.value() > 0 and stop_px and entry and equity and not self.qty_edit.hasFocus():
            distance = abs(entry - stop_px)
            if distance > 0:
                sized = equity * (self.risk.value() / 100.0) / distance
                self.qty_edit.setText(f"{sized:.6f}".rstrip("0").rstrip("."))
        amount = self._float(self.qty_edit.text())
        if stop_px and entry and amount:
            self.loss.setText(f"最多亏 {usd(abs(entry - stop_px) * amount)}")
        else:
            self.loss.setText("最多亏 —")
        if self._last and amount:
            self.notional.blockSignals(True)
            if not self.notional.hasFocus():
                self.notional.setText(f"{amount * (price or self._last):.2f}")
            self.notional.blockSignals(False)
        notion = amount * (price or 0)
        fee_rate = 0.0002 if self.post.isChecked() or self.kind.currentText() == "限价" else 0.0005
        fee = notion * fee_rate
        margin = notion / self.lev.value() if self.lev.value() else 0
        side = "long" if self._side == "buy" else "short"
        wallet = snapshot.wallet if snapshot else 0
        if self.iso.isChecked():
            liq = isolated_liq(side, entry or 0, amount, margin, self._mmr)
        else:
            liq = cross_liq(side, entry or 0, amount, self._mmr, wallet)
        self.margin_value.setText(f"保证金 {usd(margin)}")
        self.liq_value.setText(f"强平 {px(liq) if liq else '—'}")
        self.fee_value.setText(f"手续费 {usd(fee)}")

    def _notional_edited(self, text: str) -> None:
        price = self._float(self.price.text()) or self._last
        notion = self._float(text)
        if price and notion:
            self._qty_edited = True
            self.qty_edit.setText(f"{notion / price:.6f}".rstrip("0").rstrip("."))

    def _sync_fields(self) -> None:
        kind = self.kind.currentText()
        self.price.setVisible(kind in ("限价", "止损限价"))
        self.price_label.setVisible(kind in ("限价", "止损限价"))
        self.stop.setVisible(kind in ("止损", "止损限价"))
        self.stop_label.setVisible(kind in ("止损", "止损限价"))
        self.post.setEnabled(kind == "限价")
        self._set_side(self._side)

    def set_error(self, text: str) -> None:
        self.error.setStyleSheet(f"color:{TOKENS.negative};")
        self.error.setText(text)

    def set_notice(self, text: str) -> None:
        self.error.setStyleSheet(f"color:{TOKENS.positive};")
        self.error.setText(text)

    def request(self) -> OrderRequest:
        mapping = {"限价": "limit", "市价": "market", "止损": "stop", "止损限价": "stop_limit"}
        return OrderRequest(
            symbol=self.symbol,
            side=self._side,
            type=mapping[self.kind.currentText()],
            qty=self._float(self.qty_edit.text()),
            price=self._float(self.price.text()) or None,
            stop_price=self._float(self.stop.text()) or None,
            reduce_only=self.reduce.isChecked(),
            post_only=self.post.isChecked() and self.kind.currentText() == "限价",
            tp=self._float(self.tp.text()) or None,
            sl=self._float(self.sl.text()) or None,
            leverage=float(self.lev.value()),
            margin_mode="isolated" if self.iso.isChecked() else "cross",
        )

    def _submit(self) -> None:
        self.submitted.emit(self.request())

    @staticmethod
    def _float(text: str) -> float:
        try:
            return float(text.replace(",", "").strip())
        except ValueError:
            return 0.0


class AccountPanel(QWidget):
    flatten = Signal()
    cancel_all = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(8, 6, 8, 6)
        grid.setVerticalSpacing(2)
        self.rows = {}
        names = [
            ("钱包余额", "wallet"),
            ("未实现盈亏", "upl"),
            ("已实现盈亏", "realized"),
            ("权益", "equity"),
            ("可用", "available"),
            ("保证金", "im"),
            ("维持保证金", "maint"),
            ("保证金率", "ratio"),
        ]
        for i, (label, key) in enumerate(names):
            name = QLabel(label)
            name.setStyleSheet("color:#8B939F;")
            value = QLabel("—")
            value.setFont(mono(12))
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(name, i, 0)
            grid.addWidget(value, i, 1)
            self.rows[key] = value
        self.halt = QLabel("")
        self.halt.setStyleSheet("color:#F0616D;")
        self.halt.setWordWrap(True)
        grid.addWidget(self.halt, len(names), 0, 1, 2)
        buttons = QHBoxLayout()
        flat = QPushButton("一键全平")
        flat.setObjectName("danger")
        flat.clicked.connect(self.flatten.emit)
        cancel = QPushButton("全部撤单")
        cancel.clicked.connect(self.cancel_all.emit)
        buttons.addWidget(flat)
        buttons.addWidget(cancel)
        grid.addLayout(buttons, len(names) + 1, 0, 1, 2)

    def set_snapshot(self, snap) -> None:
        self.rows["wallet"].setText(usd(snap.wallet))
        self.rows["upl"].setText(usd(snap.upl, signed=True))
        self.rows["upl"].setStyleSheet(f"color:{pnl_color(snap.upl)};")
        self.rows["realized"].setText(usd(snap.realized, signed=True))
        self.rows["realized"].setStyleSheet(f"color:{pnl_color(snap.realized)};")
        self.rows["equity"].setText(usd(snap.equity))
        self.rows["available"].setText(usd(snap.available))
        self.rows["im"].setText(usd(snap.initial_margin))
        self.rows["maint"].setText(usd(snap.maint))
        self.rows["ratio"].setText(ratio(snap.margin_ratio))
        color = "#E6E8EB"
        if snap.margin_ratio >= 0.8:
            color = "#F0616D"
        elif snap.margin_ratio >= 0.5:
            color = "#D4A017"
        self.rows["ratio"].setStyleSheet(f"color:{color};")
        self.halt.setText(snap.halt_reason if snap.halted else "")
