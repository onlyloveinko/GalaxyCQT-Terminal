"""GalaxyCQT Terminal 主窗口。面板可停靠，状态栏标明连接、交易所、香港时间和模式。"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QPainter
from PySide6.QtWidgets import QApplication, QDockWidget, QLabel, QMainWindow, QSplitter, QVBoxLayout, QWidget

from galaxy_cqt.core.models import OrderRequest
from galaxy_cqt.exchanges.paper import PaperBroker
from galaxy_cqt.exchanges.symbols import VENUES, display_symbol
from galaxy_cqt.ui.backtest_panel import BacktestPanel
from galaxy_cqt.ui.blotter import Blotter
from galaxy_cqt.ui.chart import ChartPanel
from galaxy_cqt.ui.dialogs import AboutDialog, ArmDialog, SettingsDialog, ShortcutDialog, StrategyEditor, confirm
from galaxy_cqt.ui.flow import FlowBoard, ProfileStrip
from galaxy_cqt.ui.formatters import clock_text
from galaxy_cqt.ui.panels import AccountPanel, BookLadder, OrderTicket, TickerBar, TradesTape, Watchlist
from galaxy_cqt.ui.session import Session
from galaxy_cqt.ui.theme import mono


class MainWindow(QMainWindow):
    def __init__(self, session: Session):
        super().__init__()
        self.session = session
        self._snap = None
        self._conn_text = "连接中"
        self.setWindowTitle("GalaxyCQT Terminal")
        self.resize(1440, 900)
        self._build_chrome()
        self._build_docks()
        self._build_menu()
        self._wire()
        self._apply_config_view()
        self._restore()
        self.session.publish()
        self.session.start()
        self._chrome()
        if os.environ.get("GALAXY_CQT_SHOT"):
            QTimer.singleShot(10000, self._capture)

    def _build_chrome(self) -> None:
        self.ticker = TickerBar()
        self.ticker.setStyleSheet("background:#111418; border-bottom:1px solid #2A2F38;")
        self.chart = ChartPanel()
        self.book = BookLadder()
        self.tape = TradesTape()
        self.watch = Watchlist()
        self.ticket = OrderTicket()
        self.account = AccountPanel()
        self.blotter = Blotter()
        self.backtest = BacktestPanel(self.session)
        self.flow_board = FlowBoard()
        self.profile = ProfileStrip()
        self.blotter.set_backtest(self.backtest)
        self.blotter.set_flow(self.flow_board)
        center = QSplitter(Qt.Orientation.Horizontal)
        book_tape = QSplitter(Qt.Orientation.Vertical)
        book_tape.addWidget(self.book)
        book_tape.addWidget(self.tape)
        book_tape.setSizes([340, 180])
        center.addWidget(self.chart)
        center.addWidget(self.profile)
        center.addWidget(book_tape)
        center.setSizes([820, 160, 280])
        self.inner = QMainWindow()
        self.inner.setWindowFlags(Qt.WindowType.Widget)
        self.inner.setDockNestingEnabled(True)
        self.inner.setCentralWidget(center)
        shell = QWidget()
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.ticker)
        layout.addWidget(self.inner, 1)
        self.setCentralWidget(shell)
        self.conn = QLabel("连接中")
        self.venue_label = QLabel("")
        self.mode_label = QLabel("演示")
        self.clock = QLabel("")
        for label in (self.conn, self.venue_label, self.mode_label, self.clock):
            label.setFont(mono(12))
        bar = self.statusBar()
        bar.addWidget(self.conn)
        bar.addWidget(self.venue_label)
        bar.addWidget(self.mode_label)
        bar.addPermanentWidget(self.clock)
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._tick_clock)
        self._clock_timer.start()
        self._tick_clock()
        self._flow_timer = QTimer(self)
        self._flow_timer.setInterval(400)
        self._flow_timer.timeout.connect(self._refresh_flow)
        self._flow_timer.start()

    def _dock(self, title: str, widget: QWidget, area, name: str) -> QDockWidget:
        dock = QDockWidget(title, self.inner)
        dock.setObjectName(name)
        dock.setWidget(widget)
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable | QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        self.inner.addDockWidget(area, dock)
        return dock

    def _build_docks(self) -> None:
        self.watch_dock = self._dock("自选", self.watch, Qt.DockWidgetArea.LeftDockWidgetArea, "watch")
        self.ticket_dock = self._dock("委托", self.ticket, Qt.DockWidgetArea.RightDockWidgetArea, "ticket")
        self.account_dock = self._dock("账户", self.account, Qt.DockWidgetArea.RightDockWidgetArea, "account")
        self.blotter_dock = self._dock("成交与持仓", self.blotter, Qt.DockWidgetArea.BottomDockWidgetArea, "blotter")
        self.inner.splitDockWidget(self.ticket_dock, self.account_dock, Qt.Orientation.Vertical)
        self.watch.setMinimumWidth(220)
        self.ticket.setMinimumWidth(300)
        self.blotter.setMinimumHeight(160)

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
        arm = QAction("武装实盘", self)
        arm.triggered.connect(self._arm)
        disarm = QAction("解除武装", self)
        disarm.triggered.connect(lambda: self.session.arm_live(False) or self._chrome())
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

        for i in range(8):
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
        s.candles_reset.connect(self.chart.set_candles)
        s.candle_tick.connect(self.chart.update_candle)
        s.account.connect(self._on_account)
        s.connection.connect(self._on_connection)
        s.log.connect(self.blotter.append_log)
        s.venue_changed.connect(lambda _venue: self._sync_checks())
        self.watch.selected.connect(self._select_symbol)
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
        if not cfg.geometry and not cfg.window_state:
            self.inner.resizeDocks([self.watch_dock], [230], Qt.Orientation.Horizontal)
            self.inner.resizeDocks([self.ticket_dock], [320], Qt.Orientation.Horizontal)
            self.inner.resizeDocks([self.blotter_dock], [250], Qt.Orientation.Vertical)
            self.inner.resizeDocks([self.ticket_dock, self.account_dock], [460, 200], Qt.Orientation.Vertical)
            return
        if cfg.geometry:
            self.restoreGeometry(QByteArray.fromHex(cfg.geometry.encode("ascii")))
        if cfg.window_state:
            self.inner.restoreState(QByteArray.fromHex(cfg.window_state.encode("ascii")))

    def _sync_checks(self) -> None:
        mode = self._mode_actions.get(self.session.mode)
        if mode is not None:
            mode.setChecked(True)
        venue = self._venue_actions.get(self.session.cfg.venue)
        if venue is not None:
            venue.setChecked(True)
        self._chrome()

    def _chrome(self) -> None:
        self.venue_label.setText(VENUES.get(self.session.cfg.venue, {}).get("label", ""))
        label = self.session._mode_label()
        self.mode_label.setText(label)
        if self.session.mode == "live":
            self.mode_label.setStyleSheet("color:#F0616D;")
        elif self.session.mode == "paper":
            self.mode_label.setStyleSheet("color:#C5CAD3;")
        else:
            self.mode_label.setStyleSheet("color:#D4A017;")
        self._on_connection(self._conn_text.split(" · ")[0])

    def _tick_clock(self) -> None:
        self.clock.setText(clock_text() + " HKT")

    def _refresh_flow(self) -> None:
        snap = self.session.flow_snapshot()
        self.chart.set_flow(snap)
        self.profile.set_snapshot(snap)
        self.flow_board.set_snapshot(snap)

    def _on_connection(self, text: str) -> None:
        base = text.split(" · ")[0]
        extra = ""
        if self.session.mode == "live" and self.session.cfg.sandbox:
            extra = " · 行情为主网"
        self._conn_text = base + extra
        self.conn.setText(self._conn_text)
        if base == "已连接":
            color = "#3DDC97"
        elif "回放" in base:
            color = "#D4A017"
        else:
            color = "#8B939F"
        self.conn.setStyleSheet(f"color:{color};")

    def _on_quotes(self, quotes: dict) -> None:
        self.watch.set_quotes(self.session.cfg.watchlist, quotes, self.session.symbol)

    def _on_ticker(self, ticker) -> None:
        self.ticker.set_ticker(self.session.symbol, ticker)
        self.book.set_book(self.session._book, ticker.last if ticker else 0)
        self.ticket.set_market(ticker, self._snap, self.session.cfg.leverage, self.session.cfg.margin_mode)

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

    def _add_symbol(self, symbol: str) -> None:
        self.session.add_watch(symbol)
        self._select_symbol(symbol)

    def _timeframe(self, tf: str) -> None:
        self.chart.set_timeframe(tf)
        self.session.set_timeframe(tf)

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
                self.ticket.set_error("实盘未武装。交易菜单里输入 ARM 之后才会发单。")
                return
            side = "买入" if req.side == "buy" else "卖出"
            text = f"{side} {req.type} {display_symbol(req.symbol)}  数量 {req.qty:g}\n这笔委托会发到交易所。"
            if not confirm(self, "确认实盘委托", text):
                return
        order = self.session.place(req)
        if order.status == "rejected":
            self.ticket.set_error(order.reason or "委托被拒绝")
            return
        self.ticket.set_error("")
        self.blotter.setCurrentIndex(2 if req.type in ("stop", "stop_limit") else 1)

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
        if mode == "live" and not confirm(self, "切换实盘", "实盘默认未武装。武装前不会发单。公共行情仍是主网。"):
            self._sync_checks()
            return
        self.session.set_mode(mode)
        self._sync_checks()

    def _arm(self) -> None:
        if self.session.mode != "live":
            if not confirm(self, "切换实盘", "武装前要先进入实盘。公共行情仍是主网，委托在武装后才发送。"):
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
        dialog = SettingsDialog(self.session.cfg, self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        if self.session.cfg.venue != old_venue:
            self.session.set_venue(self.session.cfg.venue)
        want = self.session.cfg.mode
        if want == "live" and old_mode == "live":
            self.session.mode = "demo"
        if want != old_mode or (want == "live" and old_mode == "live"):
            self.session.set_mode(want)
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
        self.blotter.setCurrentIndex(5)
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
        job = self.backtest._job
        if job is not None and job.isRunning():
            job.wait(8000)
        cfg = self.session.cfg
        cfg.geometry = bytes(self.saveGeometry().toHex()).decode("ascii")
        cfg.window_state = bytes(self.inner.saveState().toHex()).decode("ascii")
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
