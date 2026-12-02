from __future__ import annotations

import os
from pathlib import Path

from platformdirs import user_data_dir

APP_NAME = "galaxy-cqt"
ORG = "GalaxyCQT"


def package_dir() -> Path:
    return Path(__file__).resolve().parent


def resource_dir() -> Path:
    return package_dir() / "resources"


def sample_dir() -> Path:
    return resource_dir() / "sample"


def font_dir() -> Path:
    return resource_dir() / "fonts"


def asset_dir() -> Path:
    return package_dir() / "ui" / "assets"


def app_data_dir() -> Path:
    override = os.environ.get("GALAXY_CQT_DATA_DIR")
    if override:
        path = Path(override)
    else:
        path = Path(user_data_dir(APP_NAME, ORG))
    path.mkdir(parents=True, exist_ok=True)
    (path / "strategies").mkdir(exist_ok=True)
    (path / "backtests").mkdir(exist_ok=True)
    return path


def user_strategy_dir() -> Path:
    path = app_data_dir() / "strategies"
    path.mkdir(parents=True, exist_ok=True)
    return path
