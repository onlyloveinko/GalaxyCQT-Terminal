# Galaxy CryptoQuantandTrading Terminal

缩写 GalaxyCQT Terminal。简称_缩写是「GalaxyCQT Terminal」。这是 USDT 本位永续合约交易台，给看盘、模拟下单和回测用。

当前版本 2.2.0。演示和模拟在本机撮合，不需要 API 密钥。实盘默认不能发单，交易菜单里「允许发单」并输入 ARM 之后，才经 CCXT 发单。样本策略只说明接口，不构成收益承诺。

下面这张图是演示模式连上 OKX 公开行情后的盘面。底栏那笔 0.01 BTC 多仓是本机模拟市价买入，没有发到交易所。

![GalaxyCQT Terminal 盘面：K 线、盘口、逐笔、委托票和模拟持仓](docs/images/desk.png)

界面分层、五套工作区和模块边界写在 [docs/v2/architecture.md](docs/v2/architecture.md)。交易和行情模块没有换。Ctrl+K 打开命令面板。

![命令面板：工作区、模式和面板](docs/images/command.png)

## 盘面

窗口从上到下是顶栏、工作区、行情条、盘面和状态栏。顶栏是品种搜索。工作区是看盘、足迹、短线、回测、账户，每一套记住自己的面板。行情条是最新价、24 小时涨跌、标记价、指数价、资金费和距下次结算的倒计时。看盘时中间是 K 线，右侧是多列足迹，再往右是盘口和逐笔，最右是委托票和账户。足迹工作区把中间的图换成足迹，不再在右侧重复画一遍。短线和回测把右侧足迹栏收起。底栏是持仓、当前委托、条件单、成交、历史和日志。状态栏写连接、来源、行情年龄、质量、权益、模式和香港时间。

图上的周期是 1 分钟、5 分钟、15 分钟、1 小时、4 小时、1 日。可以叠 EMA 和 VWAP。左上角跟着十字线显示开高低收、涨跌和成交量，时间轴是香港时间。K 线默认用 TradingView Lightweight Charts 4.2.1（Apache-2.0）。WebEngine 起不来时改用内置 Qt 绘图，菜单「视图 → 图表」可以手动切换，画线两边都在。

图左侧是画线工具，画法和 TradingView 一样锁在时间和价格上：十字线、选择、趋势线、射线、水平线、水平射线、矩形、斐波那契回撤、文字、测量。磁铁会吸到最近一根 K 线的开高低收。选中后可以拖端点，Delete 删除，清除只清当前合约。画线写进本机配置，换周期还在。足迹、TPO 和热力图用同一套价格轴，买卖拆分只来自真实逐笔。

界面底色 `#0B0F14`，面板 `#111821`，强调色 `#4C9AFF`。涨 `#26C281`，跌 `#F05B64`。文字用阿里巴巴普惠体 3.0。拖标题栏可以把图表、订单流、盘口、自选、委托和底栏换到上下左右。盘口里面的分割条分开盘口和逐笔。足迹图和右侧订单流按住拖动平移，滚轮缩放，双击回到默认视野。

## 安装

需要 Python 3.11 或更新版本。

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Windows 上 PySide6 会带上 Qt。Linux 上还要有图形会话，以及 Qt 的 xcb 平台插件（常见缺的是 `libxcb` 和 `libxkbcommon`）。没有显示器时界面起不来。

## 运行

```bash
galaxy-cqt
```

或：

```bash
PYTHONPATH=src python -m galaxy_cqt
```

第一次进入的是演示账户，默认 100,000 USDT，只放在内存里。菜单「文件 → 重置演示账户」可以清空。切到「模拟」后，持仓和委托写在本机应用数据目录的 `paper_account.json`。

应用数据目录：

- Windows：`%APPDATA%\GalaxyCQT\galaxy-cqt`
- macOS：`~/Library/Application Support/galaxy-cqt`
- Linux：`~/.local/share/galaxy-cqt`

可用环境变量 `GALAXY_CQT_DATA_DIR` 改到别处。布局、自选和最近一次回测都放在这个目录。以前用 `wuyin-desk` 这个目录名保存的模拟账户不会自动迁过来。

行情线程：`GALAXY_CQT_FEED=native`（默认）、`pro`（ccxt.pro）、`auto`（原生失败后再试 pro）。

## 演示、模拟、实盘

支持 Binance USDT-M、Bybit Linear、OKX SWAP。行情走交易所公开 WebSocket，带标记价、指数价和资金费。CCXT 负责历史 K 线、市场精度和实盘委托。某个交易所连不上时，会按 Binance → OKX → Bybit 切换。都没有行情时，状态栏写成「样本回放」，盘面用内置样本继续走，不假装那是实时成交。

| 模式 | 行情 | 委托 |
| --- | --- | --- |
| 演示 | 公开行情，失败则样本回放 | 本地撮合，重启即失 |
| 模拟 | 同上 | 本地撮合，写入本机文件 |
| 实盘 | 公开行情仍是主网 | 还不能发单时直接拒绝；允许后经 CCXT 发送 |

实盘密钥存在本机加密文件里。系统有钥匙串时，主密钥放进钥匙串。设置里留空的字段不会覆盖已经保存的密钥。也可以用环境变量，不要写进仓库：

```text
BINANCE_API_KEY  BINANCE_API_SECRET
BYBIT_API_KEY    BYBIT_API_SECRET
OKX_API_KEY      OKX_API_SECRET  OKX_PASSPHRASE
```

`.env.example` 里只有空占位。不要把填好的 `.env` 提交。

允许发单只在本次运行有效，关掉程序就停。交易菜单「允许发单」要求输入 `ARM`。每一笔实盘委托、全平和全部撤单都会再问一次。勾选测试网只影响 REST，公共行情仍是主网，状态栏会写明。

## 下单

右侧委托票支持市价、限价、止损、止损限价，以及只减仓、只做 Maker、止盈止损、杠杆、全仓或逐仓。

市价按对手价加滑点成交。限价先挂着，最新价穿过才以 Maker 成交。只做 Maker 如果会立刻吃单，就拒绝。只减仓不能把仓位反向开出去。止损：买入在最新价大于等于触发价时触发，卖出在最新价小于等于触发价时触发。开仓成交后，止盈和止损会挂成只减仓条件单。

下单前会检查最大杠杆、单品种名义、持仓品种数和当日亏损停机。触及日亏损后，只允许只减仓。一键全平先撤单，再市价只减仓。净头寸是单向的，没有双向持仓。

资金费按交易所给出的下次结算时间计提。第一次只记下时间，真正跨过那个时刻才从钱包扣或加。强平用单一维持保证金率，不是交易所的完整阶梯保证金。

## 订单流

足迹、TPO 和盘口热力图只用已经发生的逐笔和盘口。启动后会回补最近一段公开成交。更早的 K 线仍然只有开高低收，不会拿 K 线去猜买卖。覆盖不到一个交易日时，列宽和 TPO 括号会按这段逐笔缩短，图上写明实际覆盖了多久。

看盘时，K 线右侧是足迹栏。每一列是一小段时间，格子左边是主动卖，右边是主动买。栏可以拖窄，视图菜单「面板 → 订单流」可以关掉。这一次打开最多记住 8 个合约的逐笔，每个合约最多 24000 笔。换品种会把刚才的逐笔和盘口带回来，换交易所会清空，关掉软件就没了。

足迹工作区把中间的图换成足迹，并把右侧栏收起，所以同一份逐笔只画一次。格子里写主动卖 × 主动买。同一批成交的量分布画在足迹列的右侧，虚线是 POC、VAH、VAL。短线和回测工作区默认不显示这栏。

![足迹：最近公开逐笔分成多列，右侧是量分布](docs/images/footprint.png)

TPO 盖满一个交易日时每 30 分钟一个字母。逐笔更短时括号跟着缩短，并标出 POC 和 70% 价值区。

![TPO：按逐笔覆盖长度画出的字母和价值区](docs/images/tpo.png)

热力图大约两秒一列，颜色是当时的挂单量，只含公开盘口里看得到的档位。它不是清算热力图，也不是历史深度档案。

![盘口热力图：两秒一列的挂单量](docs/images/heatmap.png)

切到「足迹」后，底栏换成清算、时段、GEX 和深度，用下拉切换。切到「回测」后，底栏换成回测。

时段成交额按香港时间。亚盘 08–16，欧盘 16–24，美盘 00–08。柱子按小时，绿是主动买的名义额，红是主动卖。

![时段成交额：香港时间 17 点这一小时的主动买卖](docs/images/session.png)

清算热力图来自交易所公开强平。卖出是多头被平，画成红；买入是空头被平，画成绿。只统计当前合约。这段截图里 OKX 没有推送 BTCUSDT 的强平，所以没有放一张空白图。有推送时，这一页会按价格和时间铺开。

GEX 用 OKX 期权的 gamma 和持仓币数估算：gamma × 持仓币数 × 现货² × 1%。假设做市商是期权空头，所以看涨为负、看跌为正。这不是交易所公布的数字，也不是永续持仓。现货用盘面最新价。没有这条期权链时，页面写明原因。

![GEX：OKX 期权链上、靠近现货的执行价](docs/images/gex.png)

深度按距最新价 0.02%、0.05%、0.10%、0.20% 汇总买量和卖量，下面是累计深度。公开 400 档常常到不了最宽的那一档，两条数字一样时，说明更宽带已经到了可见盘口的边缘。

![盘口深度：分档不平衡和累计买卖曲线](docs/images/depth.png)

## 回测

「回测」工作区的下半屏可以选择内置样本、当前图表或在线下载。内置样本是 BTCUSDT 和 ETHUSDT 的 15 分钟与 1 小时，带资金费。在线历史的翻页不如样本稳，对过结论时优先用内置样本。点一笔成交，图会跳到开仓那根 K，并暂停实时 K 线，直到离开这个工作区。

时序：信号在这根 K 线收盘时产生，下一根开盘才成交。同一根里先处理更近的止损，再看强平。样本最后一根按收盘价平仓，原因记为「样本结束」，这不是盘中信号。指标可以一次算完全部，但必须是因果的，不能用未来 K 线。

结果里有权益、回撤、总收益、年化、最大回撤、夏普、胜率、盈亏比、手续费、资金费、滑点和强平次数，以及成交表。夏普用样本标准差，按加密货币一年 365 天换算。最近一次结果写在应用数据目录的 `backtests/last.json`。

下面是内置 BTCUSDT 1 小时样本上的 EMA 交叉。曲线和成交表是这次回测算出来的，不构成收益承诺。

![回测：EMA 交叉样本的权益、回撤和成交](docs/images/backtest.png)

## 策略

策略是 Python 里的 `IStrategy`，三个方法和 Freqtrade 一样：`populate_indicators`、`populate_entry_trend`、`populate_exit_trend`。内置两份样本：

- EMA 交叉（样本）
- 资金费基差（样本）

菜单「策略 → 编辑策略」可以查看样本，或把代码保存到应用数据目录的 `strategies/`。保存时会在本机执行这个文件来确认能加载。策略和普通 Python 一样有本机权限，只加载你自己写的文件。界面不会自动把策略接到模拟盘或实盘上，要在回测页选中它再运行。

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

## 菜单和快捷键

| 菜单 | 作用 |
| --- | --- |
| 文件 → 设置 | 交易所、杠杆、手续费、滑点、风控、密钥 |
| 文件 → 重置演示账户 | 清空内存里的演示账户 |
| 交易 → 演示 / 模拟 / 实盘 | 切换撮合方式 |
| 交易 → 允许发单 / 停止发单 | 输入 `ARM` 后，本次运行可以发实盘单。停止发单立即关掉 |
| 交易 → 一键全平 / 全部撤单 | 先确认，再撤单或市价只减仓 |
| 视图 → 交易所 | Binance、Bybit、OKX |
| 视图 → 图表 | TradingView 或内置 K 线 |
| 视图 → 持仓线 | 在图上画开仓价 |
| 策略 → 编辑策略 / 重新加载 | 写策略文件，或重新扫描 |
| 帮助 → 快捷键 / 关于 | 键位。关于里写着当前版本 |

| 快捷键 | 作用 |
| --- | --- |
| Ctrl+K | 命令面板：工作区、模式、面板 |
| Ctrl+1 … Ctrl+4 | 持仓、当前委托、条件单、成交 |
| Esc | 画线时回到十字线；对话框里则关闭 |
| Delete | 点在 K 线上时，删除选中的画线 |
| Ctrl+Shift+F | 一键全平 |
| Ctrl+Shift+L | 设置 |

帮助菜单里的快捷键说明和这张表一致。

## 模块

- `core` 数据模型、保证金、风控、配置、密钥、订单流计算
- `exchanges` 代码表、CCXT REST、公开 WebSocket、模拟撮合、实盘通道
- `backtest` 回测引擎、指标、内置样本
- `strategies` 策略接口和加载
- `ui` 界面。界面不直接碰 websocket

## 测试

```bash
PYTHONPATH=src python -m pytest tests -q
```

覆盖回测没有前视、手续费、资金费和强平记账，委托状态、只减仓、日亏损停机，还不能发单的实盘不会发单，以及足迹、价值区、TPO、时段和 GEX 的符号。

## Windows 打包

在 Windows 上安装好依赖后，于仓库根目录执行：

```bash
pyinstaller packaging/galaxy-cqt.spec
```

生成 `dist/GalaxyCQT/GalaxyCQT.exe`。规格文件会收进 `galaxy_cqt` 的字体、样本和图表脚本，并声明 CCXT 与 Qt WebEngine。这里没有交叉编译出 Windows 可执行文件。

## English

Galaxy CryptoQuantandTrading Terminal (GalaxyCQT Terminal) 2.2.0 is a desktop program for USDT-margined perpetual futures on Binance USDT-M, Bybit linear, and OKX SWAP. It is Python and PySide6, not a website. Demo and paper trading fill locally from public market data and need no API keys. Live trading cannot send orders until you choose 允许发单 and type `ARM`. Each live order asks again. Sample strategies explain the interface. They are not an edge.

Drag a panel title to move the chart, footprint rail, book, watchlist, ticket, or bottom blotter to any edge. The splitter inside the book separates the ladder and the tape. On a footprint, drag to pan, scroll to zoom, and double-click to reset. The UI font is Alibaba PuHuiTi 3.0.

![GalaxyCQT Terminal desk on OKX public data, with a local demo fill](docs/images/desk.png)

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
galaxy-cqt
```

The window title is GalaxyCQT Terminal. Five workspaces remember their own panels: 看盘, 足迹, 短线, 回测, and 账户. On 看盘 the candle chart keeps a footprint rail on its right, with aggressive sells on the left of each cell and aggressive buys on the right. 足迹 moves that footprint into the chart and hides the rail, so the same prints are not drawn twice. 短线 and 回测 hide the rail. The footprint workspace's lower pane holds public liquidations, Hong Kong session volume, an OKX options GEX estimate under a dealer-short assumption, and order-book depth. The heatmap mode is the visible book, not a liquidation map. This process keeps prints for up to eight symbols. Backtests fill on the next bar's open. There is no look-ahead. Quantity is not sized from account risk.

The chart, footprint rail, book, and tape sit in one splitter, so they resize along that bar and do not move to another edge. The watchlist, order ticket, account, context, and blotter are the panels you drag by the title. Interface text is IBM Plex Sans and prices are IBM Plex Mono. Those files have no Chinese glyphs, so Chinese falls back to the system font.

On Windows, `pyinstaller packaging/galaxy-cqt.spec` builds `dist/GalaxyCQT/GalaxyCQT.exe`. The rest of this file is the full guide in Chinese.
