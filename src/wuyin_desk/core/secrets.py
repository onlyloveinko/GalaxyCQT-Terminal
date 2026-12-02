"""交易所密钥的本机加密存储。

优先放进操作系统密钥环；密钥环不可用时，主密钥写在应用数据目录，
权限 0600，业务密钥用 Fernet 加密后落盘。仓库和示例配置里没有密钥。
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from wuyin_desk.paths import app_data_dir

_ENV = {
    "binance": ("BINANCE_API_KEY", "BINANCE_API_SECRET", None),
    "bybit": ("BYBIT_API_KEY", "BYBIT_API_SECRET", None),
    "okx": ("OKX_API_KEY", "OKX_API_SECRET", "OKX_PASSPHRASE"),
}


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, value = text.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def env_credentials(venue: str) -> dict | None:
    spec = _ENV.get(venue)
    if not spec:
        return None
    key = os.environ.get(spec[0], "").strip()
    secret = os.environ.get(spec[1], "").strip()
    password = os.environ.get(spec[2], "").strip() if spec[2] else ""
    if not key or not secret:
        return None
    return {"key": key, "secret": secret, "password": password}


class SecretStore:
    def __init__(self, root: Path | None = None, use_keyring: bool = True):
        self.root = Path(root) if root is not None else app_data_dir()
        self.root.mkdir(parents=True, exist_ok=True)
        self.use_keyring = use_keyring
        self._fernet = Fernet(self._master_key())

    def _master_key(self) -> bytes:
        if self.use_keyring:
            try:
                import keyring

                existing = keyring.get_password("wuyin-desk", "master")
                if existing:
                    return existing.encode()
                fresh = Fernet.generate_key().decode()
                keyring.set_password("wuyin-desk", "master", fresh)
                return fresh.encode()
            except Exception:
                pass
        path = self.root / "master.key"
        if path.exists():
            return path.read_bytes().strip()
        key = Fernet.generate_key()
        path.write_bytes(key)
        try:
            path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        return key

    def _read(self) -> dict:
        path = self.root / "secrets.bin"
        if not path.exists():
            return {}
        try:
            raw = self._fernet.decrypt(path.read_bytes())
        except InvalidToken:
            return {}
        data = json.loads(raw.decode())
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict) -> None:
        blob = self._fernet.encrypt(json.dumps(data).encode())
        path = self.root / "secrets.bin"
        path.write_bytes(blob)
        try:
            path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass

    def save(self, venue: str, key: str, secret: str, password: str = "") -> None:
        data = self._read()
        data[venue] = {"key": key.strip(), "secret": secret.strip(), "password": password.strip()}
        self._write(data)

    def load(self, venue: str) -> dict | None:
        row = self._read().get(venue)
        if not row or not row.get("key") or not row.get("secret"):
            return None
        return {
            "key": str(row.get("key", "")),
            "secret": str(row.get("secret", "")),
            "password": str(row.get("password", "")),
        }

    def delete(self, venue: str) -> None:
        data = self._read()
        data.pop(venue, None)
        self._write(data)

    def resolve(self, venue: str) -> dict | None:
        stored = self.load(venue)
        if stored:
            return stored
        return env_credentials(venue)
