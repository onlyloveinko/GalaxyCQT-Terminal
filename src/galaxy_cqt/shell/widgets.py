"""顶栏、导航、命令面板和状态栏。它们只显示 shell 模块算出的结果。"""

from __future__ import annotations

from PySide6.QtCore import QStringListModel, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QCompleter,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from galaxy_cqt.exchanges.symbols import display_symbol
from galaxy_cqt.shell.commands import Command, filter_commands
from galaxy_cqt.shell.search import search_symbols
from galaxy_cqt.shell.status import DeskStatus, connection_line
from galaxy_cqt.shell.tokens import TOKENS
from galaxy_cqt.ui.theme import mono


class HeaderBar(QWidget):
    """全局顶栏：品种搜索。"""

    symbol_chosen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(28)
        self._universe: list[str] = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 8, 2)
        layout.setSpacing(8)
        mark = QLabel("GalaxyCQT")
        mark.setFont(mono(12, medium=True))
        mark.setStyleSheet(f"color:{TOKENS.accent};")
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索品种，例如 BTCUSDT")
        self.search.setFont(mono(12))
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self._submit)
        self.search.textChanged.connect(self._type)
        self._model = QStringListModel([], self)
        self._completer = QCompleter(self._model, self)
        self._completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self._completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._completer.activated.connect(self._picked)
        self.search.setCompleter(self._completer)
        self.error = QLabel("")
        self.error.setStyleSheet(f"color:{TOKENS.negative};")
        layout.addWidget(mark)
        layout.addWidget(self.search, 1)
        layout.addWidget(self.error)

    def set_universe(self, symbols: list[str]) -> None:
        self._universe = list(dict.fromkeys(symbols))
        self._fill_completer(self.search.text())

    def set_symbols(self, symbols: list[str]) -> None:
        self.set_universe(symbols)

    def set_error(self, text: str) -> None:
        self.error.setText(text)
        self.search.setStyleSheet(f"border:1px solid {TOKENS.negative};" if text else "")

    def _type(self, text: str) -> None:
        self.set_error("")
        self._fill_completer(text)

    def _fill_completer(self, text: str) -> None:
        matches = search_symbols(text, self._universe, limit=12)
        self._model.setStringList([display_symbol(symbol) for symbol in matches])

    def _picked(self, text: str) -> None:
        if text:
            self.symbol_chosen.emit(text)

    def _submit(self) -> None:
        text = self.search.text().strip()
        if text:
            self.symbol_chosen.emit(text)


class WorkspaceBar(QWidget):
    """导航：切换、保存、重命名、恢复默认工作区。"""

    workspace_changed = Signal(str)
    save_requested = Signal()
    rename_requested = Signal()
    reset_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(28)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(6)
        label = QLabel("工作区")
        label.setStyleSheet(f"color:{TOKENS.muted};")
        self.picker = QComboBox()
        self.picker.setFont(mono(11))
        self.picker.setMinimumWidth(180)
        self.picker.currentIndexChanged.connect(self._changed)
        self.save_button = QPushButton("保存")
        self.rename_button = QPushButton("重命名")
        self.reset_button = QPushButton("默认")
        self.save_button.setObjectName("flat")
        self.rename_button.setObjectName("flat")
        self.reset_button.setObjectName("flat")
        self.save_button.clicked.connect(self.save_requested.emit)
        self.rename_button.clicked.connect(self.rename_requested.emit)
        self.reset_button.clicked.connect(self.reset_requested.emit)
        layout.addWidget(label)
        layout.addWidget(self.picker)
        layout.addWidget(self.save_button)
        layout.addWidget(self.rename_button)
        layout.addWidget(self.reset_button)
        layout.addStretch(1)

    def set_items(self, items: list[tuple[str, str]], current: str) -> None:
        blocked = self.picker.blockSignals(True)
        self.picker.clear()
        for workspace_id, name in items:
            self.picker.addItem(name, workspace_id)
        index = max(0, self.picker.findData(current))
        self.picker.setCurrentIndex(index)
        self.picker.blockSignals(blocked)

    def _changed(self) -> None:
        workspace_id = self.picker.currentData()
        if workspace_id:
            self.workspace_changed.emit(str(workspace_id))


class CommandPalette(QDialog):
    def __init__(self, commands: list[Command], parent=None):
        super().__init__(parent)
        self.setWindowTitle("命令")
        self.resize(420, 320)
        self._commands = commands
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self.query = QLineEdit()
        self.query.setPlaceholderText("输入命令")
        self.query.setFont(mono(12))
        self.list = QListWidget()
        self.list.setFont(mono(12))
        layout.addWidget(self.query)
        layout.addWidget(self.list, 1)
        self.query.textChanged.connect(self._refill)
        self.query.returnPressed.connect(self._run_current)
        self.list.itemActivated.connect(lambda _item: self._run_current())
        self._refill()

    def _refill(self) -> None:
        self.list.clear()
        for command in filter_commands(self._commands, self.query.text()):
            self.list.addItem(command.title)
            self.list.item(self.list.count() - 1).setData(Qt.ItemDataRole.UserRole, command.id)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _run_current(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        command_id = item.data(Qt.ItemDataRole.UserRole)
        command = next((row for row in self._commands if row.id == command_id), None)
        self.accept()
        if command is not None:
            command.run()


class StatusStrip(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.connection = QLabel("连接 连接中")
        self.source = QLabel("来源 —")
        self.latency = QLabel("延迟 —")
        self.quality = QLabel("质量 等待")
        self.account = QLabel("账户 —")
        self.mode = QLabel("模式 —")
        self.clock = QLabel("")
        for label in (self.connection, self.source, self.latency, self.quality, self.account, self.mode, self.clock):
            label.setFont(mono(11))
            layout.addWidget(label)
        layout.addStretch(1)

    def apply(self, status: DeskStatus) -> None:
        self.connection.setText(connection_line(status.connection))
        self.source.setText(f"来源 {status.source}")
        self.latency.setText(status.latency)
        self.quality.setText(status.quality)
        self.account.setText(status.account)
        self.mode.setText(f"模式 {status.mode}")
        tone = {
            "实时": TOKENS.positive,
            "样本": TOKENS.warning,
            "延迟": TOKENS.warning,
            "陈旧": TOKENS.negative,
            "中断": TOKENS.negative,
        }.get(status.quality, TOKENS.muted)
        self.quality.setStyleSheet(f"color:{tone};")
        self.connection.setStyleSheet(f"color:{tone};")
