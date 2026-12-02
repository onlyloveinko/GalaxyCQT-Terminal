from __future__ import annotations

import math

from galaxy_cqt.exchanges.symbols import BARS_PER_YEAR


def max_drawdown(curve: list[tuple[int, float]]) -> tuple[float, list[tuple[int, float]]]:
    peak = curve[0][1] if curve else 0.0
    worst = 0.0
    series: list[tuple[int, float]] = []
    for ts, equity in curve:
        peak = max(peak, equity)
        dd = (peak - equity) / peak if peak > 0 else 0.0
        worst = max(worst, dd)
        series.append((ts, dd))
    return worst, series


def sharpe(curve: list[tuple[int, float]], timeframe: str) -> float:
    if len(curve) < 3:
        return 0.0
    rets: list[float] = []
    for i in range(1, len(curve)):
        prev = curve[i - 1][1]
        if prev > 0:
            rets.append(curve[i][1] / prev - 1.0)
    if len(rets) < 2:
        return 0.0
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    std = math.sqrt(var)
    if std == 0:
        return 0.0
    return mean / std * math.sqrt(BARS_PER_YEAR.get(timeframe, 365 * 24))


def cagr(start_equity: float, end_equity: float, elapsed_ms: int) -> float:
    if start_equity <= 0 or elapsed_ms <= 0 or end_equity <= 0:
        return 0.0
    years = elapsed_ms / (365.25 * 24 * 3600 * 1000)
    if years <= 0:
        return 0.0
    return (end_equity / start_equity) ** (1.0 / years) - 1.0


def summarize(curve: list[tuple[int, float]], trades: list, timeframe: str, initial: float) -> dict:
    end = curve[-1][1] if curve else initial
    worst, dd = max_drawdown(curve)
    wins = [t for t in trades if t.net_pnl > 0]
    losses = [t for t in trades if t.net_pnl < 0]
    gross_win = sum(t.net_pnl for t in wins)
    gross_loss = -sum(t.net_pnl for t in losses)
    elapsed = (curve[-1][0] - curve[0][0]) if len(curve) >= 2 else 0
    bars = [t.bars for t in trades]
    return {
        "initial_equity": initial,
        "end_equity": end,
        "net_profit": end - initial,
        "total_return": (end / initial - 1.0) if initial else 0.0,
        "cagr": cagr(initial, end, elapsed),
        "max_drawdown": worst,
        "sharpe": sharpe(curve, timeframe),
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": (len(wins) / len(trades)) if trades else 0.0,
        "profit_factor": (gross_win / gross_loss) if gross_loss > 0 else (math.inf if gross_win > 0 else 0.0),
        "avg_win": (gross_win / len(wins)) if wins else 0.0,
        "avg_loss": (-gross_loss / len(losses)) if losses else 0.0,
        "fees": sum(t.fee for t in trades),
        "funding": sum(t.funding for t in trades),
        "slippage": sum(t.slippage_cost for t in trades),
        "longs": sum(1 for t in trades if t.side == "long"),
        "shorts": sum(1 for t in trades if t.side == "short"),
        "liquidations": sum(1 for t in trades if t.reason == "liquidation"),
        "avg_bars": (sum(bars) / len(bars)) if bars else 0.0,
        "drawdown_series": dd,
    }
