"""工作区是布局数据，不是窗口。预设可以被本机保存覆盖，也可以恢复。"""

from __future__ import annotations

from dataclasses import dataclass, field


PANEL_IDS = ("watch", "ticket", "account", "blotter", "context", "flow")
CHART_VIEWS = ("kline", "footprint", "tpo", "heat")


@dataclass
class Workspace:
    id: str
    name: str
    panels: dict[str, bool]
    chart_view: str = "kline"
    state: str = ""

    def copy(self) -> "Workspace":
        return Workspace(self.id, self.name, dict(self.panels), self.chart_view, self.state)


def _panels(**visible: bool) -> dict[str, bool]:
    base = {panel_id: False for panel_id in PANEL_IDS}
    base.update(visible)
    return base


def preset_workspaces() -> list[Workspace]:
    return [
        Workspace("market", "看盘", _panels(watch=True, ticket=True, account=True, blotter=True, context=True, flow=True), "kline"),
        Workspace("orderflow", "足迹", _panels(watch=True, ticket=False, account=False, blotter=True, context=False, flow=False), "footprint"),
        Workspace("scalping", "短线", _panels(watch=False, ticket=True, account=False, blotter=False, context=False, flow=False), "kline"),
        Workspace("quant", "回测", _panels(watch=False, ticket=False, account=False, blotter=True, context=False, flow=False), "kline"),
        Workspace("portfolio", "账户", _panels(watch=True, ticket=False, account=True, blotter=True, context=False, flow=False), "kline"),
    ]


def _clean_panels(raw: object) -> dict[str, bool]:
    if not isinstance(raw, dict):
        return {}
    panels = {}
    for key, value in raw.items():
        if key in PANEL_IDS and isinstance(value, bool):
            panels[key] = value
    return panels


_LEGACY_NAMES = {
    "market": {"Market Overview", "总览"},
    "orderflow": {"Order Flow", "订单流"},
    "scalping": {"Scalping"},
    "quant": {"Quant Research", "研究"},
    "portfolio": {"Portfolio", "持仓"},
}


def adopt_name(workspace_id: str, saved_name: str, preset_name: str) -> str:
    """旧的预设名换成现在的中文名。用户自己起的名字保留。"""
    if saved_name in _LEGACY_NAMES.get(workspace_id, set()):
        return preset_name
    return saved_name


def migrate_window_state(workspace_id: str, workspaces: dict, window_state: str) -> tuple[str, dict, str]:
    """全局停靠并进当前工作区，然后清掉 window_state。启动布局只认工作区。"""
    if not isinstance(window_state, str) or not window_state:
        return workspace_id or "market", dict(workspaces or {}), ""
    saved = dict(workspaces or {})
    current = dict(saved.get(workspace_id) or {})
    if not current.get("state"):
        current["state"] = window_state
        saved[workspace_id] = current
    return workspace_id or "market", saved, ""


def clean_saved(raw: object) -> dict:
    if not isinstance(raw, dict):
        return {}
    saved = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            continue
        item = {}
        name = value.get("name")
        if isinstance(name, str) and name.strip():
            item["name"] = name.strip()[:40]
        panels = _clean_panels(value.get("panels"))
        if panels:
            item["panels"] = panels
        view = value.get("chart_view")
        if view in CHART_VIEWS:
            item["chart_view"] = view
        state = value.get("state")
        if isinstance(state, str) and state:
            item["state"] = state[:200_000]
        if item:
            saved[key] = item
    return saved


class WorkspaceBook:
    def __init__(self, saved: dict | None = None):
        self._presets = {item.id: item.copy() for item in preset_workspaces()}
        self.items: dict[str, Workspace] = {key: item.copy() for key, item in self._presets.items()}
        self.load(saved or {})

    def load(self, saved: dict) -> None:
        for key, patch in clean_saved(saved).items():
            current = self.items.get(key) or Workspace(key, patch.get("name") or key, _panels(context=True))
            if "name" in patch:
                current.name = adopt_name(key, patch["name"], current.name)
            if "panels" in patch:
                merged = dict(current.panels)
                merged.update(patch["panels"])
                current.panels = merged
            if "chart_view" in patch:
                current.chart_view = patch["chart_view"]
            if "state" in patch:
                current.state = patch["state"]
            self.items[key] = current

    def ordered(self) -> list[Workspace]:
        preset_ids = [item.id for item in preset_workspaces()]
        extra = [key for key in self.items if key not in preset_ids]
        return [self.items[key] for key in preset_ids + extra if key in self.items]

    def get(self, workspace_id: str) -> Workspace:
        if workspace_id not in self.items:
            workspace_id = "market"
        return self.items[workspace_id]

    def rename(self, workspace_id: str, name: str) -> None:
        item = self.items.get(workspace_id)
        if item is None:
            return
        cleaned = name.strip()
        if cleaned:
            item.name = cleaned[:40]

    def reset(self, workspace_id: str) -> Workspace | None:
        preset = self._presets.get(workspace_id)
        if preset is None:
            return None
        self.items[workspace_id] = preset.copy()
        return self.items[workspace_id]

    def save_layout(self, workspace_id: str, panels: dict[str, bool], state: str, chart_view: str) -> None:
        item = self.get(workspace_id)
        item.panels = {key: bool(panels.get(key, item.panels.get(key, False))) for key in PANEL_IDS}
        item.state = state
        if chart_view in CHART_VIEWS:
            item.chart_view = chart_view

    def export(self) -> dict:
        raw = {}
        for item in self.ordered():
            preset = self._presets.get(item.id)
            payload = {
                "name": item.name,
                "panels": dict(item.panels),
                "chart_view": item.chart_view,
                "state": item.state,
            }
            if preset is not None and payload == {
                "name": preset.name,
                "panels": dict(preset.panels),
                "chart_view": preset.chart_view,
                "state": "",
            }:
                continue
            raw[item.id] = payload
        return raw
