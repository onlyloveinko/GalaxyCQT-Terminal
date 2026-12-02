"""命令表。调色板只负责筛选和触发，不拥有交易动作。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Command:
    id: str
    title: str
    run: Callable[[], None]


class CommandRegistry:
    def __init__(self) -> None:
        self._items: list[Command] = []

    def add(self, command_id: str, title: str, run: Callable[[], None]) -> None:
        self._items = [item for item in self._items if item.id != command_id]
        self._items.append(Command(command_id, title, run))

    def all(self) -> list[Command]:
        return list(self._items)


def filter_commands(commands: list[Command], query: str, limit: int = 12) -> list[Command]:
    text = query.strip().casefold()
    if not text:
        return commands[:limit]
    ranked = []
    for item in commands:
        title = item.title.casefold()
        ident = item.id.casefold()
        if text in title or text in ident:
            ranked.append((0 if title.startswith(text) or ident.startswith(text) else 1, item))
    ranked.sort(key=lambda pair: (pair[0], pair[1].title))
    return [item for _score, item in ranked[:limit]]
