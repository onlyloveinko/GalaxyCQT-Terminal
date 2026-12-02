from __future__ import annotations

import html

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from galaxy_cqt.exchanges.symbols import display_symbol
from galaxy_cqt.shell.tokens import TOKENS
from galaxy_cqt.ui.formatters import date_text, pnl_color, px, qty, usd
from galaxy_cqt.ui.panels import _cell, _table
from galaxy_cqt.ui.theme import mono


class _Page(QWidget):
    def __init__(self, headers: list[str], parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.bar = QHBoxLayout()
        self.bar.setContentsMargins(4, 2, 4, 2)
        layout.addLayout(self.bar)
        self.table = _table(headers)
        layout.addWidget(self.table)

    def resize(self, n: int) -> None:
        if self.table.rowCount() != n:
            self.table.setRowCount(n)


class Blotter(QTabWidget):
    cancel_order = Signal(str, str)
    close_symbol = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.positions = _Page(["合约", "方向", "数量", "开仓价", "标记", "强平价", "未实现", "收益率", "保证金", "杠杆", "模式"])
        self.orders = _Page(["时间", "合约", "方向", "类型", "价格", "数量", "已成", "只减仓", "状态"])
        self.conditional = _Page(["时间", "合约", "方向", "类型", "触发价", "数量", "只减仓", "状态"])
        self.fills = _Page(["时间", "合约", "方向", "价格", "数量", "手续费", "已实现", "流动性"])
        self.history = _Page(["开仓", "平仓", "合约", "方向", "数量", "开仓价", "平仓价", "盈亏", "手续费", "资金费"])
        cancel = QPushButton("撤单")
        cancel_all = QPushButton("全部撤单")
        cancel.clicked.connect(self._cancel_selected)
        cancel_all.clicked.connect(lambda: self.cancel_order.emit("*", ""))
        self.orders.bar.addWidget(cancel)
        self.orders.bar.addWidget(cancel_all)
        self.orders.bar.addStretch(1)
        flat = QPushButton("平选中")
        flat.clicked.connect(self._close_selected)
        self.positions.bar.addWidget(flat)
        self.positions.bar.addStretch(1)
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setFont(mono(12))
        self.logs.setMaximumBlockCount(1000)
        self.order_kind = QComboBox()
        self.order_kind.addItems(["当前委托", "条件单"])
        self.order_stack = QStackedWidget()
        self.order_stack.addWidget(self.orders)
        self.order_stack.addWidget(self.conditional)
        self.order_kind.currentIndexChanged.connect(self.order_stack.setCurrentIndex)
        orders_page = QWidget()
        orders_layout = QVBoxLayout(orders_page)
        orders_layout.setContentsMargins(0, 0, 0, 0)
        orders_layout.setSpacing(0)
        switch = QHBoxLayout()
        switch.setContentsMargins(4, 2, 4, 2)
        switch.addWidget(self.order_kind)
        switch.addStretch(1)
        orders_layout.addLayout(switch)
        orders_layout.addWidget(self.order_stack, 1)
        self.addTab(self.positions, "持仓")
        self.addTab(orders_page, "委托")
        self.addTab(self.fills, "成交")
        self.addTab(self.history, "历史")
        self._order_ids: list[tuple[str, str]] = []
        self._pos_symbols: list[str] = []

    def show_orders(self, conditional: bool) -> None:
        self.setCurrentIndex(1)
        self.order_kind.setCurrentIndex(1 if conditional else 0)

    def append_log(self, level: str, message: str) -> None:
        color = TOKENS.negative if level == "warning" else TOKENS.text
        self.logs.appendHtml(f"<span style='color:{color}'>{html.escape(message)}</span>")

    def set_account(self, snap) -> None:
        rows = snap.positions
        self.positions.resize(len(rows))
        self._pos_symbols = [p.symbol for p in rows]
        for i, pos in enumerate(rows):
            side = "多" if pos.side == "long" else "空"
            color = TOKENS.positive if pos.side == "long" else TOKENS.negative
            _cell(self.positions.table, i, 0, display_symbol(pos.symbol))
            _cell(self.positions.table, i, 1, side, color)
            _cell(self.positions.table, i, 2, qty(pos.qty), right=True)
            _cell(self.positions.table, i, 3, px(pos.entry), right=True)
            _cell(self.positions.table, i, 4, px(pos.mark), right=True)
            _cell(self.positions.table, i, 5, px(pos.liq), TOKENS.negative, True)
            _cell(self.positions.table, i, 6, usd(pos.upl, signed=True), pnl_color(pos.upl), True)
            _cell(self.positions.table, i, 7, f"{pos.roe * 100:+.2f}%", pnl_color(pos.roe), True)
            _cell(self.positions.table, i, 8, usd(pos.margin), right=True)
            _cell(self.positions.table, i, 9, f"{pos.leverage:.0f}x", right=True)
            _cell(self.positions.table, i, 10, "逐仓" if pos.margin_mode == "isolated" else "全仓")
        self._orders(self.orders, snap.open_orders, conditional=False)
        self._orders(self.conditional, snap.conditional, conditional=True)
        fills = list(reversed(snap.fills[-80:]))
        self.fills.resize(len(fills))
        for i, fill in enumerate(fills):
            color = TOKENS.positive if fill.side == "buy" else TOKENS.negative
            _cell(self.fills.table, i, 0, date_text(fill.ts), TOKENS.muted)
            _cell(self.fills.table, i, 1, display_symbol(fill.symbol))
            _cell(self.fills.table, i, 2, "买" if fill.side == "buy" else "卖", color)
            _cell(self.fills.table, i, 3, px(fill.price), color, True)
            _cell(self.fills.table, i, 4, qty(fill.qty), right=True)
            _cell(self.fills.table, i, 5, usd(fill.fee), right=True)
            _cell(self.fills.table, i, 6, usd(fill.realized_pnl, signed=True), pnl_color(fill.realized_pnl), True)
            _cell(self.fills.table, i, 7, "Maker" if fill.liquidity == "maker" else "Taker")
        closed = list(reversed(snap.closed[-80:]))
        self.history.resize(len(closed))
        for i, trade in enumerate(closed):
            color = TOKENS.positive if trade.side == "long" else TOKENS.negative
            _cell(self.history.table, i, 0, date_text(trade.opened_ts), TOKENS.muted)
            _cell(self.history.table, i, 1, date_text(trade.closed_ts), TOKENS.muted)
            _cell(self.history.table, i, 2, display_symbol(trade.symbol))
            _cell(self.history.table, i, 3, "多" if trade.side == "long" else "空", color)
            _cell(self.history.table, i, 4, qty(trade.qty), right=True)
            _cell(self.history.table, i, 5, px(trade.entry), right=True)
            _cell(self.history.table, i, 6, px(trade.exit), right=True)
            _cell(self.history.table, i, 7, usd(trade.pnl, signed=True), pnl_color(trade.pnl), True)
            _cell(self.history.table, i, 8, usd(trade.fee), right=True)
            _cell(self.history.table, i, 9, usd(trade.funding, signed=True), right=True)

    def _orders(self, page: _Page, orders, conditional: bool) -> None:
        page.resize(len(orders))
        if not conditional:
            self._order_ids = [(o.id, o.symbol) for o in orders]
        for i, order in enumerate(orders):
            color = TOKENS.positive if order.side == "buy" else TOKENS.negative
            _cell(page.table, i, 0, date_text(order.created_ts), TOKENS.muted)
            _cell(page.table, i, 1, display_symbol(order.symbol))
            _cell(page.table, i, 2, "买" if order.side == "buy" else "卖", color)
            _cell(page.table, i, 3, order.type)
            if conditional:
                _cell(page.table, i, 4, px(order.stop_price), right=True)
                _cell(page.table, i, 5, qty(order.qty), right=True)
                _cell(page.table, i, 6, "是" if order.reduce_only else "")
                _cell(page.table, i, 7, order.status)
            else:
                _cell(page.table, i, 4, px(order.price) if order.price else "市价", right=True)
                _cell(page.table, i, 5, qty(order.qty), right=True)
                _cell(page.table, i, 6, qty(order.filled_qty), right=True)
                _cell(page.table, i, 7, "是" if order.reduce_only else "")
                _cell(page.table, i, 8, order.status)

    def _cancel_selected(self) -> None:
        row = self.orders.table.currentRow()
        if 0 <= row < len(self._order_ids):
            oid, symbol = self._order_ids[row]
            self.cancel_order.emit(oid, symbol)

    def _close_selected(self) -> None:
        row = self.positions.table.currentRow()
        if 0 <= row < len(self._pos_symbols):
            self.close_symbol.emit(self._pos_symbols[row])
