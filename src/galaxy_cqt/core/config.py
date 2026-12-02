from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from galaxy_cqt.core.risk import RiskLimits
from galaxy_cqt.paths import app_data_dir
from galaxy_cqt.shell.links import GROUPS
from galaxy_cqt.shell.workspace import clean_saved, migrate_window_state
from galaxy_cqt.ui.drawings import clean_book

DEFAULT_WATCHLIST = [
    "BTC/USDT:USDT",
    "ETH/USDT:USDT",
    "SOL/USDT:USDT",
    "BNB/USDT:USDT",
    "XRP/USDT:USDT",
    "DOGE/USDT:USDT",
]


@dataclass
class AppConfig:
    venue: str = "binance"
    mode: str = "demo"  # demo / paper / live
    sandbox: bool = False
    symbol: str = "BTC/USDT:USDT"
    timeframe: str = "15m"
    watchlist: list[str] = field(default_factory=lambda: list(DEFAULT_WATCHLIST))
    leverage: float = 5.0
    margin_mode: str = "cross"
    maker_fee: float = 0.0002
    taker_fee: float = 0.0005
    slippage_bps: float = 1.0
    mmr: float = 0.004
    demo_balance: float = 100_000.0
    risk: RiskLimits = field(default_factory=RiskLimits)
    geometry: str = ""
    window_state: str = ""
    show_ema: bool = True
    show_vwap: bool = True
    show_position_lines: bool = True
    chart_engine: str = "web"  # web / qt
    drawings: dict = field(default_factory=dict)
    workspace_id: str = "market"
    workspaces: dict = field(default_factory=dict)
    link_group: str = "A"

    def to_dict(self) -> dict:
        raw = asdict(self)
        raw["risk"] = self.risk.to_dict()
        return raw

    def save(self, path: Path | None = None) -> None:
        target = path or (app_data_dir() / "config.json")
        target.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path | None = None) -> "AppConfig":
        target = path or (app_data_dir() / "config.json")
        cfg = cls()
        if not target.exists():
            return cfg
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cfg
        if not isinstance(raw, dict):
            return cfg
        risk = RiskLimits.from_dict(raw.get("risk") if isinstance(raw.get("risk"), dict) else {})
        data = cfg.to_dict()
        for key, value in raw.items():
            if key == "risk":
                continue
            if key in data:
                data[key] = value
        data["risk"] = risk
        watch = data.get("watchlist") or list(DEFAULT_WATCHLIST)
        data["watchlist"] = [str(s) for s in watch if isinstance(s, str) and s]
        if data["mode"] not in ("demo", "paper", "live"):
            data["mode"] = "demo"
        if data["venue"] not in ("binance", "bybit", "okx"):
            data["venue"] = "binance"
        if data["margin_mode"] not in ("cross", "isolated"):
            data["margin_mode"] = "cross"
        if data["chart_engine"] not in ("web", "qt"):
            data["chart_engine"] = "web"
        data["drawings"] = clean_book(data.get("drawings"))
        data["workspaces"] = clean_saved(data.get("workspaces"))
        if not isinstance(data.get("workspace_id"), str) or not data["workspace_id"].strip():
            data["workspace_id"] = "market"
        workspace_id, workspaces, window_state = migrate_window_state(
            data["workspace_id"],
            data["workspaces"],
            data.get("window_state") if isinstance(data.get("window_state"), str) else "",
        )
        data["workspace_id"] = workspace_id
        data["workspaces"] = workspaces
        data["window_state"] = window_state
        if data.get("link_group") not in GROUPS:
            data["link_group"] = "A"
        return cls(**data)
