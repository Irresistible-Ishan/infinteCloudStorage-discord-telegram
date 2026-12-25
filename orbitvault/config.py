from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .constants import TARGET_PACKET_SIZE
from .crypto import CryptoError, VaultCrypto, protect_secret, unprotect_secret

APP_FOLDER = "OrbitVault"


class ConfigError(Exception):
    pass


def default_data_dir() -> Path:
    override = os.environ.get("ORBITVAULT_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / APP_FOLDER
    return Path.home() / ".orbitvault"


def config_path(data_dir: Path) -> Path:
    return data_dir / "config.json"


def state_path(data_dir: Path) -> Path:
    return data_dir / "state.json"


def temp_dir(data_dir: Path) -> Path:
    path = data_dir / "temp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir(data_dir: Path) -> Path:
    path = data_dir / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            if os.path.exists(tmp_name):
                os.remove(tmp_name)
        except OSError:
            pass


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


@dataclass
class BotConfig:
    username: str = ""
    token: str = ""
    label: str = ""

    def public(self) -> dict[str, str]:
        return {"username": self.username, "label": self.label}

    def storage(self) -> dict[str, str]:
        return {
            "username": self.username,
            "label": self.label,
            "token_protected": protect_secret(self.token),
        }


@dataclass
class AppConfig:
    discord_channel_id: str = ""
    telegram_chat_id: str = ""
    discord_bots: list[BotConfig] = field(default_factory=list)
    telegram_bots: list[BotConfig] = field(default_factory=list)
    key_name: str = ""
    key_passphrase: str = ""
    key_fingerprint: str = ""
    data_dir: Path = field(default_factory=default_data_dir)

    @property
    def has_key(self) -> bool:
        return bool(self.key_name and self.key_passphrase and self.key_fingerprint)

    @property
    def has_bots(self) -> bool:
        return bool(self.discord_bots or self.telegram_bots)

    @property
    def is_configured(self) -> bool:
        return self.has_key and bool((self.discord_bots and self.discord_channel_id.strip()) or (self.telegram_bots and self.telegram_chat_id.strip()))

    def crypto(self) -> VaultCrypto | None:
        if not self.has_key:
            return None
        try:
            return VaultCrypto.from_stored(self.key_name, self.key_passphrase, self.key_fingerprint)
        except (CryptoError, ValueError) as exc:
            raise ConfigError(f"Stored encryption key is invalid: {exc}") from exc

    def set_key(self, key_name: str, passphrase: str) -> VaultCrypto:
        crypto = VaultCrypto.create(key_name, passphrase)
        self.key_name = crypto.key_name
        self.key_passphrase = passphrase
        self.key_fingerprint = crypto.fingerprint
        return crypto

    def clear_key(self) -> None:
        self.key_name = ""
        self.key_passphrase = ""
        self.key_fingerprint = ""

    def public(self) -> dict[str, Any]:
        return {
            "discord_channel_id": self.discord_channel_id,
            "telegram_chat_id": self.telegram_chat_id,
            "discord_bots": [b.public() for b in self.discord_bots],
            "telegram_bots": [b.public() for b in self.telegram_bots],
            "key_name": self.key_name,
            "key_fingerprint": self.key_fingerprint,
            "has_key": self.has_key,
        }

    def apply_public(self, data: dict[str, Any]) -> None:
        self.discord_channel_id = str(data.get("discord_channel_id", "") or "").strip()
        self.telegram_chat_id = str(data.get("telegram_chat_id", "") or "").strip()
        self.discord_bots = self._merge_bots(data.get("discord_bots", []), self.discord_bots)
        self.telegram_bots = self._merge_bots(data.get("telegram_bots", []), self.telegram_bots)

    @staticmethod
    def _merge_bots(incoming: Any, previous: list[BotConfig]) -> list[BotConfig]:
        old_by_user = {b.username.strip().lower(): b for b in previous if b.username.strip()}
        old_by_label = {b.label.strip().lower(): b for b in previous if b.label.strip()}
        result: list[BotConfig] = []
        seen: set[str] = set()
        if not isinstance(incoming, list):
            return result
        for item in incoming:
            if not isinstance(item, dict):
                continue
            username = str(item.get("username", "") or "").strip()
            label = str(item.get("label", "") or "").strip()
            token = str(item.get("token", "") or "").strip()
            key = username.lower() or label.lower()
            if not key or key in seen:
                continue
            if not token:
                previous_bot = old_by_user.get(username.lower()) or old_by_label.get(label.lower())
                if previous_bot is None:
                    continue
                token = previous_bot.token
                if not username:
                    username = previous_bot.username
                if not label:
                    label = previous_bot.label
            seen.add(key)
            result.append(BotConfig(username=username, token=token, label=label))
        return result

    def save(self) -> None:
        payload = {
            "version": 1,
            "discord_channel_id": self.discord_channel_id,
            "telegram_chat_id": self.telegram_chat_id,
            "discord_bots": [b.storage() for b in self.discord_bots],
            "telegram_bots": [b.storage() for b in self.telegram_bots],
            "key_name": self.key_name,
            "key_fingerprint": self.key_fingerprint,
            "key_secret": protect_secret(self.key_passphrase) if self.key_passphrase else "",
        }
        atomic_write_json(config_path(self.data_dir), payload)

    @classmethod
    def load(cls, data_dir: Path | None = None) -> "AppConfig":
        directory = Path(data_dir) if data_dir is not None else default_data_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = config_path(directory)
        cfg = cls(data_dir=directory)
        if not path.exists():
            return cfg
        try:
            payload = _read_json(path)
            if not isinstance(payload, dict):
                raise ValueError("config root is not an object")
            cfg.discord_channel_id = str(payload.get("discord_channel_id", "") or "")
            cfg.telegram_chat_id = str(payload.get("telegram_chat_id", "") or "")
            cfg.discord_bots = cls._load_bots(payload.get("discord_bots", []))
            cfg.telegram_bots = cls._load_bots(payload.get("telegram_bots", []))
            cfg.key_name = str(payload.get("key_name", "") or "")
            cfg.key_fingerprint = str(payload.get("key_fingerprint", "") or "")
            cfg.key_passphrase = unprotect_secret(str(payload.get("key_secret", "") or ""))
        except Exception as exc:  # noqa: BLE001
            raise ConfigError(f"Could not load config: {exc}") from exc
        return cfg

    @staticmethod
    def _load_bots(items: Any) -> list[BotConfig]:
        result: list[BotConfig] = []
        if not isinstance(items, list):
            return result
        for item in items:
            if not isinstance(item, dict):
                continue
            username = str(item.get("username", "") or "").strip()
            label = str(item.get("label", "") or "").strip()
            token = unprotect_secret(str(item.get("token_protected", "") or "")).strip()
            if token:
                result.append(BotConfig(username=username, token=token, label=label))
        return result


def default_state() -> dict[str, Any]:
    return {
        "version": 1,
        "revision": 0,
        "tg": {
            "manifest": None,
            "manifest_message_id": None,
            "last_scan_manifest": None,
            "chat_id": None,
            "chat_title": None,
        },
        "dc": {
            "channel_id": None,
            "channel_name": None,
            "guild_name": None,
        },
        "last_packet_limit": TARGET_PACKET_SIZE,
        "key_fingerprint": "",
    }


def load_state(data_dir: Path) -> dict[str, Any]:
    path = state_path(data_dir)
    state = default_state()
    if not path.exists():
        return state
    try:
        raw = _read_json(path)
    except Exception:  # noqa: BLE001
        return state
    if not isinstance(raw, dict):
        return state
    for key, value in raw.items():
        if key in ("tg", "dc") and isinstance(value, dict):
            state[key].update(value)
        else:
            state[key] = value
    return state


def save_state(data_dir: Path, state: dict[str, Any]) -> None:
    atomic_write_json(state_path(data_dir), state)


def reset_state(data_dir: Path) -> dict[str, Any]:
    state = default_state()
    save_state(data_dir, state)
    clear_temp(data_dir)
    return state


def clear_temp(data_dir: Path) -> None:
    path = data_dir / "temp"
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)
