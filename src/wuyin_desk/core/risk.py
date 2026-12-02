"""下单前风控。返回空字符串表示通过，否则是给交易员看的原因。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RiskLimits:
    max_leverage: float = 20.0
    max_notional: float = 250_000.0
    daily_loss_halt: float = 3_000.0
    max_positions: int = 6

    def to_dict(self) -> dict:
        return {
            "max_leverage": self.max_leverage,
            "max_notional": self.max_notional,
            "daily_loss_halt": self.daily_loss_halt,
            "max_positions": self.max_positions,
        }

    @classmethod
    def from_dict(cls, raw: dict | None) -> "RiskLimits":
        raw = raw or {}
        base = cls()
        return cls(
            max_leverage=float(raw.get("max_leverage", base.max_leverage)),
            max_notional=float(raw.get("max_notional", base.max_notional)),
            daily_loss_halt=float(raw.get("daily_loss_halt", base.daily_loss_halt)),
            max_positions=int(raw.get("max_positions", base.max_positions)),
        )


@dataclass
class PositionRisk:
    side: str
    qty: float
    mark: float
    margin_mode: str


def pretrade(
    limits: RiskLimits,
    *,
    side: str,
    symbol: str,
    qty: float,
    leverage: float,
    est_price: float,
    reduce_only: bool,
    order_type: str,
    price: float | None,
    stop_price: float | None,
    equity: float,
    day_start_equity: float,
    available: float,
    positions: dict[str, PositionRisk],
    margin_needed: float,
    projected_notional: float,
    opens_new_symbol: bool,
) -> str:
    if qty <= 0 or qty != qty:
        return "数量必须大于 0"
    if leverage <= 0:
        return "杠杆无效"
    if leverage - limits.max_leverage > 1e-9:
        return f"杠杆 {leverage:g} 超过上限 {limits.max_leverage:g}"
    if order_type == "limit" and (price is None or price <= 0):
        return "限价无效"
    if order_type == "stop_limit" and (not price or price <= 0 or not stop_price or stop_price <= 0):
        return "止损限价需要触发价和委托价"
    if order_type in ("stop", "take_profit") and (not stop_price or stop_price <= 0):
        return "需要触发价"
    if side not in ("buy", "sell"):
        return "方向无效"
    if reduce_only:
        pos = positions.get(symbol)
        open_side = "long" if side == "buy" else "short"
        if pos is None or pos.qty <= 0 or pos.side == open_side:
            return "只减仓但没有可减仓位"
        return ""
    if limits.daily_loss_halt > 0 and equity <= day_start_equity - limits.daily_loss_halt:
        return "日亏损停机，仅允许减仓"
    if est_price <= 0 or est_price != est_price:
        return "无行情，无法做下单前检查"
    if projected_notional - limits.max_notional > 1e-6:
        return f"名义价值 {projected_notional:,.0f} 超过单品种上限 {limits.max_notional:,.0f}"
    if opens_new_symbol and len([p for p in positions.values() if p.qty > 0]) >= limits.max_positions:
        return f"持仓品种数已达上限 {limits.max_positions}"
    if margin_needed - available > 1e-6:
        return f"可用保证金不足：需要 {margin_needed:,.2f}，可用 {available:,.2f}"
    return ""
