"""停靠面板登记。拖动、浮动和显隐交给 Qt，标识和状态留在登记表里。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDockWidget, QMainWindow, QWidget


class DockRegistry:
    def __init__(self, host: QMainWindow):
        self.host = host
        self._docks: dict[str, QDockWidget] = {}
        self._titles: dict[str, str] = {}
        self._status: dict[str, str] = {}

    def register(self, panel_id: str, title: str, widget: QWidget, area: Qt.DockWidgetArea) -> QDockWidget:
        dock = QDockWidget(title, self.host)
        dock.setObjectName(panel_id)
        dock.setWidget(widget)
        dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
            | Qt.DockWidgetArea.TopDockWidgetArea
            | Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.host.addDockWidget(area, dock)
        self._docks[panel_id] = dock
        self._titles[panel_id] = title
        self._status[panel_id] = ""
        dock.visibilityChanged.connect(lambda _visible, pid=panel_id: self._retitle(pid))
        self._retitle(panel_id)
        return dock

    def ids(self) -> list[str]:
        return list(self._docks)

    def dock(self, panel_id: str) -> QDockWidget | None:
        return self._docks.get(panel_id)

    def visible(self, panel_id: str) -> bool:
        dock = self._docks.get(panel_id)
        return bool(dock is not None and not dock.isHidden())

    def visibility(self) -> dict[str, bool]:
        return {panel_id: self.visible(panel_id) for panel_id in self._docks}

    def set_visible(self, panel_id: str, on: bool) -> None:
        dock = self._docks.get(panel_id)
        if dock is not None:
            dock.setVisible(on)

    def apply_visibility(self, panels: dict[str, bool]) -> None:
        for panel_id, on in panels.items():
            self.set_visible(panel_id, on)

    def set_floating(self, panel_id: str, on: bool) -> None:
        dock = self._docks.get(panel_id)
        if dock is not None:
            dock.setFloating(on)

    def set_status(self, panel_id: str, status: str) -> None:
        if panel_id not in self._docks:
            return
        self._status[panel_id] = status.strip()
        self._retitle(panel_id)

    def _retitle(self, panel_id: str) -> None:
        dock = self._docks.get(panel_id)
        if dock is None:
            return
        title = self._titles.get(panel_id, panel_id)
        status = self._status.get(panel_id, "")
        dock.setWindowTitle(f"{title}  {status}" if status else title)
