"""画线的几何。点用 K 线时间和价格，缩放和平移之后还在原来的位置。"""

from __future__ import annotations

import math

TOOLS = ("cross", "select", "trend", "ray", "hline", "hray", "rect", "fib", "text", "measure")
KINDS = ("trend", "ray", "hline", "hray", "rect", "fib", "text", "measure")
FIB_RATIOS = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0)
COLORS = ("#D4A017", "#3DDC97", "#F0616D", "#8B939F")


def fib_prices(start: float, end: float) -> list[tuple[float, float]]:
    """回撤。比例 0 在第二点，比例 1 回到第一点。"""
    return [(ratio, end + (start - end) * ratio) for ratio in FIB_RATIOS]


def ray_end(x0: float, y0: float, x1: float, y1: float, right: float, bottom: float, left: float = 0.0, top: float = 0.0) -> tuple[float, float]:
    dx = x1 - x0
    dy = y1 - y0
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return x1, y1
    limit = 1e12
    if dx > 0:
        limit = min(limit, (right - x0) / dx)
    elif dx < 0:
        limit = min(limit, (left - x0) / dx)
    if dy > 0:
        limit = min(limit, (bottom - y0) / dy)
    elif dy < 0:
        limit = min(limit, (top - y0) / dy)
    limit = max(limit, 1.0)
    return x0 + dx * limit, y0 + dy * limit


def segment_distance(px: float, py: float, x0: float, y0: float, x1: float, y1: float) -> float:
    dx = x1 - x0
    dy = y1 - y0
    length = dx * dx + dy * dy
    if length <= 1e-9:
        return math.hypot(px - x0, py - y0)
    t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / length))
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))


def clean_drawing(row: object) -> dict | None:
    if not isinstance(row, dict):
        return None
    kind = row.get("type")
    if kind not in KINDS:
        return None
    points = []
    for point in row.get("points") or []:
        if not isinstance(point, dict):
            continue
        try:
            price = float(point.get("price"))
            time = int(float(point.get("time")))
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        points.append({"time": time, "price": price})
    need = 1 if kind in ("hline", "text") else 2
    if len(points) < need:
        return None
    color = str(row.get("color") or COLORS[0])
    if color not in COLORS:
        color = COLORS[0]
    return {
        "id": str(row.get("id") or "")[:32] or "d",
        "type": kind,
        "points": points[:2],
        "color": color,
        "text": str(row.get("text") or "")[:80],
    }


def clean_book(raw: object) -> dict[str, list[dict]]:
    if not isinstance(raw, dict):
        return {}
    book: dict[str, list[dict]] = {}
    for symbol, rows in raw.items():
        if not isinstance(symbol, str) or not isinstance(rows, list):
            continue
        cleaned = []
        for row in rows[:80]:
            item = clean_drawing(row)
            if item is None:
                continue
            if item["id"] == "d":
                item["id"] = f"d{len(cleaned)}"
            cleaned.append(item)
        if cleaned:
            book[symbol] = cleaned
    return book
