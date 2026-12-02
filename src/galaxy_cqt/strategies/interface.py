"""与 Freqtrade IStrategy 同形的三个入口。

populate_indicators 只能使用当前行及更早的数据。
populate_entry_trend / populate_exit_trend 写布尔列：

- enter_long / enter_short
- exit_long / exit_short

引擎在该 K 线收盘读取信号，下一根开盘才成交。
止损和止盈返回绝对价格；返回 None 表示不使用。
"""

from __future__ import annotations


class IStrategy:
    INTERFACE = "galaxycqt.istrategy.v1"
    name = "unnamed"
    description = ""
    timeframe = "1h"
    can_short = True
    startup_candle_count = 30

    def populate_indicators(self, df, metadata: dict):
        return df

    def populate_entry_trend(self, df, metadata: dict):
        df["enter_long"] = False
        df["enter_short"] = False
        return df

    def populate_exit_trend(self, df, metadata: dict):
        df["exit_long"] = False
        df["exit_short"] = False
        return df

    def stop_price(self, side: str, entry: float, row):
        return None

    def take_profit(self, side: str, entry: float, row):
        return None
