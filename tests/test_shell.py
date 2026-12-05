import os

import pytest

from galaxy_cqt.core.config import AppConfig
from galaxy_cqt.shell.commands import Command, CommandRegistry, filter_commands
from galaxy_cqt.shell.links import LinkBus
from galaxy_cqt.shell.orders import blotter_index
from galaxy_cqt.shell.search import parse_symbol, search_symbols, symbol_error
from galaxy_cqt.shell.status import connection_line, describe_status, latency_label, quality_label
from galaxy_cqt.shell.tokens import TOKENS
from galaxy_cqt.shell.workspace import WorkspaceBook, migrate_window_state, preset_workspaces


def test_tokens_match_the_v2_palette():
    assert TOKENS.canvas == "#0B0F14"
    assert TOKENS.panel == "#111821"
    assert TOKENS.raised == "#17212D"
    assert TOKENS.line == "#263342"
    assert TOKENS.text == "#E6EDF3"
    assert TOKENS.muted == "#91A0B2"
    assert TOKENS.positive == "#26C281"
    assert TOKENS.negative == "#F05B64"
    assert TOKENS.accent == "#4C9AFF"
    assert TOKENS.warning == "#F0A34A"
    assert TOKENS.font_sans == "Alibaba PuHuiTi 3.0"
    assert TOKENS.font_mono == "Alibaba PuHuiTi 3.0"


def test_workspace_presets_cover_the_five_desks():
    names = [item.name for item in preset_workspaces()]
    assert names == ["看盘", "足迹", "短线", "回测", "账户"]
    book = WorkspaceBook()
    assert book.get("orderflow").chart_view == "footprint"
    assert book.get("orderflow").panels["flow"] is False
    assert book.get("market").panels["flow"] is True
    assert book.get("scalping").panels["flow"] is False
    assert book.get("quant").panels["flow"] is False
    assert book.get("scalping").panels["ticket"] is True
    assert book.get("scalping").panels["account"] is False


def test_workspace_save_rename_and_reset():
    book = WorkspaceBook()
    book.rename("market", "我的盘面")
    book.save_layout("market", {"watch": False, "ticket": True, "account": True, "blotter": True, "context": True}, "abc", "tpo")
    restored = WorkspaceBook(book.export())
    assert restored.get("market").name == "我的盘面"
    assert restored.get("market").chart_view == "tpo"
    assert restored.get("market").state == "abc"
    assert restored.get("market").panels["watch"] is False
    reset = restored.reset("market")
    assert reset is not None
    assert reset.name == "看盘"
    assert reset.state == ""
    assert reset.panels["watch"] is True


def test_migrate_window_state_moves_global_docks_then_clears_them():
    workspace_id, saved, window_state = migrate_window_state("market", {}, "abc123")
    assert workspace_id == "market"
    assert window_state == ""
    assert saved["market"]["state"] == "abc123"
    again_id, again_saved, again_state = migrate_window_state("market", {"market": {"state": "kept"}}, "newer")
    assert again_id == "market"
    assert again_state == ""
    assert again_saved["market"]["state"] == "kept"


def test_load_folds_window_state_into_the_current_workspace(tmp_path):
    path = tmp_path / "config.json"
    cfg = AppConfig()
    cfg.workspace_id = "scalping"
    cfg.window_state = "dock-hex"
    cfg.save(path)
    loaded = AppConfig.load(path)
    assert loaded.window_state == ""
    assert loaded.workspaces["scalping"]["state"] == "dock-hex"


def test_config_keeps_workspace_and_link_group(tmp_path):
    path = tmp_path / "config.json"
    cfg = AppConfig()
    cfg.workspace_id = "quant"
    cfg.link_group = "B"
    cfg.workspaces = {"quant": {"name": "我的回测", "chart_view": "kline", "panels": {"blotter": True}}}
    cfg.save(path)
    loaded = AppConfig.load(path)
    assert loaded.workspace_id == "quant"
    assert loaded.link_group == "B"
    assert loaded.workspaces["quant"]["name"] == "我的回测"


def test_link_group_does_not_cross_groups():
    bus = LinkBus()
    bus.bind("chart", "A")
    bus.bind("watch", "A")
    bus.bind("book", "B")
    assert bus.publish_symbol("chart", "ETH/USDT:USDT") == ["watch"]
    assert bus.publish_timeframe("book", "1m") == []
    bus.bind("chart", "off")
    assert bus.publish_symbol("chart", "ETH/USDT:USDT") == []
    assert bus.publish_crosshair("watch", 10, 100.0) == []
    bus.bind("chart", "A")
    assert bus.publish_crosshair("watch", 10, 99.5) == ["chart"]
    assert bus.crosshair("A").price == 99.5


def test_symbol_search_and_parse():
    universe = ["BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT"]
    assert search_symbols("eth", universe) == ["ETH/USDT:USDT"]
    assert search_symbols("", universe, limit=2) == universe[:2]
    assert parse_symbol("btcusdt") == "BTC/USDT:USDT"
    assert parse_symbol("") == ""
    assert symbol_error("???") == "无法识别合约：???"
    assert blotter_index("filled") == 0
    assert blotter_index("open") == 1
    assert blotter_index("partial") == 1
    assert blotter_index("untriggered") == 2
    assert blotter_index("rejected") is None


def test_command_filter_prefers_a_prefix():
    registry = CommandRegistry()
    registry.add("mode.demo", "切换到演示", lambda: None)
    registry.add("workspace.market", "工作区：看盘", lambda: None)
    found = filter_commands(registry.all(), "工作区")
    assert [item.id for item in found] == ["workspace.market"]
    assert isinstance(found[0], Command)


def test_status_uses_words_for_every_field():
    assert quality_label(False, False, None) == "中断"
    assert quality_label(False, True, 50_000) == "样本"
    assert quality_label(True, False, 100) == "实时"
    assert quality_label(True, False, 5_000) == "延迟"
    assert quality_label(True, False, 20_000) == "陈旧"
    status = describe_status(
        connection="已连上",
        source="OKX SWAP",
        mode="演示",
        account="权益 100,000.00 USDT",
        connected=True,
        replaying=False,
        age_ms=120,
    )
    assert status.connection == "已连上"
    assert latency_label(120) == "行情年龄 120 毫秒"
    assert status.latency == "行情年龄 120 毫秒"
    assert connection_line(status.connection) == "连接 已连上"
    assert status.quality == "实时"
    assert "USDT" in status.account
    assert status.mode == "演示"


def test_dock_registry_hides_and_retitles():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel, QMainWindow

    from galaxy_cqt.shell.docks import DockRegistry

    app = QApplication.instance() or QApplication([])
    host = QMainWindow()
    host.show()
    registry = DockRegistry(host)
    dock = registry.register("watch", "自选", QLabel("自选"), Qt.DockWidgetArea.LeftDockWidgetArea)
    app.processEvents()
    assert "watch" in registry.ids()
    assert dock.objectName() == "watch"
    registry.set_status("watch", "6")
    assert "6" in dock.windowTitle()
    registry.set_visible("watch", False)
    app.processEvents()
    assert registry.visible("watch") is False
    registry.set_visible("watch", True)
    registry.set_floating("watch", True)
    app.processEvents()
    assert dock.isFloating()
    host.close()
