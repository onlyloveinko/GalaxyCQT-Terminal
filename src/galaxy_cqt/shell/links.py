"""面板联动。同一组里的品种、周期和十字线一起走，组外互不影响。"""

from __future__ import annotations

from dataclasses import dataclass

GROUPS = ("off", "A", "B", "C")


@dataclass(frozen=True)
class Crosshair:
    time: int
    price: float
    source: str


class LinkBus:
    def __init__(self) -> None:
        self._groups: dict[str, str] = {}
        self._crosshair: dict[str, Crosshair] = {}

    def bind(self, panel_id: str, group: str) -> None:
        self._groups[panel_id] = group if group in GROUPS else "off"

    def group_of(self, panel_id: str) -> str:
        return self._groups.get(panel_id, "off")

    def peers(self, panel_id: str) -> list[str]:
        group = self.group_of(panel_id)
        if group == "off":
            return []
        return [other for other, linked in self._groups.items() if other != panel_id and linked == group]

    def publish_symbol(self, panel_id: str, symbol: str) -> list[str]:
        if not symbol:
            return []
        return self.peers(panel_id)

    def publish_timeframe(self, panel_id: str, timeframe: str) -> list[str]:
        if not timeframe:
            return []
        return self.peers(panel_id)

    def publish_crosshair(self, panel_id: str, time: int, price: float) -> list[str]:
        group = self.group_of(panel_id)
        if price <= 0:
            return []
        self._crosshair[group] = Crosshair(int(time), float(price), panel_id)
        return self.peers(panel_id)

    def crosshair(self, group: str) -> Crosshair | None:
        return self._crosshair.get(group)
