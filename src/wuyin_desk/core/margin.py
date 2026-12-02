"""USDT 本位永续的保证金、未实现盈亏与强平价。

模型（v1，单一维持保证金率，不含交易所阶梯的 cum 项）：

- 多仓未实现 = (mark - entry) * qty
- 空仓未实现 = (entry - mark) * qty
- 初始保证金 = 名义价值 / 杠杆
- 维持保证金 = 名义价值 * mmr
- 当 权益 <= 维持保证金 时强平

逐仓多仓，权益 = isolated_margin + (mark - entry) * qty：

    mark = (entry * qty - isolated_margin) / (qty * (1 - mmr))

逐仓空仓：

    mark = (entry * qty + isolated_margin) / (qty * (1 + mmr))

全仓在此基础上把钱包余额和其他仓位的盈亏、维持保证金算进去。
其他仓位的标记价视为不变。
"""

from __future__ import annotations

import math

MMR_BY_BASE = {
    "BTC": 0.004,
    "ETH": 0.005,
    "SOL": 0.01,
    "BNB": 0.0065,
    "XRP": 0.01,
    "DOGE": 0.01,
}
DEFAULT_MMR = 0.01


def base_of(symbol: str) -> str:
    return symbol.split("/")[0].upper()


def mmr_for(symbol: str, default: float | None = None) -> float:
    if default is not None and base_of(symbol) not in MMR_BY_BASE:
        return default
    return MMR_BY_BASE.get(base_of(symbol), default if default is not None else DEFAULT_MMR)


def upl(side: str, entry: float, qty: float, mark: float) -> float:
    if qty <= 0 or mark <= 0 or entry <= 0:
        return 0.0
    if side == "long":
        return (mark - entry) * qty
    if side == "short":
        return (entry - mark) * qty
    return 0.0


def initial_margin(qty: float, price: float, leverage: float) -> float:
    if leverage <= 0 or qty <= 0 or price <= 0:
        return 0.0
    return qty * price / leverage


def maintenance_margin(qty: float, mark: float, mmr: float) -> float:
    if qty <= 0 or mark <= 0 or mmr <= 0:
        return 0.0
    return qty * mark * mmr


def margin_ratio(maint: float, equity: float) -> float:
    if equity <= 0:
        return math.inf
    if maint <= 0:
        return 0.0
    return maint / equity


def isolated_liq(side: str, entry: float, qty: float, isolated_margin: float, mmr: float) -> float:
    """逐仓强平价。保证金足够厚时多仓可能得到 0，表示价格归零仍未击穿。"""
    if qty <= 0 or entry <= 0 or mmr >= 1:
        return 0.0
    if side == "long":
        numer = entry * qty - isolated_margin
        denom = qty * (1.0 - mmr)
        if denom <= 0:
            return 0.0
        return max(0.0, numer / denom)
    if side == "short":
        numer = entry * qty + isolated_margin
        denom = qty * (1.0 + mmr)
        if denom <= 0:
            return 0.0
        return max(0.0, numer / denom)
    return 0.0


def cross_liq(
    side: str,
    entry: float,
    qty: float,
    mmr: float,
    wallet: float,
    other_upl: float = 0.0,
    other_maint: float = 0.0,
) -> float:
    """全仓下、其他合约标记价不变时，本合约的估算强平价。

    wallet 是可用于这条全仓的现金（已扣除逐仓锁住的保证金）。
    """
    if qty <= 0 or entry <= 0 or mmr >= 1:
        return 0.0
    if side == "long":
        numer = entry * qty - wallet - other_upl + other_maint
        denom = qty * (1.0 - mmr)
        if denom <= 0:
            return 0.0
        return max(0.0, numer / denom)
    if side == "short":
        numer = wallet + other_upl + entry * qty - other_maint
        denom = qty * (1.0 + mmr)
        if denom <= 0:
            return 0.0
        return max(0.0, numer / denom)
    return 0.0
