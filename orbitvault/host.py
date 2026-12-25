from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from .config import AppConfig
from .crypto import CryptoError
from .engine import EngineError, OperationCancelled, VaultEngine
from .tempguard import cleanup_stale_temp

log = logging.getLogger("orbitvault.host")


class EngineHost(QObject):
    engineEvent = Signal(dict)
    started = Signal(str)
    finished = Signal(str, object)
    failed = Signal(str, str, bool, object)

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        cleanup_stale_temp(config.data_dir)
        self.engine = VaultEngine(config, emit=self._emit_engine_event)
        self._lock = threading.Lock()
        self._busy_kind: str | None = None

    def _emit_engine_event(self, event: dict[str, Any]) -> None:
        self.engineEvent.emit(event)

    @property
    def config(self) -> AppConfig:
        return self.engine.config

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._busy_kind is not None

    @property
    def busy_kind(self) -> str | None:
        with self._lock:
            return self._busy_kind

    def submit(self, kind: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> bool:
        with self._lock:
            if self._busy_kind is not None:
                return False
            self._busy_kind = kind
        self.started.emit(kind)
        threading.Thread(
            target=self._run,
            args=(kind, fn, args, kwargs),
            name=f"orbitvault-{kind}",
            daemon=True,
        ).start()
        return True

    def _run(self, kind: str, fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        try:
            result = fn(*args, **kwargs)
        except OperationCancelled as exc:
            self._finish_busy()
            self._safe_refresh()
            self.failed.emit(kind, str(exc) or "Operation cancelled.", True, self._error_details(exc))
        except EngineError as exc:
            self._finish_busy()
            self._safe_refresh()
            self.failed.emit(kind, str(exc) or "Operation failed.", False, self._error_details(exc))
        except Exception as exc:  # noqa: BLE001
            log.exception("Unexpected failure in %s", kind)
            self._finish_busy()
            self._safe_refresh()
            message = str(exc).strip() or type(exc).__name__
            self.failed.emit(kind, message, False, None)
        else:
            self._finish_busy()
            self._safe_refresh()
            self.finished.emit(kind, result)

    @staticmethod
    def _error_details(exc: BaseException) -> dict[str, Any] | None:
        details = getattr(exc, "details", None)
        return details if isinstance(details, dict) else None

    def _finish_busy(self) -> None:
        with self._lock:
            self._busy_kind = None

    def _safe_refresh(self) -> None:
        try:
            self.refresh_runtime()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ actions
    def connect(self) -> bool:
        return self.submit("connect", self.engine.reconnect)

    def scan(self) -> bool:
        return self.submit("scan", self.engine.scan)

    def backup(self, paths: list[str], mode: str) -> bool:
        return self.submit("backup", self.engine.backup, paths, mode)

    def resume_backup(self) -> bool:
        return self.submit("resume", self.engine.resume_backup)

    def load(self, entity_id: str) -> bool:
        return self.submit("load", self.engine.load_entity, entity_id)

    def resync(self) -> bool:
        return self.submit("resync", self.engine.resync)

    def test_connections(self) -> bool:
        return self.submit("test", self.engine.test_connections)

    def discover_chats(self) -> bool:
        return self.submit("discover", self.engine.discover_telegram_chats)

    def save_settings(self, payload: dict[str, Any], lock_key: tuple[str, str, str] | None = None) -> bool:
        return self.submit("save", self._save_settings_work, payload, lock_key)

    def _save_settings_work(self, payload: dict[str, Any], lock_key: tuple[str, str, str] | None) -> dict[str, Any]:
        cfg = self.engine.config
        if lock_key is not None:
            name, passphrase, confirm = lock_key
            if passphrase != confirm:
                raise EngineError("The key passphrase and confirmation do not match.")
            try:
                cfg.set_key(name, passphrase)
            except (ValueError, CryptoError) as exc:
                raise EngineError(str(exc)) from exc
        cfg.apply_public(payload)
        cfg.save()
        connection = self.engine.reconnect()
        return {"config": cfg.public(), "connection": connection}

    def lock_key(self, key_name: str, passphrase: str, confirm: str) -> bool:
        return self.submit("lock_key", self._lock_key_work, key_name, passphrase, confirm)

    def _lock_key_work(self, key_name: str, passphrase: str, confirm: str) -> dict[str, Any]:
        if passphrase != confirm:
            raise EngineError("The key passphrase and confirmation do not match.")
        cfg = self.engine.config
        try:
            cfg.set_key(key_name, passphrase)
        except (ValueError, CryptoError) as exc:
            raise EngineError(str(exc)) from exc
        cfg.save()
        return {"config": cfg.public()}

    def reset_key(self, key_name: str, passphrase: str, confirm: str) -> bool:
        return self.submit("reset_key", self._reset_key_work, key_name, passphrase, confirm)

    def _reset_key_work(self, key_name: str, passphrase: str, confirm: str) -> dict[str, Any]:
        result = self.engine.reset_key(key_name, passphrase, confirm)
        return {"reset": result, "config": self.engine.config.public(), "connection": self.engine.connection_state()}

    def cancel(self) -> None:
        try:
            self.engine.cancel()
        except Exception:  # noqa: BLE001
            pass

    def refresh_runtime(self) -> None:
        self.engine._emit_runtime()

    def shutdown(self) -> None:
        try:
            self.engine.cancel()
            self.engine.shutdown()
        except Exception:  # noqa: BLE001
            log.exception("Engine shutdown failed")
