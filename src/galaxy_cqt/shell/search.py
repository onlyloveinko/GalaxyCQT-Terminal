"""品种搜索。只匹配已知合约代码，不访问网络。"""

from __future__ import annotations

from galaxy_cqt.exchanges.symbols import display_symbol, parse_user_symbol


def search_symbols(query: str, universe: list[str], limit: int = 12) -> list[str]:
    text = query.strip().upper().replace(" ", "")
    if not text:
        return list(universe[:limit])
    ranked = []
    for symbol in universe:
        display = display_symbol(symbol).upper()
        code = symbol.upper()
        if text in display or text in code or text in code.replace("/", "").replace(":", ""):
            score = 0 if display.startswith(text) or code.startswith(text) else 1
            ranked.append((score, symbol))
    ranked.sort(key=lambda pair: (pair[0], pair[1]))
    return [symbol for _score, symbol in ranked[:limit]]


def parse_symbol(text: str) -> str:
    try:
        return parse_user_symbol(text)
    except ValueError:
        return ""


def symbol_error(text: str) -> str:
    try:
        parse_user_symbol(text)
    except ValueError as exc:
        return str(exc)
    return ""
