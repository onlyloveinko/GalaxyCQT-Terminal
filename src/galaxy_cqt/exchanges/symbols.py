from __future__ import annotations

VENUES = {
    "binance": {
        "label": "Binance USDT-M",
        "ccxt": "binanceusdm",
        "options": {"defaultType": "swap"},
        "sandbox": True,
    },
    "bybit": {
        "label": "Bybit Linear",
        "ccxt": "bybit",
        "options": {"defaultType": "swap"},
        "sandbox": True,
    },
    "okx": {
        "label": "OKX SWAP",
        "ccxt": "okx",
        "options": {"defaultType": "swap"},
        "sandbox": True,
    },
}

# OKX USDT 永续面值（张 -> 标的币）。CCXT 加载市场后会覆盖。
OKX_CONTRACT = {
    "BTC": 0.01,
    "ETH": 0.1,
    "SOL": 1.0,
    "BNB": 0.01,
    "XRP": 100.0,
    "DOGE": 1000.0,
}

TIMEFRAMES = ["1m", "5m", "15m", "1h", "4h", "1d"]

TF_MS = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}

BARS_PER_YEAR = {
    "1m": 365 * 24 * 60,
    "5m": 365 * 24 * 12,
    "15m": 365 * 24 * 4,
    "1h": 365 * 24,
    "4h": 365 * 6,
    "1d": 365,
}


def unified(base: str) -> str:
    return f"{base.upper()}/USDT:USDT"


def display_symbol(symbol: str) -> str:
    return symbol.split("/")[0].upper() + "USDT"


def base_asset(symbol: str) -> str:
    return symbol.split("/")[0].upper()


def parse_user_symbol(text: str) -> str:
    raw = text.strip().upper()
    if not raw:
        raise ValueError("空的合约代码")
    if "/" in raw and ":" in raw:
        return raw
    compact = raw.replace(" ", "").replace("_", "").replace("-SWAP", "")
    compact = compact.replace("-", "").replace("/", "").replace("PERP", "")
    if compact.endswith("USDT"):
        base = compact[: -4]
    else:
        base = compact
    if not base or not base.isalnum():
        raise ValueError(f"无法识别合约：{text}")
    return unified(base)


def binance_stream_symbol(symbol: str) -> str:
    return base_asset(symbol).lower() + "usdt"


def bybit_symbol(symbol: str) -> str:
    return base_asset(symbol) + "USDT"


def okx_swap(symbol: str) -> str:
    return base_asset(symbol) + "-USDT-SWAP"


def okx_index(symbol: str) -> str:
    return base_asset(symbol) + "-USDT"


def from_binance(stream_symbol: str) -> str:
    text = stream_symbol.upper()
    if text.endswith("USDT"):
        return unified(text[:-4])
    return unified(text)


def from_bybit(symbol: str) -> str:
    text = symbol.upper()
    if text.endswith("USDT"):
        return unified(text[:-4])
    return unified(text)


def from_okx(inst_id: str) -> str:
    base = inst_id.upper().split("-")[0]
    return unified(base)
