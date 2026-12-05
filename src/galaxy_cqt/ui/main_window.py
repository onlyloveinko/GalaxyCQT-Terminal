"""GalaxyCQT Terminal 主窗口。面板可停靠，状态栏标明连接、交易所、香港时间和模式。"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QPainter
from PySide6.QtWidgets import QApplication, QInputDialog, QLabel, QMainWindow, QSizePolicy, QSplitter, QStackedWidget, QVBoxLayout, QWidget

from galaxy_cqt.core.models import OrderRequest, now_ms
from galaxy_cqt.exchanges.paper import PaperBroker
from galaxy_cqt.exchanges.symbols import TIMEFRAMES, VENUES, display_symbol
from galaxy_cqt.shell.commands import CommandRegistry
from galaxy_cqt.shell.docks import DockRegistry
from galaxy_cqt.shell.links import LinkBus
from galaxy_cqt.shell.search import parse_symbol
from galaxy_cqt.shell.status import describe_status
from galaxy_cqt.shell.widgets import CommandPalette, HeaderBar, StatusStrip, WorkspaceBar
from galaxy_cqt.shell.workspace import WorkspaceBook
from galaxy_cqt.ui.backtest_panel import BacktestPanel
from galaxy_cqt.ui.blotter import Blotter
from galaxy_cqt.ui.chart import ChartPanel
from galaxy_cqt.ui.dialogs import AboutDialog, ArmDialog, SettingsDialog, ShortcutDialog, StrategyEditor, confirm
from galaxy_cqt.shell.orders import blotter_index
from galaxy_cqt.ui.flow import FlowBoard, OrderFlowRail, ProfileStrip
from galaxy_cqt.ui.formatters import clock_text
from galaxy_cqt.ui.panels import AccountPanel, BookPanel, OrderTicket, TickerBar, TradesTape, Watchlist
from galaxy_cqt.ui.session import Session
from galaxy_cqt.ui.theme import LINE, PANEL, mono


class MainWindow(QMainWindow):
    def __init__(self, session: Session):
        super().__init__()
        self.session = session
        self._snap = None
        self._conn_text = "连接中"
        self._freeze_chart = False
        self._status_note = ""
        self._status_until = 0
        self.setWindowTitle("GalaxyCQT Terminal")
        self.resize(1440, 900)
        self._fitted = False
        self._build_chrome()
        self._build_docks()
        self._build_menu()
        self._wire()
        self._install_shell()
        self._apply_config_view()
        self._restore()
        self.session.publish()
        self.session.start()
        self._chrome()
        if os.environ.get("GALAXY_CQT_SHOT"):
            QTimer.singleShot(10000, self._capture)

    def _build_chrome(self) -> None:
        self.ticker = TickerBar()
        self.ticker.setStyleSheet(f"background:{PANEL}; border-bottom:1px solid {LINE};")
        self.chart = ChartPanel()
        self.book = BookPanel()
        self.tape = TradesTape()
        self.watch = Watchlist()
        self.ticket = OrderTicket()
        self.account = AccountPanel()
        self.blotter = Blotter()
        self.backtest = BacktestPanel(self.session)
        self.flow_board = FlowBoard()
        self.profile = ProfileStrip()
        self.orderflow = OrderFlowRail()
        self.bottom = QStackedWidget()
        self.bottom.addWidget(self.blotter)
        self.bottom.addWidget(self.flow_board)
        self.bottom.addWidget(self.backtest)
        for panel in (self.chart, self.book, self.tape, self.watch, self.ticket, self.account, self.orderflow, self.bottom):
            panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        holder = QWidget()
        holder.setMinimumSize(0, 0)
        holder.setMaximumSize(0, 0)
        self.inner = QMainWindow()
        self.inner.setWindowFlags(Qt.WindowType.Widget)
        self.inner.setDockNestingEnabled(True)
        self.inner.setDockOptions(
            QMainWindow.DockOption.AnimatedDocks
            | QMainWindow.DockOption.AllowNestedDocks
            | QMainWindow.DockOption.AllowTabbedDocks
            | QMainWindow.DockOption.GroupedDragging
        )
        self.inner.setCentralWidget(holder)
        self.header = HeaderBar()
        self.nav = WorkspaceBar()
        self.context = QLabel("上下文")
        self.context.setFont(mono(12))
        self.context.setContentsMargins(8, 6, 8, 6)
        self.context.setWordWrap(True)
        shell = QWidget()
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(self.nav)
        layout.addWidget(self.ticker)
        layout.addWidget(self.inner, 1)
        self.setCentralWidget(shell)
        self.status_strip = StatusStrip()
        self.conn = self.status_strip.connection
        self.venue_label = self.status_strip.source
        self.mode_label = self.status_strip.mode
        self.clock = self.status_strip.clock
        bar = self.statusBar()
        bar.addWidget(self.status_strip, 1)
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._tick_clock)
        self._clock_timer.start()
        self._tick_clock()
        self._flow_timer = QTimer(self)
        self._flow_timer.setInterval(400)
        self._flow_timer.timeout.connect(self._refresh_flow)
        self._flow_timer.start()

    def _build_docks(self) -> None:
        self.docks = DockRegistry(self.inner)
        self.chart_dock = self.docks.register("chart", "图表", self.chart, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.watch_dock = self.docks.register("watch", "自选", self.watch, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.inner.splitDockWidget(self.watch_dock, self.chart_dock, Qt.Orientation.Horizontal)
        self.orderflow_dock = self.docks.register("orderflow", "订单流", self.orderflow, Qt.DockWidgetArea.RightDockWidgetArea)
        self.inner.splitDockWidget(self.chart_dock, self.orderflow_dock, Qt.Orientation.Horizontal)
        book_tape = QSplitter(Qt.Orientation.Vertical)
        book_tape.setHandleWidth(6)
        book_tape.setChildrenCollapsible(False)
        book_tape.addWidget(self.book)
        book_tape.addWidget(self.tape)
        book_tape.setSizes([340, 180])
        self.book_dock = self.docks.register("book", "盘口", book_tape, Qt.DockWidgetArea.RightDockWidgetArea)
        self.inner.splitDockWidget(self.orderflow_dock, self.book_dock, Qt.Orientation.Horizontal)
        self.ticket_dock = self.docks.register("ticket", "委托", self.ticket, Qt.DockWidgetArea.RightDockWidgetArea)
        self.inner.splitDockWidget(self.book_dock, self.ticket_dock, Qt.Orientation.Horizontal)
        self.account_dock = self.docks.register("account", "账户", self.account, Qt.DockWidgetArea.RightDockWidgetArea)
        self.context_dock = self.docks.register("context", "上下文", self.context, Qt.DockWidgetArea.RightDockWidgetArea)
        self.inner.splitDockWidget(self.ticket_dock, self.account_dock, Qt.Orientation.Vertical)
        self.inner.tabifyDockWidget(self.account_dock, self.context_dock)
        self.account_dock.raise_()
        self.blotter_dock = self.docks.register("blotter", "成交与持仓", self.bottom, Qt.DockWidgetArea.BottomDockWidgetArea)
        self.watch.setMinimumWidth(96)
        self.ticket.setMinimumWidth(140)
        self.blotter.setMinimumHeight(72)
        self.bottom.setMinimumHeight(72)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._fitted:
            return
        self._fitted = True
        item = self.workspace_book.get(self.session.cfg.workspace_id)
        if item.state:
            return
        QTimer.singleShot(0, self._fit_default_docks)

    def _fit_default_docks(self) -> None:
        width = max(self.inner.width(), 1)
        height = max(self.inner.height(), 1)
        blotter_h = min(190, max(96, height // 5))
        self.inner.resizeDocks([self.blotter_dock], [blotter_h], Qt.Orientation.Vertical)
        self.inner.resizeDocks(
            [self.watch_dock, self.chart_dock, self.orderflow_dock, self.book_dock, self.ticket_dock],
            [int(width * 0.13), int(width * 0.40), int(width * 0.16), int(width * 0.15), int(width * 0.16)],
            Qt.Orientation.Horizontal,
        )
        body = max(height - blotter_h, 160)
        self.inner.resizeDocks([self.ticket_dock, self.account_dock], [int(body * 0.58), int(body * 0.42)], Qt.Orientation.Vertical)

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("文件")
        settings = QAction("设置", self)
        settings.setShortcut(QKeySequence("Ctrl+Shift+L"))
        settings.triggered.connect(self._settings)
        reset = QAction("重置演示账户", self)
        reset.triggered.connect(self._reset_demo)
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(settings)
        file_menu.addAction(reset)
        file_menu.addSeparator()
        file_menu.addAction(quit_action)

        trade = self.menuBar().addMenu("交易")
        self._mode_group = QActionGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_actions = {}
        for text, mode in (("演示", "demo"), ("模拟", "paper"), ("实盘", "live")):
            action = QAction(text, self)
            action.setCheckable(True)
            action.setData(mode)
            action.triggered.connect(lambda _checked=False, value=mode: self._set_mode(value))
            self._mode_group.addAction(action)
            trade.addAction(action)
            self._mode_actions[mode] = action
        trade.addSeparator()
        arm = QAction("允许发单", self)
        arm.triggered.connect(self._arm)
        disarm = QAction("停止发单", self)
        disarm.triggered.connect(self._disarm)
        flat = QAction("一键全平", self)
        flat.setShortcut(QKeySequence("Ctrl+Shift+F"))
        flat.triggered.connect(lambda: self._flatten(None))
        cancel = QAction("全部撤单", self)
        cancel.triggered.connect(self._cancel_all)
        trade.addAction(arm)
        trade.addAction(disarm)
        trade.addSeparator()
        trade.addAction(flat)
        trade.addAction(cancel)

        view = self.menuBar().addMenu("视图")
        venues = view.addMenu("交易所")
        self._venue_group = QActionGroup(self)
        self._venue_group.setExclusive(True)
        self._venue_actions = {}
        for key, spec in VENUES.items():
            action = QAction(spec["label"], self)
            action.setCheckable(True)
            action.triggered.connect(lambda _checked=False, value=key: self.session.set_venue(value))
            self._venue_group.addAction(action)
            venues.addAction(action)
            self._venue_actions[key] = action
        engines = view.addMenu("图表")
        web = QAction("TradingView", self)
        web.triggered.connect(lambda: self._engine("web"))
        qt = QAction("内置 K 线", self)
        qt.triggered.connect(lambda: self._engine("qt"))
        engines.addAction(web)
        engines.addAction(qt)
        self.pos_lines = QAction("持仓线", self)
        self.pos_lines.setCheckable(True)
        self.pos_lines.toggled.connect(self._toggle_pos_lines)
        view.addAction(self.pos_lines)
        panels = view.addMenu("面板")
        self._panel_actions = {}
        for panel_id, title in (("watch", "自选"), ("ticket", "委托"), ("account", "账户"), ("blotter", "成交与持仓"), ("context", "上下文")):
            action = QAction(title, self)
            action.setCheckable(True)
            action.setChecked(True)
            action.triggered.connect(lambda checked=False, pid=panel_id: self.docks.set_visible(pid, checked))
            panels.addAction(action)
            self._panel_actions[panel_id] = action
        self.flow_action = QAction("订单流", self)
        self.flow_action.setCheckable(True)
        self.flow_action.setChecked(True)
        self.flow_action.triggered.connect(self._toggle_flow)
        panels.addAction(self.flow_action)
        command = QAction("命令", self)
        command.setShortcut(QKeySequence("Ctrl+K"))
        command.triggered.connect(self._palette)
        view.addAction(command)

        strat = self.menuBar().addMenu("策略")
        edit = QAction("编辑策略", self)
        edit.triggered.connect(self._strategies)
        reload_action = QAction("重新加载", self)
        reload_action.triggered.connect(self.backtest.reload_strategies)
        strat.addAction(edit)
        strat.addAction(reload_action)

        help_menu = self.menuBar().addMenu("帮助")
        keys = QAction("快捷键", self)
        keys.triggered.connect(lambda: ShortcutDialog(self).exec())
        about = QAction("关于", self)
        about.triggered.connect(lambda: AboutDialog(self).exec())
        help_menu.addAction(keys)
        help_menu.addAction(about)

        for i in range(4):
            action = QAction(self)
            action.setShortcut(QKeySequence(f"Ctrl+{i + 1}"))
            action.triggered.connect(lambda _checked=False, index=i: self.blotter.setCurrentIndex(index))
            self.addAction(action)

    def _wire(self) -> None:
        s = self.session
        s.quotes.connect(self._on_quotes)
        s.ticker.connect(self._on_ticker)
        s.book.connect(self._on_book)
        s.tape.connect(self.tape.set_trades)
        self.chart.view_changed.connect(self._on_chart_view)
        s.candles_reset.connect(self._on_candles_reset)
        s.candle_tick.connect(self._on_candle_tick)
        s.account.connect(self._on_account)
        s.connection.connect(self._on_connection)
        s.log.connect(self.blotter.append_log)
        s.venue_changed.connect(lambda _venue: self._sync_checks())
        self.watch.selected.connect(self._select_symbol)
        self.book.price_picked.connect(self.ticket.fill_limit)
        self.backtest.trade_selected.connect(self._review_trade)
        self.watch.added.connect(self._add_symbol)
        self.chart.timeframe_changed.connect(self._timeframe)
        self.chart.hline_clicked.connect(self._hline)
        self.chart.drawings_changed.connect(self._save_drawings)
        self.ticket.submitted.connect(self._submit)
        self.ticket.leverage_changed.connect(self._leverage)
        self.account.flatten.connect(lambda: self._flatten(None))
        self.account.cancel_all.connect(self._cancel_all)
        self.blotter.cancel_order.connect(self._cancel)
        self.blotter.close_symbol.connect(self._flatten)
        self.chart.crosshair_moved.connect(self._on_crosshair)

    def _apply_config_view(self) -> None:
        cfg = self.session.cfg
        self.chart.set_symbol(self.session.symbol)
        self.chart.set_timeframe(self.session.timeframe)
        self.chart.set_engine(cfg.chart_engine)
        self.chart.ema_btn.setChecked(cfg.show_ema)
        self.chart.vwap_btn.setChecked(cfg.show_vwap)
        self.chart._toggle_ema()
        self.chart._toggle_vwap()
        self.chart.load_drawings(cfg.drawings.get(self.session.symbol, []))
        self.pos_lines.setChecked(cfg.show_position_lines)
        self.ticket.set_symbol(self.session.symbol)
        self.ticket.lev.setValue(cfg.leverage)
        if cfg.margin_mode == "isolated":
            self.ticket.iso.setChecked(True)
        else:
            self.ticket.cross.setChecked(True)
        self._sync_checks()

    def _restore(self) -> None:
        cfg = self.session.cfg
        if cfg.geometry:
            self.restoreGeometry(QByteArray.fromHex(cfg.geometry.encode("ascii")))
            return
        self.inner.resizeDocks([self.watch_dock], [230], Qt.Orientation.Horizontal)
        self.inner.resizeDocks([self.ticket_dock], [320], Qt.Orientation.Horizontal)
        self.inner.resizeDocks([self.blotter_dock], [250], Qt.Orientation.Vertical)
        self.inner.resizeDocks([self.ticket_dock, self.account_dock], [460, 200], Qt.Orientation.Vertical)

    def _sync_checks(self) -> None:
        mode = self._mode_actions.get(self.session.mode)
        if mode is not None:
            mode.setChecked(True)
        venue = self._venue_actions.get(self.session.cfg.venue)
        if venue is not None:
            venue.setChecked(True)
        self._chrome()

    def _install_shell(self) -> None:
        cfg = self.session.cfg
        self.workspace_book = WorkspaceBook(cfg.workspaces)
        self.links = LinkBus()
        for panel_id in ("chart", "watch", "context", "header"):
            self.links.bind(panel_id, cfg.link_group)
        self.header.symbol_chosen.connect(self._search_symbol)
        self.nav.workspace_changed.connect(lambda workspace_id: self._apply_workspace(workspace_id))
        self.nav.save_requested.connect(self._save_workspace)
        self.nav.rename_requested.connect(self._rename_workspace)
        self.nav.reset_requested.connect(self._reset_workspace)
        self._fill_workspace_picker()
        self.commands = CommandRegistry()
        for item in self.workspace_book.ordered():
            self.commands.add(f"workspace.{item.id}", f"工作区：{item.name}", lambda wid=item.id: self._apply_workspace(wid))
        for label, mode in (("演示", "demo"), ("模拟", "paper"), ("实盘", "live")):
            self.commands.add(f"mode.{mode}", f"切换到{label}", lambda value=mode: self._set_mode(value))
        for panel_id, title in self._panel_actions.items():
            self.commands.add(f"panel.{panel_id}", f"显示{title.text()}", lambda pid=panel_id: self._show_panel(pid))
        self.commands.add("focus.search", "搜索品种", self.header.search.setFocus)
        for symbol in cfg.watchlist:
            self.commands.add(f"symbol.{symbol}", f"品种：{display_symbol(symbol)}", lambda value=symbol: self._select_symbol(value))
        for tf in TIMEFRAMES:
            self.commands.add(f"tf.{tf}", f"周期：{tf}", lambda value=tf: self._timeframe(value))
        self.commands.add("trade.flat", "一键全平", lambda: self._flatten(None))
        self.commands.add("trade.cancel", "全部撤单", self._cancel_all)
        self.header.set_symbols([display_symbol(symbol) for symbol in cfg.watchlist])
        self._apply_workspace(cfg.workspace_id if cfg.workspace_id in self.workspace_book.items else "market", persist=False)
        self._sync_context()

    def _fill_workspace_picker(self) -> None:
        current = self.session.cfg.workspace_id
        if current not in self.workspace_book.items:
            current = "market"
        self.nav.set_items([(item.id, item.name) for item in self.workspace_book.ordered()], current)

    def _apply_workspace(self, workspace_id: str, persist: bool = True) -> None:
        previous = self.session.cfg.workspace_id
        if previous != workspace_id and previous in self.workspace_book.items:
            self._remember_workspace(previous)
        item = self.workspace_book.get(workspace_id)
        if item.state and self._state_has_chart(item.state):
            try:
                self.inner.restoreState(QByteArray.fromHex(item.state.encode("ascii")))
            except ValueError:
                self.docks.apply_visibility(item.panels)
        else:
            self.docks.apply_visibility(item.panels)
        self.chart.set_view(item.chart_view)
        self._show_flow_rail(bool(item.panels.get("flow")) and item.chart_view != "footprint")
        if item.id == "quant":
            self.bottom.setCurrentWidget(self.backtest)
        elif item.id == "orderflow":
            self.bottom.setCurrentWidget(self.flow_board)
        else:
            self.bottom.setCurrentWidget(self.blotter)
            if self._freeze_chart:
                self._freeze_chart = False
                self.session.publish()
        if item.id == "quant" and not item.state:
            self.inner.resizeDocks([self.blotter_dock], [440], Qt.Orientation.Vertical)
        self.session.cfg.workspace_id = item.id
        self._fill_workspace_picker()
        self._sync_panel_checks()
        self._sync_context()
        if persist:
            self.session.cfg.save()

    def _state_has_chart(self, state: str) -> bool:
        try:
            return b"chart" in bytes.fromhex(state)
        except ValueError:
            return False

    def _remember_workspace(self, workspace_id: str) -> None:
        panels = self.docks.visibility()
        panels["flow"] = self.orderflow.isVisible()
        state = bytes(self.inner.saveState().toHex()).decode("ascii")
        self.workspace_book.save_layout(workspace_id, panels, state, self.chart.view())
        self.session.cfg.workspaces = self.workspace_book.export()

    def _show_flow_rail(self, on: bool) -> None:
        dock = getattr(self, "orderflow_dock", None)
        if dock is not None:
            dock.setVisible(on)
        else:
            self.orderflow.setVisible(on)
        if hasattr(self, "flow_action"):
            blocked = self.flow_action.blockSignals(True)
            self.flow_action.setChecked(on)
            self.flow_action.blockSignals(blocked)

    def _toggle_flow(self, on: bool) -> None:
        if on and self.chart.view() == "footprint":
            self.chart.set_view("kline")
        self._show_flow_rail(on)
        item = self.workspace_book.get(self.session.cfg.workspace_id)
        item.panels["flow"] = on

    def _on_chart_view(self, mode: str) -> None:
        if mode == "footprint":
            self._show_flow_rail(False)
            return
        item = self.workspace_book.get(self.session.cfg.workspace_id)
        self._show_flow_rail(bool(item.panels.get("flow")))

    def _save_workspace(self) -> None:
        workspace_id = self.session.cfg.workspace_id
        self._remember_workspace(workspace_id)
        self.session.cfg.save()
        name = self.workspace_book.get(workspace_id).name
        self._flash(f"已保存「{name}」")

    def _rename_workspace(self) -> None:
        item = self.workspace_book.get(self.session.cfg.workspace_id)
        name, ok = QInputDialog.getText(self, "重命名工作区", "名称", text=item.name)
        if not ok:
            return
        self.workspace_book.rename(item.id, name)
        self.session.cfg.workspaces = self.workspace_book.export()
        self.session.cfg.save()
        self._fill_workspace_picker()

    def _reset_workspace(self) -> None:
        item = self.workspace_book.reset(self.session.cfg.workspace_id)
        if item is None:
            return
        self.session.cfg.workspaces = self.workspace_book.export()
        self._apply_workspace(item.id)
        self._flash(f"已恢复「{item.name}」预设")

    def _show_panel(self, panel_id: str) -> None:
        self.docks.set_visible(panel_id, True)
        action = self._panel_actions.get(panel_id)
        if action is not None:
            action.setChecked(True)

    def _sync_panel_checks(self) -> None:
        for panel_id, action in self._panel_actions.items():
            action.setChecked(self.docks.visible(panel_id))

    def _search_symbol(self, text: str) -> None:
        symbol = parse_symbol(text)
        if not symbol:
            self.header.set_error("无法识别这个合约")
            return
        self.header.set_error("")
        self.links.publish_symbol("header", symbol)
        self._select_symbol(symbol)
        self.header.search.clear()

    def _set_link_group(self, group: str) -> None:
        for panel_id in ("chart", "watch", "context", "header"):
            self.links.bind(panel_id, group)
        self.session.cfg.link_group = self.links.group_of("chart")
        self.session.cfg.save()
        self._sync_context()

    def _on_crosshair(self, time: int, price: float) -> None:
        self.links.publish_crosshair("chart", time, price)
        self._sync_context()

    def _sync_context(self) -> None:
        group = self.links.group_of("chart")
        cross = self.links.crosshair(group)
        lines = [
            display_symbol(self.session.symbol),
            self.session.timeframe,
        ]
        if cross is not None:
            lines.append(f"十字线 {cross.price:.1f}")
        self.context.setText("  ".join(lines))
        self.docks.set_status("context", self.session.timeframe)

    def _palette(self) -> None:
        CommandPalette(self.commands.all(), self).exec()

    def _chrome(self) -> None:
        self.ticket.set_desk_mode(self.session.mode)
        self._refresh_status()

    def _on_candles_reset(self, candles, overlays) -> None:
        if self._freeze_chart:
            return
        self.chart.set_candles(candles, overlays)

    def _on_candle_tick(self, candle, tail) -> None:
        if self._freeze_chart:
            return
        self.chart.update_candle(candle, tail)

    def _review_trade(self, ts_ms: int) -> None:
        candles = list(self.backtest._last_candles)
        if candles:
            self._freeze_chart = True
            self.chart.set_timeframe(self.backtest.tf.currentText())
            self.chart.set_candles(candles, {})
        self.chart.focus_time(ts_ms)

    def _tick_clock(self) -> None:
        self._refresh_status()

    def _refresh_status(self) -> None:
        quote = self.session.quotes_map.get(self.session.symbol)
        age = None
        if quote is not None and quote.ts:
            age = max(0, now_ms() - int(quote.ts))
        account = "账户 —"
        if self._snap is not None:
            account = f"权益 {self._snap.equity:,.2f} USDT"
        venue = VENUES.get(self.session.cfg.venue, {}).get("label", "—")
        source = "样本回放" if self.session.replaying else venue
        status = describe_status(
            connection=self._conn_text,
            source=source,
            mode=self.session.mode_label(),
            account=account,
            connected=self.session.connected,
            replaying=self.session.replaying,
            age_ms=age,
        )
        self.status_strip.apply(status)
        if self._status_note and now_ms() < self._status_until:
            self.status_strip.connection.setText(self._status_note)
        self.clock.setText(clock_text() + " HKT")

    def _flash(self, text: str) -> None:
        self._status_note = text
        self._status_until = now_ms() + 2000
        self._refresh_status()

    def _disarm(self) -> None:
        self.session.arm_live(False)
        self._chrome()

    def _refresh_flow(self) -> None:
        snap = self.session.flow_snapshot()
        self.chart.set_flow(snap)
        self.orderflow.set_snapshot(snap)
        self.profile.set_snapshot(snap)
        self.flow_board.set_snapshot(snap)

    def _on_connection(self, text: str) -> None:
        base = text.split(" · ")[0]
        extra = ""
        if self.session.mode == "live" and self.session.cfg.sandbox:
            extra = " · 行情为主网"
        self._conn_text = base + extra
        self._refresh_status()

    def _on_quotes(self, quotes: dict) -> None:
        self.watch.set_quotes(self.session.cfg.watchlist, quotes, self.session.symbol)
        self.header.set_symbols([display_symbol(symbol) for symbol in self.session.cfg.watchlist])

    def _on_ticker(self, ticker) -> None:
        self.ticker.set_ticker(self.session.symbol, ticker)
        self.book.set_book(self.session.order_book(), ticker.last if ticker else 0)
        self.ticket.set_market(ticker, self._snap, self.session.cfg.leverage, self.session.cfg.margin_mode)
        self._refresh_status()

    def _on_book(self, book) -> None:
        last = 0.0
        quote = self.session.quotes_map.get(self.session.symbol)
        if quote:
            last = quote.last
        self.book.set_book(book, last)

    def _on_account(self, snap) -> None:
        self._snap = snap
        self.blotter.set_account(snap)
        self.account.set_snapshot(snap)
        quote = self.session.quotes_map.get(self.session.symbol)
        self.ticket.set_market(quote, snap, self.session.cfg.leverage, self.session.cfg.margin_mode)
        self._price_lines()
        self._refresh_status()

    def _price_lines(self) -> None:
        lines = []
        if self._snap is not None and self.session.cfg.show_position_lines:
            for pos in self._snap.positions:
                if pos.symbol != self.session.symbol:
                    continue
                lines.append({"price": pos.entry, "color": "#D4A017", "title": "Entry"})
                if pos.liq:
                    lines.append({"price": pos.liq, "color": "#F0616D", "title": "Liq"})
        for price in self.session.lines.get(self.session.symbol, []):
            lines.append({"price": price, "color": "#8B939F", "title": "H"})
        self.chart.set_price_lines(lines)

    def _select_symbol(self, symbol: str) -> None:
        self.session.set_symbol(symbol)
        self.chart.set_symbol(symbol)
        self.chart.load_drawings(self.session.cfg.drawings.get(symbol, []))
        self.ticket.set_symbol(symbol)
        self.tape.set_trades([])
        self.book.set_book(None, 0)
        self._price_lines()
        self.links.publish_symbol("watch", symbol)
        self._sync_context()

    def _add_symbol(self, symbol: str) -> None:
        self.session.add_watch(symbol)
        self._select_symbol(symbol)

    def _timeframe(self, tf: str) -> None:
        self.chart.set_timeframe(tf)
        self.session.set_timeframe(tf)
        self.links.publish_timeframe("chart", tf)
        self._sync_context()

    def _save_drawings(self, rows: list) -> None:
        symbol = self.session.symbol
        if rows:
            self.session.cfg.drawings[symbol] = rows
        else:
            self.session.cfg.drawings.pop(symbol, None)
        self.session.cfg.save()

    def _hline(self, price: float) -> None:
        key = self.session.symbol
        if price < 0:
            self.session.lines[key] = []
        elif price > 0:
            self.session.lines.setdefault(key, []).append(float(price))
        self._price_lines()

    def _submit(self, req: OrderRequest) -> None:
        if req.qty <= 0:
            self.ticket.set_error("数量要大于 0")
            return
        if self.session.mode == "live":
            if not self.session.live_armed():
                self.ticket.set_error("实盘还不能发单。交易菜单里输入 ARM 之后才会发单。")
                return
            side = "买入" if req.side == "buy" else "卖出"
            text = f"{side} {req.type} {display_symbol(req.symbol)}  数量 {req.qty:g}\n这笔委托会发到交易所。"
            if not confirm(self, "确认实盘委托", text):
                return
        order = self.session.place(req)
        if order.status == "rejected":
            self.ticket.set_error(order.reason or "委托被拒绝")
            return
        side = "买入" if order.side == "buy" else "卖出"
        name = display_symbol(order.symbol)
        page = blotter_index(order.status)
        if order.status == "filled":
            price = f" @ {order.avg_price:,.2f}" if order.avg_price else ""
            self.ticket.set_notice(f"已成交 {side} {order.filled_qty:g} {name}{price}")
        elif order.status == "untriggered":
            self.ticket.set_notice(f"条件单已提交 {side} {order.qty:g} {name}")
        else:
            self.ticket.set_notice(f"已挂单 {side} {order.qty:g} {name}")
        self.blotter.show_index(page)
        self.bottom.setCurrentWidget(self.blotter)

    def _leverage(self, leverage: float) -> None:
        self.session.cfg.leverage = leverage
        if isinstance(self.session.broker, PaperBroker):
            try:
                self.session.broker.set_leverage(self.session.symbol, leverage)
            except ValueError as exc:
                self.ticket.set_error(str(exc))

    def _cancel(self, order_id: str, symbol: str) -> None:
        if order_id == "*":
            self._cancel_all()
            return
        self.session.cancel(order_id, symbol)

    def _cancel_all(self) -> None:
        if self.session.mode == "live" and not confirm(self, "全部撤单", "将向交易所撤销当前合约的挂单。"):
            return
        self.session.cancel_all()

    def _flatten(self, symbol: str | None) -> None:
        if self.session.mode == "live":
            text = "将向交易所发送撤单和市价只减仓。"
        else:
            text = "将撤销委托，并用市价只减仓平掉持仓。只在本地成交。"
        if symbol:
            text = display_symbol(symbol) + "\n" + text
        if not confirm(self, "确认平仓", text):
            return
        self.session.flatten(symbol)

    def _set_mode(self, mode: str) -> None:
        if mode == self.session.mode:
            self._sync_checks()
            return
        if mode == "live" and not confirm(self, "切换实盘", "实盘默认不能发单。允许之后才会发单。公共行情仍是主网。"):
            self._sync_checks()
            return
        self.session.set_mode(mode)
        self._sync_checks()

    def _arm(self) -> None:
        if self.session.mode != "live":
            if not confirm(self, "切换实盘", "发单前要先进入实盘。公共行情仍是主网，允许之后委托才会发送。"):
                return
            self.session.set_mode("live")
        dialog = ArmDialog(self)
        if dialog.exec():
            self.session.arm_live(True)
        self._sync_checks()

    def _engine(self, engine: str) -> None:
        self.chart.set_engine(engine)
        self.session.cfg.chart_engine = self.chart.engine()

    def _toggle_pos_lines(self, on: bool) -> None:
        self.session.cfg.show_position_lines = on
        self._price_lines()

    def _settings(self) -> None:
        old_mode = self.session.mode
        old_venue = self.session.cfg.venue
        old_sandbox = self.session.cfg.sandbox
        dialog = SettingsDialog(self.session.cfg, self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        cfg = self.session.cfg
        venue_changed = cfg.venue != old_venue
        sandbox_changed = cfg.sandbox != old_sandbox
        keys_changed = bool(dialog.key.text().strip() and dialog.secret.text().strip())
        want = cfg.mode
        if want == "live" and old_mode != "live":
            if not confirm(self, "切换实盘", "实盘默认不能发单。允许之后才会发单。公共行情仍是主网。"):
                cfg.mode = old_mode
                cfg.save()
                self._sync_checks()
                return
            self.session.set_mode("live")
        elif want != old_mode:
            self.session.set_mode(want)
        if venue_changed:
            self.session.set_venue(cfg.venue)
        if old_mode == "live" and want == "live" and (venue_changed or sandbox_changed or keys_changed):
            self.session.reconnect_live()
            self.session.log.emit("info", "实盘通道已按新设置重连")
        if dialog.arm:
            self.session.arm_live(True)
        self.session.apply_runtime()
        self.ticket.lev.setValue(self.session.cfg.leverage)
        self._sync_checks()
        self.session.log.emit("info", "设置已保存。演示资金在重置演示账户后生效。")

    def _reset_demo(self) -> None:
        if self.session.mode != "demo":
            self.session.log.emit("warning", "只有演示账户可以重置。模拟账户保存在本机。")
            return
        if confirm(self, "重置演示账户", "清空演示持仓、委托和盈亏，资金回到设置里的演示资金。"):
            self.session.reset_demo()

    def _strategies(self) -> None:
        dialog = StrategyEditor(self)
        dialog.exec()
        self.backtest.reload_strategies()

    def _capture(self) -> None:
        out = Path("/opt/cursor/artifacts")
        out.mkdir(parents=True, exist_ok=True)
        if self.session.mode != "live":
            quote = self.session.quotes_map.get(self.session.symbol)
            qty = 0.01
            if quote and quote.last and quote.last < 100:
                qty = 1
            self.session.place(
                OrderRequest(
                    symbol=self.session.symbol,
                    side="buy",
                    type="market",
                    qty=qty,
                    leverage=self.session.cfg.leverage,
                    margin_mode="cross",
                )
            )
        QApplication.processEvents()
        self.blotter.setCurrentIndex(0)
        QApplication.processEvents()
        self._save_shot(out / "desk-demo.png")
        self.ticket.grab().save(str(out / "order-ticket.png"))
        self.resize(1480, 980)
        self._apply_workspace("quant", persist=False)
        self.inner.resizeDocks([self.blotter_dock], [460], Qt.Orientation.Vertical)
        self.backtest.split.setSizes([520, 760])
        self.backtest.source.setCurrentText("内置样本")
        self.backtest.symbol.setCurrentText("BTCUSDT")
        self.backtest.tf.setCurrentText("1h")
        try:
            self.backtest.run_blocking()
        except Exception as exc:
            self.backtest.note.setText(str(exc))
        QApplication.processEvents()
        self.repaint()
        self._save_shot(out / "backtest-tear.png")
        if os.environ.get("GALAXY_CQT_SHOT_QUIT"):
            self.close()

    def _save_shot(self, path: Path) -> None:
        QApplication.processEvents()
        if self.chart.engine() == "web" and self.chart.web is not None:
            if not _image_busy(self.chart.web.grab().toImage()):
                self.chart.set_engine("qt")
                QApplication.processEvents()
        pix = self.grab()
        if self.chart.engine() == "web" and self.chart.web is not None:
            web = self.chart.web.grab()
            if not web.isNull() and _image_busy(web.toImage()):
                origin = self.chart.web.mapTo(self, self.chart.web.rect().topLeft())
                painter = QPainter(pix)
                painter.drawPixmap(origin, web)
                painter.end()
        pix.save(str(path))

    def closeEvent(self, event) -> None:
        self._flow_timer.stop()
        self.flow_board.stop()
        job = self.backtest.running_job()
        if job is not None and job.isRunning():
            job.wait(8000)
        cfg = self.session.cfg
        self._remember_workspace(cfg.workspace_id)
        cfg.geometry = bytes(self.saveGeometry().toHex()).decode("ascii")
        cfg.window_state = ""
        cfg.chart_engine = self.chart.engine()
        cfg.show_ema = self.chart.ema_btn.isChecked()
        cfg.show_vwap = self.chart.vwap_btn.isChecked()
        cfg.symbol = self.session.symbol
        cfg.timeframe = self.session.timeframe
        self.session.shutdown()
        event.accept()


def _image_busy(image) -> bool:
    if image.isNull() or image.width() < 20 or image.height() < 20:
        return False
    colors = set()
    for x in range(8, image.width() - 8, 14):
        for y in range(8, image.height() - 8, 14):
            color = image.pixelColor(x, y)
            colors.add((color.red() // 20, color.green() // 20, color.blue() // 20))
            if len(colors) > 5:
                return True
    return False
