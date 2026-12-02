"""本进程里的足迹缓冲。按交易所和合约分开，不写盘。"""

from __future__ import annotations


class FlowMemory:
    def __init__(self, contracts: int = 8, trades: int = 24000) -> None:
        self.contracts = contracts
        self.trades = trades
        self._data: dict[tuple[str, str], tuple[list, list, list]] = {}
        self._seen: list[tuple[str, str]] = []

    def remember(self, venue: str, symbol: str, trades: list, books: list, liqs: list) -> None:
        key = (venue, symbol)
        if key in self._seen:
            self._seen.remove(key)
        self._seen.append(key)
        self._data[key] = (list(trades)[-self.trades :], list(books), list(liqs))
        while len(self._seen) > self.contracts:
            dropped = self._seen.pop(0)
            self._data.pop(dropped, None)

    def recall(self, venue: str, symbol: str) -> tuple[list, list, list] | None:
        key = (venue, symbol)
        saved = self._data.get(key)
        if saved is None:
            return None
        if key in self._seen:
            self._seen.remove(key)
        self._seen.append(key)
        return saved

    def clear(self) -> None:
        self._data.clear()
        self._seen.clear()
