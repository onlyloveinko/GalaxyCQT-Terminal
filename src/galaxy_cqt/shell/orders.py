"""下单之后底栏该停在哪一页。不依赖 Qt。"""

from __future__ import annotations


def blotter_index(status: str) -> int | None:
    """持仓 0，当前委托 1，条件单 2。拒绝时不切页。"""
    if status == "filled":
        return 0
    if status == "untriggered":
        return 2
    if status in ("open", "partial", "triggered"):
        return 1
    if status == "rejected":
        return None
    return None
