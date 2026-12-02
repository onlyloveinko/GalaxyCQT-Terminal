from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path

from galaxy_cqt.paths import user_strategy_dir
from galaxy_cqt.strategies.ema_cross import EmaCrossSample
from galaxy_cqt.strategies.funding_basis import FundingBasisSample
from galaxy_cqt.strategies.interface import IStrategy

BUILTIN: list[type[IStrategy]] = [EmaCrossSample, FundingBasisSample]

TEMPLATE = '''"""用户策略。本地 Python，加载时会在本机执行。"""

from galaxy_cqt.strategies.interface import IStrategy


class MyStrategy(IStrategy):
    name = "我的策略"
    description = "在这里写一句说明。样本不构成收益承诺。"
    timeframe = "1h"
    can_short = True
    startup_candle_count = 60

    def populate_indicators(self, df, metadata):
        df["ema_fast"] = df["close"].ewm(span=12, adjust=False).mean()
        df["ema_slow"] = df["close"].ewm(span=26, adjust=False).mean()
        return df

    def populate_entry_trend(self, df, metadata):
        fast, slow = df["ema_fast"], df["ema_slow"]
        df["enter_long"] = ((fast > slow) & (fast.shift(1) <= slow.shift(1))).fillna(False)
        df["enter_short"] = ((fast < slow) & (fast.shift(1) >= slow.shift(1))).fillna(False)
        return df

    def populate_exit_trend(self, df, metadata):
        df["exit_long"] = df["enter_short"]
        df["exit_short"] = df["enter_long"]
        return df
'''


def _classes_in(module) -> list[type[IStrategy]]:
    found: list[type[IStrategy]] = []
    for obj in vars(module).values():
        if not inspect.isclass(obj) or not issubclass(obj, IStrategy) or obj is IStrategy:
            continue
        if obj.__module__ != module.__name__:
            continue
        found.append(obj)
    return found


def load_user_module(path: Path):
    spec = importlib.util.spec_from_file_location(f"galaxycqt_user_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def discover(extra_dir: Path | None = None) -> list[type[IStrategy]]:
    found: list[type[IStrategy]] = list(BUILTIN)
    directory = extra_dir or user_strategy_dir()
    if not directory.exists():
        return found
    for path in sorted(directory.glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            module = load_user_module(path)
        except Exception:
            continue
        found.extend(_classes_in(module))
    return found


def instantiate(cls: type[IStrategy]) -> IStrategy:
    return cls()
