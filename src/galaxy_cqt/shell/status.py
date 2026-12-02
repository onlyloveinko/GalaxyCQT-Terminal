"""状态栏文案。每一项都有文字，颜色只是辅助。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DeskStatus:
    connection: str
    source: str
    latency: str
    quality: str
    account: str
    mode: str


def quality_label(connected: bool, replaying: bool, age_ms: int | None) -> str:
    if replaying:
        return "样本"
    if not connected:
        return "中断"
    if age_ms is None:
        return "等待"
    if age_ms < 2_000:
        return "实时"
    if age_ms < 10_000:
        return "延迟"
    return "陈旧"


def latency_label(age_ms: int | None) -> str:
    if age_ms is None or age_ms < 0:
        return "行情年龄 —"
    if age_ms < 1_000:
        return f"行情年龄 {age_ms} 毫秒"
    return f"行情年龄 {age_ms / 1000:.1f} 秒"


def connection_line(value: str) -> str:
    return f"连接 {value}"


def describe_status(
    *,
    connection: str,
    source: str,
    mode: str,
    account: str,
    connected: bool,
    replaying: bool,
    age_ms: int | None,
) -> DeskStatus:
    return DeskStatus(
        connection=connection or "连接中",
        source=source or "来源 —",
        latency=latency_label(age_ms),
        quality=quality_label(connected, replaying, age_ms),
        account=account or "账户 —",
        mode=mode or "模式 —",
    )
