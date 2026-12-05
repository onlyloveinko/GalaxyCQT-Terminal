from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication

from galaxy_cqt.paths import font_dir
from galaxy_cqt.shell.tokens import TOKENS

CANVAS = TOKENS.canvas
PANEL = TOKENS.panel
RAISED = TOKENS.raised
LINE = TOKENS.line
AMBER = TOKENS.warning
GREEN = TOKENS.positive
RED = TOKENS.negative
TEXT = TOKENS.text
MUTED = TOKENS.muted
DIM = TOKENS.dim
ACCENT = TOKENS.accent

QSS = f"""
* {{
  font-family: "Alibaba PuHuiTi 3.0", "阿里巴巴普惠体 3.0", "IBM Plex Sans";
  font-size: 12px;
}}
QMainWindow, QWidget {{
  background: {CANVAS};
  color: {TEXT};
}}
QMenuBar {{
  background: {CANVAS};
  color: #C5CAD3;
  border-bottom: 1px solid {LINE};
  spacing: 0px;
}}
QMenuBar::item {{
  padding: 4px 10px;
  background: transparent;
}}
QMenuBar::item:selected {{
  background: {RAISED};
  color: {ACCENT};
}}
QMenu {{
  background: {PANEL};
  border: 1px solid {LINE};
  padding: 2px 0;
}}
QMenu::item {{
  padding: 4px 22px 4px 12px;
}}
QMenu::item:selected {{
  background: {TOKENS.selection};
  color: {TEXT};
}}
QMenu::separator {{
  height: 1px;
  background: {LINE};
  margin: 3px 0;
}}
QToolBar {{
  background: {CANVAS};
  border: none;
  spacing: 0;
  padding: 0;
}}
QDockWidget {{
  border: 1px solid {LINE};
  color: {MUTED};
}}
QDockWidget::title {{
  background: {PANEL};
  padding: 6px 8px;
  border-bottom: 1px solid {LINE};
  text-align: left;
}}
QStatusBar {{
  background: {CANVAS};
  color: {MUTED};
  border-top: 1px solid {LINE};
}}
QStatusBar::item {{
  border: none;
}}
QTabWidget::pane {{
  border: 1px solid {LINE};
  background: {PANEL};
  top: -1px;
}}
QTabBar::tab {{
  background: {CANVAS};
  color: {MUTED};
  padding: 4px 12px;
  border: 1px solid {LINE};
  border-bottom: none;
  min-width: 64px;
}}
QTabBar::tab:selected {{
  background: {PANEL};
  color: {TEXT};
  border-top: 2px solid {ACCENT};
}}
QTabBar::tab:!selected {{
  margin-top: 2px;
}}
QTableWidget, QTableView {{
  background: {PANEL};
  alternate-background-color: #13171C;
  gridline-color: #1E232B;
  selection-background-color: {TOKENS.selection};
  selection-color: {TEXT};
  border: none;
  outline: none;
}}
QHeaderView::section {{
  background: {RAISED};
  color: {MUTED};
  border: none;
  border-right: 1px solid #1E232B;
  border-bottom: 1px solid {LINE};
  padding: 2px 6px;
  font-size: 11px;
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {{
  background: #0E1116;
  color: {TEXT};
  border: 1px solid {LINE};
  padding: 2px 6px;
  selection-background-color: {TOKENS.selection};
  min-height: 18px;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{
  border: 1px solid {ACCENT};
}}
QComboBox::drop-down {{
  border: none;
  width: 16px;
}}
QComboBox QAbstractItemView {{
  background: {PANEL};
  border: 1px solid {LINE};
  selection-background-color: {TOKENS.selection};
}}
QPushButton {{
  background: {RAISED};
  color: {TEXT};
  border: 1px solid {LINE};
  padding: 3px 8px;
  min-height: 18px;
}}
QPushButton:hover {{
  border-color: #3A414D;
}}
QPushButton:pressed {{
  background: #0E1116;
}}
QPushButton:disabled {{
  color: #5C6570;
}}
QPushButton#flat {{
  background: transparent;
  border: none;
  color: #C5CAD3;
  padding: 2px 8px;
}}
QPushButton#flat:checked {{
  color: {ACCENT};
  border-bottom: 2px solid {ACCENT};
}}
QPushButton#tool {{
  background: transparent;
  border: none;
  border-left: 2px solid transparent;
  color: #C5CAD3;
  padding: 2px 4px;
  min-width: 40px;
  max-width: 48px;
  min-height: 18px;
  font-size: 11px;
}}
QPushButton#tool:checked {{
  color: {ACCENT};
  background: {RAISED};
  border-left: 2px solid {ACCENT};
}}
QPushButton#tool:hover {{
  color: {TEXT};
}}
QPushButton#buy {{
  background: #143028;
  color: {GREEN};
  border: 1px solid #1E5C45;
}}
QPushButton#buy:checked {{
  background: #1A3D30;
  border-color: {GREEN};
}}
QPushButton#sell {{
  background: #3A1C22;
  color: {RED};
  border: 1px solid #6A3038;
}}
QPushButton#sell:checked {{
  background: #4A242B;
  border-color: {RED};
}}
QPushButton#submitBuy {{
  background: #16382C;
  color: {GREEN};
  border: 1px solid #245C45;
  min-height: 26px;
}}
QPushButton#submitSell {{
  background: #3A1C22;
  color: {RED};
  border: 1px solid #6A3038;
  min-height: 26px;
}}
QPushButton#danger {{
  background: #2A1518;
  color: {RED};
  border: 1px solid #6A3038;
}}
QPushButton#amber {{
  background: {AMBER};
  color: #1A1404;
  border: 1px solid {AMBER};
}}
QPushButton#amber:hover {{
  background: #E0B03A;
}}
QCheckBox {{
  spacing: 6px;
}}
QSplitter::handle {{
  background: {LINE};
}}
QSplitter::handle:horizontal {{
  width: 5px;
}}
QSplitter::handle:vertical {{
  height: 5px;
}}
QSplitter::handle:hover {{
  background: {ACCENT};
}}
QScrollBar:vertical {{
  background: {CANVAS};
  width: 10px;
  margin: 0;
}}
QScrollBar::handle:vertical {{
  background: {LINE};
  min-height: 24px;
}}
QScrollBar:horizontal {{
  background: {CANVAS};
  height: 10px;
}}
QScrollBar::handle:horizontal {{
  background: {LINE};
  min-width: 24px;
}}
QScrollBar::add-line, QScrollBar::sub-line {{
  height: 0;
  width: 0;
}}
QToolTip {{
  background: {RAISED};
  color: {TEXT};
  border: 1px solid {LINE};
}}
QLabel {{
  background: transparent;
}}
QGroupBox {{
  border: 1px solid {LINE};
  margin-top: 8px;
  padding: 6px;
}}
QGroupBox::title {{
  subcontrol-origin: margin;
  left: 8px;
  padding: 0 4px;
  color: {MUTED};
}}
"""


_LOADED: list[str] = []


def font_families() -> list[str]:
    names = [TOKENS.font_sans, "阿里巴巴普惠体 3.0", *_LOADED, "IBM Plex Sans", "IBM Plex Mono"]
    seen: list[str] = []
    for name in names:
        if name and name not in seen:
            seen.append(name)
    return seen


def load_fonts() -> None:
    folder = font_dir()
    if not folder.exists():
        return
    found: list[str] = []
    for path in sorted(folder.glob("*.ttf")):
        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id < 0:
            continue
        found.extend(QFontDatabase.applicationFontFamilies(font_id))
    _LOADED[:] = found


def _font(size: int, weight: QFont.Weight) -> QFont:
    font = QFont()
    font.setFamilies(font_families())
    font.setPixelSize(size)
    font.setWeight(weight)
    return font


def mono(size: int = 12, medium: bool = False) -> QFont:
    weight = QFont.Weight.Medium if medium else QFont.Weight.Normal
    return _font(size, weight)


def sans(size: int = 12, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    return _font(size, weight)


def apply_theme(app: QApplication) -> None:
    app.setStyleSheet(QSS)
    palette = app.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor(CANVAS))
    palette.setColor(QPalette.ColorRole.Base, QColor(PANEL))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#13171C"))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(RAISED))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(TOKENS.selection))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(TEXT))
    app.setPalette(palette)
