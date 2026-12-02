# GalaxyCQT V2.0

Sprint 0 把现有终端收成一套可停靠的专业桌面框架。交易、行情和回测引擎保持原样。

## 产品方向

GalaxyCQT 先做成可靠的 Crypto 微观结构研究终端，再扩展成多资产工作站。

- 数据、事件和计算在界面之外。界面只订阅结果。
- 订单流是核心能力：足迹、盘口、TPO、历史流动性，都建立在真实逐笔上。
- 资产扩展按市场适配器进行。这一版只有 USDT 本位永续。美股、ETF 和宏观数据不进这一层。

## 界面分层

主窗口从上到下是五层：

| 层 | 现在落在 |
| --- | --- |
| Global Header | 品种搜索、联动组 |
| Navigation | 工作区切换、保存、重命名、恢复默认 |
| Workspace | 图、盘口、逐笔，以及可停靠面板 |
| Context Panel | 「上下文」面板：品种、周期、联动组、十字线价格 |
| Status Bar | 连接、来源、延迟、质量、账户、模式。每一项都有文字 |

行情仍由 `Session` 在界面外接收，再用 Qt 信号送进面板。WebSocket 不放进控件。订单流刷新保持 400 毫秒一拍，不在主线程里拉历史。

## 模块

| 模块 | 职责 | 是否依赖 Qt |
| --- | --- | --- |
| `shell/tokens.py` | 颜色、字号、间距 | 否 |
| `shell/workspace.py` | 五个预设工作区和本机覆盖 | 否 |
| `shell/links.py` | 品种、周期、十字线联动组 | 否 |
| `shell/commands.py` | 命令注册和筛选 | 否 |
| `shell/search.py` | 品种搜索 | 否 |
| `shell/status.py` | 状态栏文案和质量判断 | 否 |
| `shell/docks.py` | 面板标识、显隐、浮动、标题状态 | 是 |
| `shell/widgets.py` | 顶栏、导航、命令面板、状态条 | 是 |
| `ui/` | 现有图、委托、回测、订单流 | 是 |
| `core/` `exchanges/` `backtest/` | 交易和行情 | 否 |

`ui/theme.py` 从令牌取色。旧的名字还在，所以已有样式表不用改调用方。

## 工作区

预设五套：Market Overview、Order Flow、Scalping、Quant Research、Portfolio。Order Flow 打开足迹图。保存会记下面板显隐、图表模式和停靠状态。默认会回到预设。

## 联动

组是 `off`、`A`、`B`、`C`。同一组的面板接收品种、周期和十字线。`off` 不向外传播。当前盘面只有一张图，联动总线已经按面板标识接好，后面加第二张图时不用改交易代码。

## 兼容

入口仍是 `galaxy-cqt`。窗口标题仍是 GalaxyCQT Terminal。演示、模拟、实盘、画线、回测和订单流都还在原来的面板里。快捷键 Ctrl+K 打开命令面板。

## 盘面

下面三张图是 2026-12-02 20:43（新加坡时间）连上 OKX 公开行情后拍的。底栏 0.01 BTC 多仓是本机演示成交，没有发到交易所。足迹和 TPO 只覆盖启动后回补到的公开逐笔。

![Market Overview](../images/desk.png)

![Order Flow](../images/footprint.png)

![命令面板](../images/command.png)

## 还没做

- 图上的 Lightweight Charts 仍用上一版的深色，没有逐像素改成新令牌。
- 订单流画布里的颜色也还是旧色值。
- 没有第二市场适配器，也没有新的订单流指标。
- 工作区保存的是 Qt 停靠状态，不保证换机器后像素级一致。
