"""样本：资金费率偏离后反向。不构成收益承诺。"""

import numpy as np

from galaxy_cqt.strategies.interface import IStrategy


class FundingBasisSample(IStrategy):
    name = "资金费偏离（样本）"
    description = "资金费率显著偏高时做空，显著偏低时做多。样本策略，不构成收益承诺。"
    timeframe = "1h"
    can_short = True
    startup_candle_count = 48

    def populate_indicators(self, df, metadata):
        rate = df["funding_rate"] if "funding_rate" in df.columns else 0.0
        series = rate if hasattr(rate, "rolling") else df["close"] * 0.0
        mean = series.rolling(24, min_periods=8).mean()
        std = series.rolling(24, min_periods=8).std()
        df["funding_z"] = (series - mean) / std.replace(0, np.nan)
        return df

    def populate_entry_trend(self, df, metadata):
        z = df["funding_z"]
        df["enter_short"] = (z > 1.5).fillna(False)
        df["enter_long"] = (z < -1.5).fillna(False)
        return df

    def populate_exit_trend(self, df, metadata):
        z = df["funding_z"]
        df["exit_short"] = (z < 0.2).fillna(False)
        df["exit_long"] = (z > -0.2).fillna(False)
        return df
