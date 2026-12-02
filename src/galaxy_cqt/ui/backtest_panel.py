"""回测页：参数、权益曲线、指标和成交，都在交易台里看。"""

from __future__ import annotations

import json
import math

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from galaxy_cqt.shell.tokens import TOKENS
from galaxy_cqt.backtest.data import bundled_sample
from galaxy_cqt.backtest.engine import BacktestConfig, run_backtest
from galaxy_cqt.exchanges.ccxt_rest import CcxtRest
from galaxy_cqt.exchanges.symbols import TIMEFRAMES, display_symbol, parse_user_symbol
from galaxy_cqt.paths import app_data_dir
from galaxy_cqt.strategies.loader import discover, instantiate
from galaxy_cqt.ui.formatters import date_text, pct, pnl_color, px, qty, usd
from galaxy_cqt.ui.panels import _cell
from galaxy_cqt.ui.theme import mono


class _Run(QThread):
    ok = Signal(object)
    failed = Signal(str)

    def __init__(self, cls, candles, funding, cfg):
        super().__init__()
        self.cls = cls
        self.candles = candles
        self.funding = funding
        self.cfg = cfg

    def run(self) -> None:
        try:
            self.ok.emit(run_backtest(self.candles, self.funding, instantiate(self.cls), self.cfg))
        except Exception as exc:
            self.failed.emit(str(exc))


class EquityChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.curve: list[tuple[int, float]] = []
        self.dd: list[tuple[int, float]] = []
        self.setMinimumHeight(120)
        self.setMinimumWidth(280)

    def set_result(self, curve, dd) -> None:
        self.curve = list(curve or [])
        self.dd = list(dd or [])
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(TOKENS.canvas))
        if len(self.curve) < 2:
            painter.setPen(QColor(TOKENS.muted))
            painter.setFont(mono(12))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "运行后显示权益与回撤")
            return
        top_h = int(self.height() * 0.68)
        self._line(painter, self.curve, 4, top_h - 8, TOKENS.accent, fill=False)
        self._line(painter, [(ts, value) for ts, value in self.dd], top_h, self.height() - 4, TOKENS.negative, fill=True)
        painter.setPen(QColor(TOKENS.muted))
        painter.setFont(mono(11))
        painter.drawText(6, 14, f"权益 {usd(self.curve[-1][1])}")
        if self.dd:
            painter.drawText(6, top_h + 14, f"回撤 {self.dd[-1][1] * 100:.2f}%")

    def _line(self, painter, series, top, bottom, color, fill: bool) -> None:
        values = [v for _, v in series]
        lo, hi = min(values), max(values)
        if hi <= lo:
            hi = lo + 1
        width = max(self.width() - 8, 1)
        height = max(bottom - top, 1)
        points = []
        step = max(1, len(series) // 800)
        for i in range(0, len(series), step):
            x = 4 + (i / (len(series) - 1)) * width
            y = top + (hi - series[i][1]) / (hi - lo) * height
            points.append((x, y))
        pen = QPen(QColor(color))
        pen.setWidth(1)
        painter.setPen(pen)
        for a, b in zip(points, points[1:]):
            painter.drawLine(int(a[0]), int(a[1]), int(b[0]), int(b[1]))
        if fill and points:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(240, 91, 100, 48))
            from PySide6.QtGui import QPolygon
            from PySide6.QtCore import QPoint

            poly = QPolygon([QPoint(int(x), int(y)) for x, y in points])
            poly.append(QPoint(int(points[-1][0]), bottom))
            poly.append(QPoint(int(points[0][0]), bottom))
            painter.drawPolygon(poly)
            painter.setBrush(Qt.BrushStyle.NoBrush)


class BacktestPanel(QWidget):
    trade_selected = Signal(int)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self._job: _Run | None = None
        self._classes = []
        self._last_candles = []
        self._entry_ts: list[int] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)
        body = QSplitter(Qt.Orientation.Vertical)
        top = QSplitter(Qt.Orientation.Horizontal)
        self.chart = EquityChart()
        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(4)
        controls = QGridLayout()
        controls.setHorizontalSpacing(6)
        controls.setVerticalSpacing(3)
        self.strategy = QComboBox()
        self.source = QComboBox()
        self.source.addItems(["内置样本", "当前图表", "在线下载"])
        self.symbol = QComboBox()
        self.symbol.setEditable(True)
        self.tf = QComboBox()
        self.tf.addItems(TIMEFRAMES)
        self.tf.setCurrentText("1h")
        self.equity = QDoubleSpinBox()
        self.equity.setRange(100, 1e9)
        self.equity.setDecimals(0)
        self.equity.setValue(10_000)
        self.leverage = QDoubleSpinBox()
        self.leverage.setRange(1, 50)
        self.leverage.setDecimals(0)
        self.leverage.setValue(3)
        self.margin_pct = QDoubleSpinBox()
        self.margin_pct.setRange(0.05, 1)
        self.margin_pct.setSingleStep(0.05)
        self.margin_pct.setValue(0.2)
        self.mode = QComboBox()
        self.mode.addItems(["逐仓", "全仓"])
        self.fee = QDoubleSpinBox()
        self.fee.setRange(0, 50)
        self.fee.setDecimals(2)
        self.fee.setValue(5)
        self.slip = QDoubleSpinBox()
        self.slip.setRange(0, 50)
        self.slip.setDecimals(1)
        self.slip.setValue(1)
        self.funding = QCheckBox("计入资金费")
        self.funding.setChecked(True)
        self.run_btn = QPushButton("运行回测")
        self.run_btn.setObjectName("amber")
        self.run_btn.clicked.connect(self.run)
        fields = [
            ("策略", self.strategy),
            ("数据", self.source),
            ("合约", self.symbol),
            ("周期", self.tf),
            ("初始权益", self.equity),
            ("杠杆", self.leverage),
            ("保证金比例", self.margin_pct),
            ("模式", self.mode),
            ("Taker bps", self.fee),
            ("滑点 bps", self.slip),
        ]
        for index, (text, widget) in enumerate(fields):
            controls.addWidget(QLabel(text), index, 0)
            controls.addWidget(widget, index, 1)
        controls.addWidget(self.funding, len(fields), 0, 1, 2)
        controls.addWidget(self.run_btn, len(fields) + 1, 0, 1, 2)
        self.note = QLabel("样本策略只说明接口，不构成收益承诺。信号在收盘产生，下一根开盘成交。")
        self.note.setWordWrap(True)
        self.note.setStyleSheet(f"color:{TOKENS.muted};")
        side_layout.addLayout(controls)
        side_layout.addWidget(self.note)
        self.metrics = QGridLayout()
        self.metric_labels: dict[str, QLabel] = {}
        names = [
            ("总收益", "total_return"),
            ("期末权益", "end_equity"),
            ("年化", "cagr"),
            ("最大回撤", "max_drawdown"),
            ("夏普", "sharpe"),
            ("胜率", "win_rate"),
            ("盈亏比", "profit_factor"),
            ("交易数", "trades"),
            ("手续费", "fees"),
            ("资金费", "funding"),
            ("滑点成本", "slippage"),
            ("强平", "liquidations"),
        ]
        for i, (title, key) in enumerate(names):
            lab = QLabel(title)
            lab.setStyleSheet(f"color:{TOKENS.muted};")
            val = QLabel("—")
            val.setFont(mono(12))
            self.metrics.addWidget(lab, i // 2, (i % 2) * 2)
            self.metrics.addWidget(val, i // 2, (i % 2) * 2 + 1)
            self.metric_labels[key] = val
        side_layout.addLayout(self.metrics)
        side_layout.addStretch(1)
        top.addWidget(self.chart)
        top.addWidget(side)
        top.setSizes([760, 360])
        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(["方向", "开仓", "平仓", "开仓价", "平仓价", "数量", "净盈亏", "手续费", "资金费", "原因"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.setFont(mono(12))
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.cellClicked.connect(self._focus_trade)
        body.addWidget(top)
        body.addWidget(self.table)
        body.setSizes([280, 180])
        root.addWidget(body, 1)
        self.split = body
        self.reload_strategies()
        self.strategy.currentIndexChanged.connect(self._on_strategy)
        self._fill_symbols()

    def running_job(self) -> _Run | None:
        return self._job

    def reload_strategies(self) -> None:
        current = self.strategy.currentText()
        self.strategy.blockSignals(True)
        self.strategy.clear()
        self._classes = discover()
        for cls in self._classes:
            self.strategy.addItem(getattr(cls, "name", cls.__name__), cls.__name__)
        idx = self.strategy.findText(current)
        if idx >= 0:
            self.strategy.setCurrentIndex(idx)
        self.strategy.blockSignals(False)
        self._on_strategy()

    def _fill_symbols(self) -> None:
        self.symbol.clear()
        for item in self.session.cfg.watchlist:
            self.symbol.addItem(display_symbol(item), item)
        self.symbol.setCurrentText("BTCUSDT")

    def _on_strategy(self) -> None:
        cls = self._selected()
        if cls is None:
            return
        self.note.setText(getattr(cls, "description", "") or "样本策略，不构成收益承诺。")
        tf = getattr(cls, "timeframe", "1h")
        if tf in TIMEFRAMES:
            self.tf.setCurrentText(tf)

    def _selected(self):
        row = self.strategy.currentIndex()
        if 0 <= row < len(self._classes):
            return self._classes[row]
        return None

    def _symbol(self) -> str:
        data = self.symbol.currentData()
        if isinstance(data, str) and "/" in data:
            return data
        return parse_user_symbol(self.symbol.currentText())

    def run(self) -> None:
        cls = self._selected()
        if cls is None:
            self.note.setText("没有策略")
            return
        try:
            symbol = self._symbol()
        except ValueError as exc:
            self.note.setText(str(exc))
            return
        tf = self.tf.currentText()
        source = self.source.currentText()
        try:
            candles, funding = self._load(source, symbol, tf)
        except Exception as exc:
            self.note.setText(str(exc))
            return
        cfg = BacktestConfig(
            symbol=symbol,
            timeframe=tf,
            initial_equity=float(self.equity.value()),
            leverage=float(self.leverage.value()),
            margin_mode="isolated" if self.mode.currentText() == "逐仓" else "cross",
            taker_fee=float(self.fee.value()) / 10_000,
            maker_fee=float(self.fee.value()) / 20_000,
            slippage_bps=float(self.slip.value()),
            mmr=self.session.cfg.mmr,
            margin_pct=float(self.margin_pct.value()),
            funding=self.funding.isChecked(),
        )
        self._last_candles = list(candles)
        self.run_btn.setEnabled(False)
        self.note.setText("回测运行中")
        self._job = _Run(cls, candles, funding, cfg)
        self._job.ok.connect(self._show)
        self._job.failed.connect(self._fail)
        self._job.start()

    def run_blocking(self) -> None:
        """截图和测试用：在当前线程跑完并直接画结果。"""
        cls = self._selected()
        if cls is None:
            self.note.setText("没有策略")
            return
        symbol = self._symbol()
        candles, funding = self._load(self.source.currentText(), symbol, self.tf.currentText())
        cfg = BacktestConfig(
            symbol=symbol,
            timeframe=self.tf.currentText(),
            initial_equity=float(self.equity.value()),
            leverage=float(self.leverage.value()),
            margin_mode="isolated" if self.mode.currentText() == "逐仓" else "cross",
            taker_fee=float(self.fee.value()) / 10_000,
            maker_fee=float(self.fee.value()) / 20_000,
            slippage_bps=float(self.slip.value()),
            mmr=self.session.cfg.mmr,
            margin_pct=float(self.margin_pct.value()),
            funding=self.funding.isChecked(),
        )
        self._last_candles = list(candles)
        self._show(run_backtest(candles, funding, instantiate(cls), cfg))

    def _load(self, source: str, symbol: str, tf: str):
        if source == "内置样本":
            sample = bundled_sample(symbol, tf)
            if not sample:
                raise RuntimeError("内置样本只有 BTCUSDT / ETHUSDT 的 15m 和 1h")
            return sample
        if source == "当前图表":
            if symbol != self.session.symbol or tf != self.session.timeframe:
                raise RuntimeError("当前图表数据与所选合约或周期不一致")
            candles = self.session.chart_candles()
            if len(candles) < 30:
                raise RuntimeError("图表上的 K 线不够")
            return candles, []
        rest = CcxtRest(self.session.cfg.venue, sandbox=self.session.cfg.sandbox)
        candles = rest.fetch_ohlcv_history(symbol, tf, bars=1500)
        funding = rest.fetch_funding_history(symbol, limit=500) if self.funding.isChecked() else []
        if len(candles) < 30:
            raise RuntimeError("交易所没有返回足够的 K 线")
        return candles, funding

    def _fail(self, message: str) -> None:
        self.run_btn.setEnabled(True)
        self.note.setText(message)

    def _show(self, result) -> None:
        self.run_btn.setEnabled(True)
        metrics = result.metrics
        self.metric_labels["total_return"].setText(pct(metrics["total_return"]))
        self.metric_labels["end_equity"].setText(usd(metrics["end_equity"]))
        self.metric_labels["cagr"].setText(pct(metrics["cagr"]))
        self.metric_labels["max_drawdown"].setText(pct(-metrics["max_drawdown"]))
        self.metric_labels["sharpe"].setText(f"{metrics['sharpe']:.2f}")
        self.metric_labels["win_rate"].setText(pct(metrics["win_rate"], signed=False))
        factor = metrics["profit_factor"]
        self.metric_labels["profit_factor"].setText("∞" if math.isinf(factor) else f"{factor:.2f}")
        self.metric_labels["trades"].setText(str(metrics["trades"]))
        self.metric_labels["fees"].setText(usd(metrics["fees"]))
        self.metric_labels["funding"].setText(usd(metrics["funding"], signed=True))
        self.metric_labels["slippage"].setText(usd(metrics["slippage"]))
        self.metric_labels["liquidations"].setText(str(metrics["liquidations"]))
        for key in ("total_return", "cagr"):
            self.metric_labels[key].setStyleSheet(f"color:{pnl_color(metrics[key])};")
        self.metric_labels["max_drawdown"].setStyleSheet(f"color:{TOKENS.negative};")
        self.chart.set_result(result.equity_curve, metrics.get("drawdown_series") or [])
        trades = result.trades
        self._entry_ts = [int(trade.entry_ts) for trade in trades]
        self.table.setRowCount(len(trades))
        reason = {"signal": "信号", "stop": "止损", "take_profit": "止盈", "liquidation": "强平", "eod": "样本结束"}
        for i, trade in enumerate(trades):
            color = TOKENS.positive if trade.side == "long" else TOKENS.negative
            _cell(self.table, i, 0, "多" if trade.side == "long" else "空", color)
            _cell(self.table, i, 1, date_text(trade.entry_ts), TOKENS.muted)
            _cell(self.table, i, 2, date_text(trade.exit_ts), TOKENS.muted)
            _cell(self.table, i, 3, px(trade.entry), right=True)
            _cell(self.table, i, 4, px(trade.exit), right=True)
            _cell(self.table, i, 5, qty(trade.qty), right=True)
            _cell(self.table, i, 6, usd(trade.net_pnl, signed=True), pnl_color(trade.net_pnl), True)
            _cell(self.table, i, 7, usd(trade.fee), right=True)
            _cell(self.table, i, 8, usd(trade.funding, signed=True), right=True)
            _cell(self.table, i, 9, reason.get(trade.reason, trade.reason))
        warn = "；".join(result.warnings)
        self.note.setText(f"{result.strategy_name} · {display_symbol(result.config['symbol'])} {result.config['timeframe']} · 样本回测，不构成收益承诺。{warn}")
        path = app_data_dir() / "backtests" / "last.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = result.to_dict()
        payload["equity_curve"] = [[ts, value] for ts, value in result.equity_curve]
        payload["drawdown"] = [[ts, value] for ts, value in (metrics.get("drawdown_series") or [])]
        clean = {}
        for key, value in metrics.items():
            if key == "drawdown_series":
                continue
            if isinstance(value, float) and not math.isfinite(value):
                clean[key] = None
            else:
                clean[key] = value
        payload["metrics"] = clean
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def _focus_trade(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._entry_ts):
            self.trade_selected.emit(self._entry_ts[row])
