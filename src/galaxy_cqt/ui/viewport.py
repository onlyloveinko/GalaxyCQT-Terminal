"""足迹图视口。不依赖 Qt，平移和缩放只改价格区间和可见列。"""

from __future__ import annotations


def apply_price_window(lo: float, hi: float, zoom: float, offset: float) -> tuple[float, float, float]:
    """把价格区间按缩放和拖动偏移收成当前视口。返回新的下沿、上沿和原始跨度。"""
    span = max(hi - lo, max(abs(hi), abs(lo), 1.0) * 1e-6)
    view = span / min(max(zoom, 0.35), 8.0)
    center = (lo + hi) / 2 + offset
    return center - view / 2, center + view / 2, span


def slice_columns(bars: list, visible: int, shift: float) -> list:
    """从最新一列往左取 visible 列。shift 是再往历史方向挪开的列数。"""
    if not bars:
        return []
    count = max(1, min(int(visible), len(bars)))
    skipped = max(0, min(int(shift), len(bars) - count))
    end = len(bars) - skipped
    return bars[end - count : end]
