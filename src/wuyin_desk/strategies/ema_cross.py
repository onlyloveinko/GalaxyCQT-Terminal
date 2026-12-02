"""样本：EMA12 / EMA26 交叉。不构成收益承诺。"""

from wuyin_desk.strategies.interface import IStrategy


class EmaCrossSample(IStrategy):
    name = "EMA 交叉（样本）"
    description = "EMA12 上穿 EMA26 做多，下穿做空。样本策略，不构成收益承诺。"
    timeframe = "1h"
    can_short = True
    startup_candle_count = 60

    def populate_indicators(self, df, metadata):
        df["ema_fast"] = df["close"].ewm(span=12, adjust=False).mean()
        df["ema_slow"] = df["close"].ewm(span=26, adjust=False).mean()
        return df

    def populate_entry_trend(self, df, metadata):
        fast = df["ema_fast"]
        slow = df["ema_slow"]
        cross_up = (fast > slow) & (fast.shift(1) <= slow.shift(1))
        cross_dn = (fast < slow) & (fast.shift(1) >= slow.shift(1))
        df["enter_long"] = cross_up.fillna(False)
        df["enter_short"] = cross_dn.fillna(False)
        return df

    def populate_exit_trend(self, df, metadata):
        df["exit_long"] = df["enter_short"]
        df["exit_short"] = df["enter_long"]
        return df
