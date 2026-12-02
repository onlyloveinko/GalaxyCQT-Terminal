from __future__ import annotations

import inspect

from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from galaxy_cqt.core.secrets import SecretStore
from galaxy_cqt.exchanges.symbols import VENUES
from galaxy_cqt.paths import user_strategy_dir
from galaxy_cqt.strategies.loader import TEMPLATE, _classes_in, discover, load_user_module
from galaxy_cqt import __version__
from galaxy_cqt.ui.theme import mono


def confirm(parent, title: str, text: str) -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setStandardButtons(QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Ok)
    box.setDefaultButton(QMessageBox.StandardButton.Cancel)
    return box.exec() == QMessageBox.StandardButton.Ok


class ArmDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("允许发单")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("此后委托会发到交易所，可能造成资金损失。输入 ARM 确认。测试网同样要先允许。"))
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("ARM")
        self.edit.setFont(mono(13))
        layout.addWidget(self.edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _accept(self) -> None:
        if self.edit.text().strip() != "ARM":
            self.edit.setPlaceholderText("需要输入 ARM")
            self.edit.clear()
            return
        self.accept()


class SettingsDialog(QDialog):
    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.cfg = cfg
        self.secrets = SecretStore()
        self.arm = False
        form = QFormLayout(self)
        self.venue = QComboBox()
        for key, spec in VENUES.items():
            self.venue.addItem(spec["label"], key)
        self.venue.setCurrentIndex(max(0, self.venue.findData(cfg.venue)))
        self.mode = QComboBox()
        self.mode.addItem("演示", "demo")
        self.mode.addItem("模拟", "paper")
        self.mode.addItem("实盘", "live")
        self.mode.setCurrentIndex(max(0, self.mode.findData(cfg.mode)))
        self.sandbox = QCheckBox("实盘走测试网（公共行情仍是主网，价格可能不一致）")
        self.sandbox.setChecked(cfg.sandbox)
        self.balance = QDoubleSpinBox()
        self.balance.setRange(1000, 1e9)
        self.balance.setDecimals(0)
        self.balance.setValue(cfg.demo_balance)
        self.max_lev = QDoubleSpinBox()
        self.max_lev.setRange(1, 125)
        self.max_lev.setDecimals(0)
        self.max_lev.setValue(cfg.risk.max_leverage)
        self.max_notional = QDoubleSpinBox()
        self.max_notional.setRange(100, 1e9)
        self.max_notional.setDecimals(0)
        self.max_notional.setValue(cfg.risk.max_notional)
        self.daily = QDoubleSpinBox()
        self.daily.setRange(0, 1e9)
        self.daily.setDecimals(0)
        self.daily.setValue(cfg.risk.daily_loss_halt)
        self.max_pos = QDoubleSpinBox()
        self.max_pos.setRange(1, 50)
        self.max_pos.setDecimals(0)
        self.max_pos.setValue(cfg.risk.max_positions)
        self.maker = QDoubleSpinBox()
        self.maker.setRange(0, 50)
        self.maker.setDecimals(2)
        self.maker.setValue(cfg.maker_fee * 10_000)
        self.taker = QDoubleSpinBox()
        self.taker.setRange(0, 50)
        self.taker.setDecimals(2)
        self.taker.setValue(cfg.taker_fee * 10_000)
        self.slip = QDoubleSpinBox()
        self.slip.setRange(0, 50)
        self.slip.setDecimals(1)
        self.slip.setValue(cfg.slippage_bps)
        stored = self.secrets.load(cfg.venue) or {}
        self.key = QLineEdit(stored.get("key", ""))
        self.secret = QLineEdit(stored.get("secret", ""))
        self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.password = QLineEdit(stored.get("password", ""))
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.arm_box = QCheckBox("允许发单（不保存，下次启动仍是关闭）")
        form.addRow("交易所", self.venue)
        form.addRow("模式", self.mode)
        form.addRow("", self.sandbox)
        form.addRow("演示资金", self.balance)
        form.addRow("最大杠杆", self.max_lev)
        form.addRow("单品种名义上限", self.max_notional)
        form.addRow("日亏损停机", self.daily)
        form.addRow("最大持仓品种", self.max_pos)
        form.addRow("Maker bps", self.maker)
        form.addRow("Taker bps", self.taker)
        form.addRow("滑点 bps", self.slip)
        form.addRow("API Key", self.key)
        form.addRow("API Secret", self.secret)
        form.addRow("Passphrase", self.password)
        form.addRow("", self.arm_box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.venue.currentIndexChanged.connect(self._load_keys)
        self.resize(520, 480)

    def _load_keys(self) -> None:
        stored = self.secrets.load(self.venue.currentData()) or {}
        self.key.setText(stored.get("key", ""))
        self.secret.setText(stored.get("secret", ""))
        self.password.setText(stored.get("password", ""))

    def _save(self) -> None:
        if self.arm_box.isChecked():
            dialog = ArmDialog(self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            self.arm = True
        cfg = self.cfg
        cfg.venue = self.venue.currentData()
        cfg.mode = self.mode.currentData()
        cfg.sandbox = self.sandbox.isChecked()
        cfg.demo_balance = float(self.balance.value())
        cfg.risk.max_leverage = float(self.max_lev.value())
        cfg.risk.max_notional = float(self.max_notional.value())
        cfg.risk.daily_loss_halt = float(self.daily.value())
        cfg.risk.max_positions = int(self.max_pos.value())
        cfg.maker_fee = float(self.maker.value()) / 10_000
        cfg.taker_fee = float(self.taker.value()) / 10_000
        cfg.slippage_bps = float(self.slip.value())
        if self.key.text().strip() and self.secret.text().strip():
            self.secrets.save(cfg.venue, self.key.text(), self.secret.text(), self.password.text())
        cfg.save()
        self.accept()


class StrategyEditor(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("策略")
        self.resize(760, 520)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.pick = QComboBox()
        self.pick.currentIndexChanged.connect(self._load)
        new_btn = QPushButton("新建")
        new_btn.clicked.connect(self._new)
        save = QPushButton("保存到用户目录")
        save.setObjectName("amber")
        save.clicked.connect(self._save)
        open_dir = QPushButton("打开目录")
        open_dir.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(user_strategy_dir()))))
        row.addWidget(self.pick, 1)
        row.addWidget(new_btn)
        row.addWidget(save)
        row.addWidget(open_dir)
        layout.addLayout(row)
        self.editor = QPlainTextEdit()
        self.editor.setFont(mono(12))
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        layout.addWidget(self.editor, 1)
        self.hint = QLabel("内置样本改完后会另存到用户目录。策略在本机执行，和普通 Python 一样有本机权限。")
        self.hint.setStyleSheet("color:#8B939F;")
        layout.addWidget(self.hint)
        self._reload()

    def _reload(self) -> None:
        self.pick.blockSignals(True)
        self.pick.clear()
        self._classes = discover()
        for cls in self._classes:
            self.pick.addItem(getattr(cls, "name", cls.__name__))
        self.pick.blockSignals(False)
        self._load()

    def _load(self) -> None:
        row = self.pick.currentIndex()
        if row < 0 or row >= len(self._classes):
            self.editor.setPlainText(TEMPLATE)
            return
        try:
            self.editor.setPlainText(inspect.getsource(inspect.getmodule(self._classes[row])))
        except OSError:
            self.editor.setPlainText(TEMPLATE)

    def _new(self) -> None:
        self.editor.setPlainText(TEMPLATE)
        self.hint.setText("保存后会写成用户目录里的 my_strategy.py，然后重新加载。")

    def _save(self) -> None:
        text = self.editor.toPlainText()
        if "IStrategy" not in text:
            self.hint.setText("文件里需要一个 IStrategy 子类")
            return
        path = user_strategy_dir() / "my_strategy.py"
        # Keep one file per class name when the source declares class Foo.
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("class ") and "(IStrategy)" in stripped:
                name = stripped.split("class", 1)[1].split("(", 1)[0].strip()
                if name.isidentifier() and name != "IStrategy":
                    path = user_strategy_dir() / f"{name}.py"
                break
        path.write_text(text, encoding="utf-8")
        try:
            module = load_user_module(path)
        except Exception as exc:
            self.hint.setText(f"已写入 {path.name}，但加载失败：{exc}")
            return
        if not _classes_in(module):
            self.hint.setText(f"已写入 {path.name}，但没有 IStrategy 子类")
            return
        self.hint.setText(f"已保存 {path.name}")
        self._reload()
        self.accept()


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("关于")
        layout = QVBoxLayout(self)
        title = QLabel("GalaxyCQT Terminal")
        title.setFont(mono(16, medium=True))
        layout.addWidget(title)
        text = QLabel(
            f"版本 {__version__}\n"
            "Galaxy CryptoQuantandTrading Terminal · USDT 本位永续合约交易台\n\n"
            "演示和模拟在本地撮合，不向交易所发单。\n"
            "实盘必须先允许发单，才会经 CCXT 发送。\n"
            "样本策略不构成收益承诺。"
        )
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(text)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        box.accepted.connect(self.accept)
        layout.addWidget(box)


class ShortcutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("快捷键")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Ctrl+1…4  底栏页签（持仓、当前委托、条件单、成交）\n"
            "Ctrl+Shift+F  一键全平\n"
            "Ctrl+K  命令面板\n"
            "Ctrl+Shift+L  设置\n"
            "Esc  画线时回到十字线；对话框里则关闭\n"
            "Delete  点在图上时删除选中的画线\n"
            "左侧工具  十字、选择、趋势、射线、水平、平射、矩形、斐波、文字、测量、磁铁"
        ))
