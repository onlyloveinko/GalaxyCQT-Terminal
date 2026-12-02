# Galaxy CryptoQuantandTrading Terminal

缩写 GalaxyCQT Terminal。窗口标题是「GalaxyCQT Terminal」。这是 USDT 本位永续合约交易台。

演示和模拟在本机撮合，不需要 API 密钥，打开就能看盘、下模拟单、跑回测。实盘默认关闭，武装后才经 CCXT 发单。样本策略只说明接口，不构成收益承诺。

支持 Binance USDT-M、Bybit Linear、OKX SWAP。行情走交易所公开 WebSocket（标记价、指数价、资金费）。CCXT 负责历史 K 线、市场精度和实盘委托。某个交易所连不上时，会按 Binance → OKX → Bybit 切换；都没有行情时，状态栏写成「样本回放」，盘面用内置样本继续走，不假装那是实时成交。

## 安装

需要 Python 3.11 或更新版本。

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Linux 上跑界面还需要 Qt 的图形库（WebEngine、xcb、字体）。Windows 安装 PySide6 时一般会带上。

## 运行

```bash
galaxy-cqt
```

或：

```bash
PYTHONPATH=src python -m galaxy_cqt
```

第一次进入的是演示账户，默认 100,000 USDT，存在内存里。菜单「文件 → 重置演示账户」可以清空。切到「模拟」后，持仓和委托写在本机应用数据目录的 `paper_account.json`。

应用数据目录：

- Windows：`%APPDATA%\GalaxyCQT\galaxy-cqt`
- macOS：`~/Library/Application Support/galaxy-cqt`
- Linux：`~/.local/share/galaxy-cqt`

可用环境变量 `GALAXY_CQT_DATA_DIR` 改到别处。布局、自选和最近一次回测都放在这个目录。

## 演示、模拟、实盘

| 模式 | 行情 | 委托 |
| --- | --- | --- |
| 演示 | 公开行情，失败则样本回放 | 本地撮合，重启即失 |
| 模拟 | 同上 | 本地撮合，写入本机文件 |
| 实盘 | 公开行情仍是主网 | 未武装时直接拒绝；武装后经 CCXT 发送 |

实盘密钥存在本机加密文件里（有系统钥匙串时用钥匙串）。设置里留空的字段不会覆盖已保存的密钥。也可以用环境变量，不写进仓库：

```text
BINANCE_KEY  BINANCE_SECRET
BYBIT_KEY    BYBIT_SECRET
OKX_KEY      OKX_SECRET  OKX_PASSWORD
```

`.env.example` 里只有空占位。不要把填好的 `.env` 提交。

武装只在本次运行有效。交易菜单「武装实盘」要求输入 `ARM`。每一笔实盘委托、全平和全部撤单都会再问一次。测试网同样要武装。勾选测试网只影响 REST，公共行情仍是主网，状态栏会写明。

## 下单

右侧委托票支持市价、限价、止损、止损限价，只减仓、只做 Maker、止盈止损、杠杆、全仓或逐仓。

市价按对手价加滑点成交。限价挂在盘口上，最新价穿过才以 Maker 成交。只做 Maker 如果会立刻吃单，就拒绝。只减仓不能把仓位反向开出去。止损：买入在最新价大于等于触发价时触发，卖出在最新价小于等于触发价时触发。开仓成交后，止盈和止损会挂成只减仓条件单。

下单前会检查最大杠杆、单品种名义、持仓品种数和当日亏损停机。触及日亏损后，只允许只减仓。一键全平先撤单，再市价只减仓。

资金费按交易所给出的下次结算时间计提。第一次只记下时间，真正跨过那个时刻才从钱包扣或加。强平用维持保证金公式，不是交易所的完整阶梯。

## 回测

底栏「回测」页可以选择内置样本、当前图表或在线下载。内置样本是 BTCUSDT 和 ETHUSDT 的 15 分钟与 1 小时，带资金费。

时序：信号在这根 K 线收盘时产生，下一根开盘才成交。同一根里先处理更近的止损，再看强平。样本最后一根按收盘价平仓，原因记为「样本结束」，这不是盘中信号。指标可以一次算完全部，但必须是因果的，不能用未来 K 线。

结果里有权益、回撤、总收益、年化、最大回撤、夏普、胜率、盈亏比、手续费、资金费、滑点和强平次数，以及成交表。夏普用样本标准差，按加密货币一年 365 天换算。最近一次结果写在应用数据目录的 `backtests/last.json`。

## 订单流

图上的「足迹」「TPO」「热力图」和右侧量分布，只用本机收到的逐笔和盘口，不回补更早的买卖拆分。足迹按当前周期分栏，格子够高时写出主动买 × 主动卖。TPO 每 30 分钟一个字母。热力图约两秒一列，颜色是挂单量。量分布标出 POC 和 70% 价值区。

底栏「订单流」还有清算热力图、香港时间的时段成交额、盘口深度，以及 GEX。清算来自交易所公开强平：卖出是多头被平，买入是空头被平。GEX 用 OKX 期权的 gamma 和持仓币数估算，假设做市商是期权空头，不是交易所公布的数字，也不是永续持仓。

## 策略

策略是 Python 里的 `IStrategy`，三个方法和 Freqtrade 一样：`populate_indicators`、`populate_entry_trend`、`populate_exit_trend`。内置两份样本：

- EMA 交叉（样本）
- 资金费基差（样本）

菜单「策略 → 编辑策略」可以查看样本，或把代码保存到应用数据目录的 `strategies/`。保存时会在本机执行这个文件来确认能加载。策略和普通 Python 一样有本机权限，只加载你自己写的文件。

最小骨架：

```python
from galaxy_cqt.strategies.interface import IStrategy

class MyStrategy(IStrategy):
    name = "我的策略"
    description = "样本不构成收益承诺。"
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
```

改完后在回测页选中它再运行。界面不会把样本策略说成有优势。

## 模块

- `core` 数据模型、保证金、风控、配置、密钥
- `exchanges` 代码表、CCXT REST、公开 WebSocket、模拟撮合、实盘通道
- `backtest` 回测引擎、指标、内置样本
- `strategies` 策略接口和加载
- `ui` 界面。界面不直接碰 websocket

行情线程：`GALAXY_CQT_FEED=native`（默认）、`pro`（ccxt.pro）、`auto`（原生失败后再试 pro）。

## 测试

```bash
PYTHONPATH=src python -m pytest tests -q
```

覆盖回测没有前视、手续费、资金费和强平记账，以及委托状态、只减仓、日亏损停机和未武装实盘不会发单。

## Windows 打包

在 Windows 上安装好依赖后，于仓库根目录执行：

```bash
pyinstaller packaging/galaxy-cqt.spec
```

生成 `dist/GalaxyCQT/GalaxyCQT.exe`。规格文件会收进 `galaxy_cqt` 的字体、样本和图表脚本，并声明 CCXT 与 Qt WebEngine。没有在 Linux 上交叉编译 Windows 可执行文件。

## 界面

画布 `#0A0C0F`，面板 `#111418`，强调色 `#D4A017`。涨 `#3DDC97`，跌 `#F0616D`。文字是 IBM Plex Sans，价格和数量是 IBM Plex Mono。

顶栏是最新价、标记价、指数价、资金费和倒计时。左边自选，中间 K 线，旁边量分布、盘口和逐笔，右边委托和账户，底栏是持仓、委托、条件单、成交、历史、回测、订单流和日志。状态栏有连接、交易所、香港时间，以及演示 / 模拟 / 实盘。

快捷键：`Ctrl+1` 到 `Ctrl+8` 切底栏，`Ctrl+Shift+F` 全平，`Ctrl+Shift+L` 打开设置。

K 线默认用 TradingView Lightweight Charts 4.2.1（Apache-2.0），嵌在页面里。WebEngine 不可用时改用内置 Qt 绘图，菜单「视图 → 图表」可以手动切换。IBM Plex 字体按 SIL Open Font License 随程序分发。

## English

Galaxy CryptoQuantandTrading Terminal (GalaxyCQT Terminal) is a desktop terminal for USDT-margined perpetual futures (Binance USDT-M, Bybit linear, OKX SWAP). Demo and paper trading fill locally with public market data and need no API keys. Live trading stays disarmed until you type `ARM`, and each live order asks again. Sample strategies are examples, not an edge.

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
galaxy-cqt
```

Backtests fill on the next bar's open. There is no look-ahead. On Windows, `pyinstaller packaging/galaxy-cqt.spec` builds `dist/GalaxyCQT/GalaxyCQT.exe`.
