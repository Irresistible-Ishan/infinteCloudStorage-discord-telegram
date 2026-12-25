from __future__ import annotations

import io
import json
import math
import os
import queue
import re
import shutil
import threading
import time
import uuid
import zipfile
import zlib
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from .config import (
    AppConfig,
    ConfigError,
    atomic_write_json,
    clear_temp,
    default_state,
    load_state,
    reset_state,
    save_state,
    temp_dir,
)
from .constants import (
    DISCORD_FREE_PACKET_SIZE,
    ENCRYPTION_METHOD,
    ENC_OVERHEAD,
    MAX_PACKET_BASE_LENGTH,
    PACKET_EXT,
    TARGET_PACKET_SIZE,
    TELEGRAM_MAX_MESSAGES,
    TELEGRAM_MIN_INTERVAL,
    TELEGRAM_WINDOW_SECONDS,
    DISCORD_MAX_MESSAGES,
    DISCORD_MIN_INTERVAL,
    DISCORD_WINDOW_SECONDS,
)
from .crypto import CryptoError, DecryptionError, VaultCrypto, validate_passphrase
from .gallery import build_gallery, merged_infos, part_map, plan_resync
from .models import EntityInfo, PacketRef, PlatformSide, UploadJob
from .packets import (
    build_caption,
    build_reset_notice,
    make_packet_name,
    manifest_filename,
    safe_fs_component,
    sanitize_base,
    sanitize_ext,
)
from .platforms.common import (
    AuthError,
    PlatformError,
    RateLimited,
    UploadRejected,
)
from .platforms.discord import DiscordPlatform
from .platforms.telegram import TelegramPlatform
from .scheduler import AcquireCancelled, AdaptiveScheduler, SchedulerExhausted
from .tempguard import TempLease


_ZIP_STORED_EXTS = {
    "png", "jpg", "jpeg", "gif", "webp", "bmp", "ico", "tif", "tiff",
    "mp4", "mkv", "mov", "avi", "webm", "m4v", "wmv", "flv", "3gp", "mpeg", "mpg",
    "mp3", "m4a", "aac", "ogg", "opus", "flac", "wma",
    "zip", "rar", "7z", "gz", "xz", "bz2", "zst", "tgz", "apk", "jar",
    "pdf", "docx", "xlsx", "pptx", "odt", "ods", "odp", "woff", "woff2",
}


def _zip_should_compress(path: Path) -> bool:
    if path.suffix.lower().lstrip(".") in _ZIP_STORED_EXTS:
        return False
    try:
        with path.open("rb") as handle:
            sample = handle.read(1024 * 1024)
    except OSError:
        return False
    if len(sample) < 4096:
        return False
    return len(zlib.compress(sample, 1)) < len(sample) * 0.92


class EngineError(Exception):
    def __init__(self, message: str = "", details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.details = details


class OperationCancelled(EngineError):
    pass


@dataclass
class _PreparedBundle:
    entities: dict[str, EntityInfo]
    jobs: list[UploadJob]


@dataclass
class _BackupResume:
    workdir: Path
    lease: TempLease | None
    entities: dict[str, EntityInfo]
    jobs: list[UploadJob]
    platforms: list[str]
    results: dict[str, dict[str, PacketRef]]
    errors: dict[str, str]
    limit: int
    warnings: list[str]
    tg_base: dict[str, Any] | None
    tg_prev_id: int | None
    key_name: str
    key_fingerprint: str


class VaultEngine:
    def __init__(self, config: AppConfig, emit: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.config = config
        self.data_dir = config.data_dir
        self._emit_cb = emit
        self.tg: TelegramPlatform | None = None
        self.dc: DiscordPlatform | None = None
        self.tg_sched: AdaptiveScheduler | None = None
        self.dc_sched: AdaptiveScheduler | None = None
        self._built = False
        self._enabled = {"telegram": False, "discord": False}
        self._connect_errors = {"telegram": None, "discord": None}  # type: dict[str, str | None]
        self._connect_warnings = {"telegram": [], "discord": []}  # type: dict[str, list[str]]
        self._op_lock = threading.Lock()
        self._abort_lock = threading.Lock()
        self._abort_events: set[threading.Event] = set()
        self._cancel = threading.Event()
        self._last_sides: dict[str, PlatformSide] | None = None
        self._loaded: dict[str, dict[str, Any]] = {}
        self._leases: dict[str, TempLease] = {}
        self._closed = False
        self._resume: _BackupResume | None = self._load_resume_checkpoint()

    # ------------------------------------------------------------------ utilities
    def _acquire_lease(self, directory: Path) -> None:
        lease = TempLease(directory)
        lease.acquire()
        self._leases[str(directory)] = lease

    def _discard_temp_dir(self, directory: Path | str) -> None:
        path = Path(directory)
        lease = self._leases.pop(str(path), None)
        if lease is not None:
            lease.release()
        shutil.rmtree(path, ignore_errors=True)

    def _resume_root(self) -> Path:
        return self.data_dir / "resume"

    def _discard_resume_locked(self, extra_state: _BackupResume | None = None) -> None:
        states = [self._resume]
        if extra_state is not None and extra_state is not self._resume:
            states.append(extra_state)
        self._resume = None
        for state in states:
            if state is not None and state.lease is not None:
                state.lease.release()
        shutil.rmtree(self._resume_root(), ignore_errors=True)

    def _discard_resume_state_locked(self, state: _BackupResume) -> None:
        if state.lease is not None:
            state.lease.release()
        if self._resume is state:
            self._resume = None
        shutil.rmtree(self._resume_root(), ignore_errors=True)

    def _load_resume_checkpoint(self) -> _BackupResume | None:
        root = self._resume_root()
        checkpoint = root / "checkpoint.json"
        if not checkpoint.is_file():
            return None
        try:
            data = json.loads(checkpoint.read_text(encoding="utf-8"))
            if int(data.get("version") or 0) != 1:
                return None
            name = str(data.get("workdir") or "")
            if not name.startswith("backup-") or Path(name).name != name:
                return None
            workdir = root / name
            if not workdir.is_dir():
                return None
            entities = {
                str(eid): EntityInfo.from_manifest(raw, str(data.get("key_fingerprint") or ""))
                for eid, raw in (data.get("entities") or {}).items()
            }
            jobs: list[UploadJob] = []
            for raw in data.get("jobs") or []:
                relative = str(raw.get("file") or "")
                relative_path = Path(relative)
                if not relative or relative_path.is_absolute() or ".." in relative_path.parts:
                    return None
                packet_path = workdir / relative_path
                if not packet_path.is_file():
                    return None
                jobs.append(
                    UploadJob(
                        name=str(raw["name"]),
                        caption=str(raw.get("caption") or ""),
                        path=packet_path,
                        label=str(raw.get("label") or ""),
                    )
                )
            job_names = {job.name for job in jobs}
            platforms = [
                str(p) for p in (data.get("platforms") or []) if str(p) in ("telegram", "discord")
            ]
            if not jobs or not platforms:
                return None
            results: dict[str, dict[str, PacketRef]] = {}
            for platform in platforms:
                refs: dict[str, PacketRef] = {}
                raw_refs = (data.get("results") or {}).get(platform) or {}
                for ref_name, raw_ref in raw_refs.items():
                    if str(ref_name) not in job_names:
                        continue
                    refs[str(ref_name)] = PacketRef(**raw_ref)
                results[platform] = refs
            lease = TempLease(workdir)
            try:
                lease.acquire()
            except Exception:  # noqa: BLE001
                return None
            return _BackupResume(
                workdir=workdir,
                lease=lease,
                entities=entities,
                jobs=jobs,
                platforms=platforms,
                results=results,
                errors={
                    str(k): str(v)
                    for k, v in (data.get("errors") or {}).items()
                    if str(k) in platforms
                },
                limit=int(data.get("limit") or TARGET_PACKET_SIZE),
                warnings=[str(w) for w in (data.get("warnings") or [])],
                tg_base=data.get("tg_base") if isinstance(data.get("tg_base"), dict) else None,
                tg_prev_id=int(data["tg_prev_id"]) if data.get("tg_prev_id") is not None else None,
                key_name=str(data.get("key_name") or ""),
                key_fingerprint=str(data.get("key_fingerprint") or ""),
            )
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _resume_job_file(state: _BackupResume, job: UploadJob) -> str:
        try:
            return job.path.relative_to(state.workdir).as_posix()
        except ValueError:
            return job.path.name

    def _save_resume_checkpoint_locked(self, state: _BackupResume) -> None:
        root = self._resume_root()
        root.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "workdir": state.workdir.name,
            "limit": state.limit,
            "platforms": list(state.platforms),
            "key_name": state.key_name,
            "key_fingerprint": state.key_fingerprint,
            "entities": {eid: info.to_manifest() for eid, info in state.entities.items()},
            "jobs": [
                {
                    "name": job.name,
                    "caption": job.caption,
                    "file": self._resume_job_file(state, job),
                    "label": job.label,
                }
                for job in state.jobs
            ],
            "results": {
                platform: {name: asdict(ref) for name, ref in state.results.get(platform, {}).items()}
                for platform in state.platforms
            },
            "errors": dict(state.errors),
            "warnings": list(state.warnings),
            "tg_base": state.tg_base,
            "tg_prev_id": state.tg_prev_id,
        }
        atomic_write_json(root / "checkpoint.json", payload)

    def _resume_details(self, state: _BackupResume) -> dict[str, Any]:
        total = len(state.jobs)
        return {
            "resumable": True,
            "platforms": list(state.platforms),
            "done": {platform: len(state.results.get(platform, {})) for platform in state.platforms},
            "total": total,
            "errors": {
                platform: state.errors[platform]
                for platform in state.platforms
                if platform in state.errors
            },
            "packet_size_limit": state.limit,
        }

    def _emit_backup_states_locked(
        self, state: _BackupResume, stage: str = "backup", cancelled: bool = False
    ) -> None:
        total = len(state.jobs)
        for platform in state.platforms:
            done = len(state.results.get(platform, {}))
            error = state.errors.get(platform)
            if error:
                message = f"Stopped at {done}/{total} packets: {error}"
                phase = "error"
            elif done >= total:
                message = f"All {total} packets uploaded. Waiting to publish the final index."
                phase = "complete"
            elif cancelled:
                message = f"Paused at {done}/{total} packets. Use Resume backup to continue."
                phase = "upload"
            else:
                message = f"{done}/{total} packets uploaded. {total - done} remaining."
                phase = "upload"
            self._progress(
                stage,
                platform,
                mode="determinate" if total else "idle",
                done=done,
                total=total,
                message=message,
                active=False,
                phase=phase,
                unit="packets",
            )

    def _park_resume_locked(
        self,
        state: _BackupResume,
        error_message: str = "",
        stage: str = "backup",
        cancelled: bool = False,
    ) -> dict[str, Any]:
        if error_message and not state.errors:
            state.errors[state.platforms[0]] = error_message
        try:
            self._save_resume_checkpoint_locked(state)
        except Exception:  # noqa: BLE001
            pass
        self._resume = state
        self._emit_backup_states_locked(state, stage, cancelled=cancelled)
        return self._resume_details(state)

    def _emit(self, event: dict[str, Any]) -> None:
        if self._emit_cb is None:
            return
        try:
            self._emit_cb(event)
        except Exception:  # noqa: BLE001
            pass

    def _progress(
        self,
        stage: str,
        platform: str,
        *,
        mode: str = "determinate",
        done: int = 0,
        total: int = 0,
        message: str = "",
        active: bool = True,
        phase: str = "",
        unit: str = "",
        percent: int | None = None,
    ) -> None:
        done_value = int(done)
        total_value = int(total)
        if percent is None and mode == "determinate" and total_value > 0:
            percent = max(0, min(100, done_value * 100 // total_value))
        self._emit(
            {
                "type": "progress",
                "stage": stage,
                "platform": platform,
                "mode": mode,
                "done": done_value,
                "total": total_value,
                "percent": percent,
                "phase": phase,
                "unit": unit,
                "message": message,
                "active": bool(active),
            }
        )

    def _fail_progress(self, stage: str, message: str) -> None:
        for platform in ("telegram", "discord"):
            self._progress(stage, platform, mode="idle", done=0, total=0, message=message, active=False)

    def _platform_views(self) -> dict[str, dict[str, Any]]:
        views: dict[str, dict[str, Any]] = {}
        for platform in ("telegram", "discord"):
            adapter = self.tg if platform == "telegram" else self.dc
            sched = self.tg_sched if platform == "telegram" else self.dc_sched
            if not self._enabled.get(platform):
                views[platform] = {
                    "platform": platform,
                    "role": "off",
                    "healthy": 0,
                    "total": 0,
                    "active": 0,
                    "recent_messages": 0,
                    "capacity": 0,
                    "error": None,
                }
                continue
            err = self._connect_errors.get(platform)
            if sched is None or adapter is None or not adapter.connected:
                views[platform] = {
                    "platform": platform,
                    "role": "error",
                    "healthy": 0,
                    "total": len(adapter.workers) if adapter is not None else 0,
                    "active": 0,
                    "recent_messages": 0,
                    "capacity": 0,
                    "error": err or "Not connected",
                }
                continue
            view = sched.platform_status()
            view["error"] = None
            view["platform"] = platform
            views[platform] = view
        return views

    def _emit_runtime(self) -> None:
        views = self._platform_views()
        self._emit({"type": "platform_status", "platforms": views})
        bots: list[dict[str, Any]] = []
        for platform, sched in (("telegram", self.tg_sched), ("discord", self.dc_sched)):
            if sched is None:
                continue
            for item in sched.snapshot():
                item["platform"] = platform
                bots.append(item)
        self._emit({"type": "bots", "bots": bots})

    def _register_abort(self, event: threading.Event) -> None:
        with self._abort_lock:
            self._abort_events.add(event)

    def _unregister_abort(self, event: threading.Event) -> None:
        with self._abort_lock:
            self._abort_events.discard(event)

    def cancel(self) -> None:
        self._cancel.set()
        with self._abort_lock:
            for event in list(self._abort_events):
                event.set()

    def _ready(self, platform: str) -> bool:
        adapter = self.tg if platform == "telegram" else self.dc
        sched = self.tg_sched if platform == "telegram" else self.dc_sched
        return bool(self._enabled.get(platform) and adapter is not None and adapter.connected and sched is not None)

    def _adapter(self, platform: str):
        return self.tg if platform == "telegram" else self.dc

    def _channel_id(self, platform: str) -> str:
        return self.config.telegram_chat_id if platform == "telegram" else self.config.discord_channel_id

    # ------------------------------------------------------------------ connection
    def _close_adapters(self) -> None:
        for sched in (self.tg_sched, self.dc_sched):
            if sched is not None:
                sched.close()
        self.tg_sched = None
        self.dc_sched = None
        for adapter in (self.tg, self.dc):
            if adapter is not None:
                try:
                    adapter.close()
                except Exception:  # noqa: BLE001
                    pass
        self.tg = None
        self.dc = None
        self._built = False
        self._enabled = {"telegram": False, "discord": False}
        self._connect_errors = {"telegram": None, "discord": None}
        self._connect_warnings = {"telegram": [], "discord": []}

    def _ensure_platforms(self, rebuild: bool = False) -> None:
        if self._built and not rebuild:
            return
        if self._built:
            self._close_adapters()
        self._last_sides = None
        self._connect_errors = {"telegram": None, "discord": None}
        self._connect_warnings = {"telegram": [], "discord": []}

        tg_has_bots = bool(self.config.telegram_bots)
        dc_has_bots = bool(self.config.discord_bots)
        tg_enabled = bool(tg_has_bots and self.config.telegram_chat_id.strip())
        dc_enabled = bool(dc_has_bots and self.config.discord_channel_id.strip())
        self._enabled = {"telegram": tg_enabled, "discord": dc_enabled}
        self.tg = TelegramPlatform(
            [{"username": b.username, "token": b.token, "label": b.label} for b in self.config.telegram_bots]
        ) if tg_has_bots else None
        self.dc = DiscordPlatform(
            [{"username": b.username, "token": b.token, "label": b.label} for b in self.config.discord_bots]
        ) if dc_has_bots else None

        if self.tg is not None:
            self.tg.set_enabled(tg_has_bots)
            if tg_has_bots:
                try:
                    descriptors = self.tg.connect()
                    self.tg_sched = AdaptiveScheduler(
                        "telegram",
                        descriptors,
                        window_seconds=TELEGRAM_WINDOW_SECONDS,
                        max_messages=TELEGRAM_MAX_MESSAGES,
                        min_interval=TELEGRAM_MIN_INTERVAL,
                    )
                    self._connect_warnings["telegram"] = list(self.tg.connect_warnings)
                except Exception as exc:  # noqa: BLE001
                    self._connect_errors["telegram"] = str(exc)
                    self.tg_sched = None
                    try:
                        self.tg.close()
                    except Exception:  # noqa: BLE001
                        pass
        if self.dc is not None:
            self.dc.set_enabled(dc_enabled)
            if dc_enabled:
                try:
                    descriptors = self.dc.connect()
                    self.dc_sched = AdaptiveScheduler(
                        "discord",
                        descriptors,
                        window_seconds=DISCORD_WINDOW_SECONDS,
                        max_messages=DISCORD_MAX_MESSAGES,
                        min_interval=DISCORD_MIN_INTERVAL,
                        shared_limits=True,
                    )
                    self._connect_warnings["discord"] = list(self.dc.connect_warnings)
                except Exception as exc:  # noqa: BLE001
                    self._connect_errors["discord"] = str(exc)
                    self.dc_sched = None
                    try:
                        self.dc.close()
                    except Exception:  # noqa: BLE001
                        pass
        self._built = True
        self._emit_runtime()

    def connection_state(self) -> dict[str, Any]:
        return {
            "telegram": {
                "enabled": self._enabled.get("telegram", False),
                "connected": self._ready("telegram"),
                "error": self._connect_errors.get("telegram"),
                "warnings": list(self._connect_warnings.get("telegram", [])),
                "bots": len([w for w in (self.tg.workers if self.tg else []) if getattr(w, "valid", False)]),
            },
            "discord": {
                "enabled": self._enabled.get("discord", False),
                "connected": self._ready("discord"),
                "error": self._connect_errors.get("discord"),
                "warnings": list(self._connect_warnings.get("discord", [])),
                "bots": len([w for w in (self.dc.workers if self.dc else []) if getattr(w, "valid", False)]),
            },
            "platforms": self._platform_views(),
        }

    def reconnect(self) -> dict[str, Any]:
        with self._op_lock:
            self._ensure_platforms(rebuild=True)
            self._emit_runtime()
            return self.connection_state()

    def test_connections(self) -> dict[str, Any]:
        with self._op_lock:
            if not self._built:
                self._ensure_platforms()
            result: dict[str, Any] = {"telegram": {}, "discord": {}}
            if self._enabled.get("telegram") and self._ready("telegram"):
                tg_info: dict[str, Any] = {
                    "connected": True,
                    "warnings": list(self._connect_warnings.get("telegram", [])),
                }
                try:
                    tg_info["chat"] = self.tg.verify_chat(self.config.telegram_chat_id)
                except Exception as exc:  # noqa: BLE001
                    tg_info["chat_error"] = str(exc)
                result["telegram"] = tg_info
            else:
                result["telegram"] = {
                    "connected": False,
                    "error": self._connect_errors.get("telegram") or "Telegram is not configured.",
                    "warnings": list(self._connect_warnings.get("telegram", [])),
                }
            if self._enabled.get("discord") and self._ready("discord"):
                dc_info: dict[str, Any] = {
                    "connected": True,
                    "warnings": list(self._connect_warnings.get("discord", [])),
                }
                try:
                    dc_info["channel"] = self.dc.verify_channel(self.config.discord_channel_id)
                except Exception as exc:  # noqa: BLE001
                    dc_info["channel_error"] = str(exc)
                result["discord"] = dc_info
            else:
                result["discord"] = {
                    "connected": False,
                    "error": self._connect_errors.get("discord") or "Discord is not configured.",
                    "warnings": list(self._connect_warnings.get("discord", [])),
                }
            return result

    def discover_telegram_chats(self) -> list[dict[str, Any]]:
        with self._op_lock:
            if not self._built:
                self._ensure_platforms()
            if self.tg is None:
                raise EngineError("Add at least one Telegram bot in Settings first.")
            if not self.tg.connected:
                raise EngineError(self._connect_errors.get("telegram") or "Telegram is not connected.")
            return self.tg.discover_chats()

    # ------------------------------------------------------------------ configuration helpers
    def _require_crypto(self) -> VaultCrypto:
        try:
            crypto = self.config.crypto()
        except ConfigError as exc:
            raise EngineError(str(exc)) from exc
        if crypto is None:
            raise EngineError("Set and lock an encryption key in Settings first.")
        return crypto

    def _payload_limit(self, tg_ready: bool, dc_ready: bool) -> int:
        if dc_ready:
            try:
                info = self.dc.verify_channel(self.config.discord_channel_id)
            except Exception as exc:  # noqa: BLE001
                raise EngineError(f"Could not verify the Discord channel: {exc}") from exc
            dc_limit = int(info.get("filesize_limit") or 0)
            if dc_limit <= ENC_OVERHEAD + 65_536:
                raise EngineError("Discord reports an unusably small upload limit for this channel.")
            if dc_limit >= TARGET_PACKET_SIZE:
                return TARGET_PACKET_SIZE
            return min(DISCORD_FREE_PACKET_SIZE, dc_limit)
        return TARGET_PACKET_SIZE

    # ------------------------------------------------------------------ local preparation
    def _zip_folder(
        self,
        folder: Path,
        dest_zip: Path,
        progress: Callable[[int, int], None] | None = None,
    ) -> None:
        total_bytes = 0
        for root, dirs, files in os.walk(folder, followlinks=False):
            root_path = Path(root)
            dirs[:] = sorted(d for d in dirs if not (root_path / d).is_symlink())
            for fname in files:
                full = root_path / fname
                try:
                    if full.is_symlink():
                        continue
                    total_bytes += full.stat().st_size
                except OSError:
                    continue
        total_work = max(1, total_bytes)
        done_bytes = 0
        reported_bytes = 0
        report_every = 8 * 1024 * 1024
        if progress is not None:
            progress(0, total_work)
        with zipfile.ZipFile(dest_zip, "w", zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=1) as zf:
            base = folder
            for root, dirs, files in os.walk(base, followlinks=False):
                root_path = Path(root)
                dirs[:] = sorted(
                    d for d in dirs if not (root_path / d).is_symlink()
                )
                rel_root = os.path.relpath(root, base)
                if rel_root == ".":
                    rel_root = ""
                for d in dirs:
                    arc = f"{rel_root}/{d}".replace("\\", "/").strip("/")
                    zf.writestr(arc + "/", b"")
                for fname in sorted(files):
                    full = root_path / fname
                    if full.is_symlink():
                        continue
                    arc = f"{rel_root}/{fname}".replace("\\", "/").lstrip("/")
                    try:
                        info = zipfile.ZipInfo.from_file(full, arcname=arc)
                        info.compress_type = (
                            zipfile.ZIP_DEFLATED if _zip_should_compress(full) else zipfile.ZIP_STORED
                        )
                        with full.open("rb") as src, zf.open(info, "w") as dst:
                            while True:
                                chunk = src.read(4 * 1024 * 1024)
                                if not chunk:
                                    break
                                dst.write(chunk)
                                done_bytes += len(chunk)
                                if progress is not None and done_bytes - reported_bytes >= report_every:
                                    reported_bytes = done_bytes
                                    progress(min(done_bytes, total_work), total_work)
                    except OSError:
                        continue
        if progress is not None:
            progress(total_work, total_work)

    def _collect_specs(
        self,
        paths: list[Path],
        mode: str,
        workdir: Path,
        report: Callable[[str, int, int, str], None] | None = None,
    ) -> list[dict[str, Any]]:
        specs: list[dict[str, Any]] = []
        if mode == "folder":
            if len(paths) != 1:
                raise EngineError("Select exactly one folder to back up.")
            folder = paths[0]
            if not folder.exists():
                raise EngineError(f"Folder no longer exists: {folder}")
            if not folder.is_dir():
                raise EngineError(f"Not a folder: {folder}")
            zip_path = workdir / "folder.zip"

            def on_zip(done: int, total: int) -> None:
                if report is not None:
                    report("packing", done, total, "Packing folder into ZIP")

            try:
                self._zip_folder(folder, zip_path, progress=on_zip)
            except OSError as exc:
                raise EngineError(f"Could not zip the folder: {exc}") from exc
            display = f"{folder.name}.zip"
            specs.append(
                {
                    "display_name": display,
                    "kind": "folder",
                    "base_source": folder.name,
                    "ext": "zip",
                    "source_path": zip_path,
                    "source_size": zip_path.stat().st_size,
                }
            )
            return specs

        if not paths:
            raise EngineError("Select at least one file to back up.")
        for path in paths:
            if not path.exists():
                raise EngineError(f"File no longer exists: {path}")
            if not path.is_file():
                raise EngineError(f"Not a file: {path}")
            suffix = path.suffix
            ext = sanitize_ext(suffix.lstrip(".")) if suffix else "bin"
            base_source = path.stem if suffix else path.name
            specs.append(
                {
                    "display_name": path.name,
                    "kind": "file",
                    "base_source": base_source,
                    "ext": ext,
                    "source_path": path,
                    "source_size": path.stat().st_size,
                }
            )
        return specs

    @staticmethod
    def _encrypt_worker_count() -> int:
        return min(2, max(1, os.cpu_count() or 1))

    def _prepare_bundle(
        self,
        crypto: VaultCrypto,
        paths: list[Path],
        mode: str,
        limit: int,
        workdir: Path,
        report: Callable[[str, int, int, str], None] | None = None,
        abort: threading.Event | None = None,
    ) -> _PreparedBundle:
        plain_limit = limit - ENC_OVERHEAD
        if plain_limit <= 0:
            raise EngineError("Packet size limit is too small.")
        specs = self._collect_specs(paths, mode, workdir, report=report)
        used_ids: set[str] = set()
        entities: dict[str, EntityInfo] = {}
        jobs: list[UploadJob] = []
        plans: list[tuple[dict[str, Any], str, EntityInfo, Path]] = []
        total_packets = 0
        encrypt_total = sum(max(1, int(spec["source_size"])) for spec in specs)
        encrypt_done = 0

        def on_encrypt(done: int, total: int) -> None:
            if report is not None:
                report("encrypt", done, total, "Encrypting packets locally")

        def cancel_requested() -> bool:
            return self._cancel.is_set() or (abort is not None and abort.is_set())

        for spec in specs:
            ext = str(spec["ext"])
            base_source = str(spec["base_source"])
            suffix = 2
            while True:
                base = sanitize_base(base_source if suffix == 2 else f"{base_source}-{suffix}", MAX_PACKET_BASE_LENGTH)
                entity_id = f"{base}.{ext}"
                if entity_id not in used_ids:
                    break
                suffix += 1
                if suffix > 999:
                    raise EngineError("Too many files with the same name in one backup.")
            used_ids.add(entity_id)

            source_size = int(spec["source_size"])
            total = max(1, math.ceil(source_size / plain_limit)) if source_size else 1
            info = EntityInfo(
                entity_id=entity_id,
                base=base,
                ext=ext,
                keyname=crypto.key_name,
                display_name=str(spec["display_name"]),
                kind=str(spec["kind"]),
                total_parts=total,
                original_size=source_size,
                part_size=limit,
                key_fingerprint=crypto.fingerprint,
            )
            entities[entity_id] = info
            entity_dir = workdir / f"e{len(entities):04d}"
            entity_dir.mkdir(parents=True, exist_ok=True)
            plans.append((spec, base, info, entity_dir))
            total_packets += total

        def iter_chunks():
            for spec, base, info, entity_dir in plans:
                try:
                    with spec["source_path"].open("rb") as handle:
                        for part in range(1, info.total_parts + 1):
                            if cancel_requested():
                                raise OperationCancelled("Backup cancelled.")
                            yield base, info, entity_dir, part, handle.read(plain_limit)
                except OSError as exc:
                    raise EngineError(f"Could not prepare {info.display_name}: {exc}") from exc

        def encrypt_packet(base: str, info: EntityInfo, entity_dir: Path, part: int, chunk: bytes) -> UploadJob:
            if cancel_requested():
                raise OperationCancelled("Backup cancelled.")
            blob = crypto.encrypt_bytes(chunk)
            if cancel_requested():
                raise OperationCancelled("Backup cancelled.")
            fname = make_packet_name(
                base, info.ext, part, info.total_parts, crypto.key_name, len(blob), ENCRYPTION_METHOD
            )
            out_path = entity_dir / fname
            out_path.write_bytes(blob)
            caption = build_caption(
                base=base,
                ext=info.ext,
                keyname=crypto.key_name,
                part=part,
                total=info.total_parts,
                method=ENCRYPTION_METHOD,
                size=len(blob),
                display_name=info.display_name,
                kind=info.kind,
                source_size=info.original_size,
                fingerprint=crypto.fingerprint,
            )
            return UploadJob(
                name=fname,
                caption=caption,
                path=out_path,
                label=f"{info.display_name} • part {part}/{info.total_parts}",
            )

        on_encrypt(0, encrypt_total)
        workers = max(1, min(self._encrypt_worker_count(), total_packets))
        max_pending = workers + 1
        pending: deque[tuple[Future[UploadJob], int, str]] = deque()
        executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="orbitvault-encrypt")

        def drain_one() -> None:
            nonlocal encrypt_done
            future, delta, display = pending.popleft()
            try:
                job = future.result()
            except OSError as exc:
                raise EngineError(f"Could not prepare {display}: {exc}") from exc
            jobs.append(job)
            encrypt_done = min(encrypt_total, encrypt_done + delta)
            on_encrypt(encrypt_done, encrypt_total)

        try:
            for base, info, entity_dir, part, chunk in iter_chunks():
                delta = len(chunk) if info.original_size else 1
                pending.append(
                    (
                        executor.submit(encrypt_packet, base, info, entity_dir, part, chunk),
                        delta,
                        info.display_name,
                    )
                )
                if len(pending) >= max_pending:
                    drain_one()
            while pending:
                drain_one()
        finally:
            for future, _delta, _display in pending:
                future.cancel()
            executor.shutdown(wait=True, cancel_futures=True)
        return _PreparedBundle(entities=entities, jobs=jobs)

    # ------------------------------------------------------------------ manifest helpers
    def _manifest_base(self, manifest: dict[str, Any] | None, crypto: VaultCrypto) -> tuple[dict[str, EntityInfo], dict[str, dict[str, PacketRef]], int]:
        entities: dict[str, EntityInfo] = {}
        packets: dict[str, dict[str, PacketRef]] = {}
        if not isinstance(manifest, dict):
            return entities, packets, 0
        if manifest.get("keyname") != crypto.key_name or manifest.get("fingerprint") != crypto.fingerprint:
            return entities, packets, 0
        try:
            revision = int(manifest.get("revision") or 0)
        except (TypeError, ValueError):
            revision = 0
        try:
            for raw in manifest.get("entities", []) or []:
                if isinstance(raw, dict):
                    info = EntityInfo.from_manifest(raw, crypto.fingerprint)
                    if info.keyname == crypto.key_name:
                        entities[info.entity_id] = info
                        packets.setdefault(info.entity_id, {})
            for raw in manifest.get("packets", []) or []:
                if isinstance(raw, dict):
                    ref = PacketRef.from_manifest(raw)
                    if ref.keyname == crypto.key_name and ref.fingerprint == crypto.fingerprint:
                        if ref.entity_id in entities and ref.total == entities[ref.entity_id].total_parts:
                            packets.setdefault(ref.entity_id, {})[ref.name] = ref
        except Exception:  # noqa: BLE001
            return {}, {}, 0
        return entities, packets, revision

    def _build_manifest_payload(
        self,
        crypto: VaultCrypto,
        revision: int,
        entities: dict[str, EntityInfo],
        packets: dict[str, dict[str, PacketRef]],
    ) -> dict[str, Any]:
        entity_rows = [entities[eid].to_manifest() for eid in sorted(entities)]
        packet_rows: list[dict[str, Any]] = []
        for eid in sorted(entities):
            refs = packets.get(eid, {})
            for name in sorted(refs, key=lambda n: (refs[n].part, refs[n].total, n)):
                ref = refs[name]
                if ref.entity_id == eid and ref.keyname == crypto.key_name and ref.fingerprint == crypto.fingerprint:
                    packet_rows.append(ref.to_manifest())
        return {
            "version": 1,
            "keyname": crypto.key_name,
            "fingerprint": crypto.fingerprint,
            "revision": revision,
            "entities": entity_rows,
            "packets": packet_rows,
        }

    def _tg_base_for_write(self, crypto: VaultCrypto) -> tuple[dict[str, Any] | None, int | None]:
        state = load_state(self.data_dir)
        tg_state = state.get("tg", {})
        chat_id = self.config.telegram_chat_id
        prev_id = tg_state.get("manifest_message_id")
        manifest = tg_state.get("manifest")
        if tg_state.get("chat_id") != chat_id:
            manifest = None
            prev_id = None
        if (
            isinstance(manifest, dict)
            and manifest.get("keyname") == crypto.key_name
            and manifest.get("fingerprint") == crypto.fingerprint
        ):
            return manifest, prev_id
        side = self._scan_tg_side(crypto, emit=False, stage="backup")
        if side.ok and side.manifest_loaded and isinstance(side.manifest, dict):
            state["tg"].update(
                {
                    "manifest": side.manifest,
                    "manifest_message_id": side.manifest_message_id,
                    "chat_id": chat_id,
                    "chat_title": side.extra.get("chat_title", ""),
                }
            )
            save_state(self.data_dir, state)
            return side.manifest, side.manifest_message_id
        if side.manifest_message_id is not None:
            prev_id = side.manifest_message_id
        return None, prev_id

    # ------------------------------------------------------------------ platform scanning
    def _side_for_disabled(self, platform: str, message: str) -> PlatformSide:
        return PlatformSide(platform=platform, ok=True, available=False, detail=message, warning=None)

    def _side_for_connect_error(self, platform: str, message: str) -> PlatformSide:
        return PlatformSide(platform=platform, ok=False, available=False, warning=message, detail=f"{platform.title()} unavailable")

    def _scan_tg_side(self, crypto: VaultCrypto, emit: bool, stage: str) -> PlatformSide:
        if not self._ready("telegram"):
            if self._enabled.get("telegram"):
                return self._side_for_connect_error(
                    "telegram", self._connect_errors.get("telegram") or "Telegram is not connected."
                )
            return self._side_for_disabled("telegram", "Telegram is not configured.")
        if emit:
            self._progress(stage, "telegram", mode="indeterminate", message="Reading Telegram vault index…", active=True)
        try:
            side = self.tg.scan(self.config.telegram_chat_id, crypto.key_name, crypto.fingerprint)
        except Exception as exc:  # noqa: BLE001
            side = PlatformSide(platform="telegram", ok=False, warning=str(exc), detail="Telegram scan failed")
        return side

    def _scan_dc_side(self, crypto: VaultCrypto, emit: bool, stage: str) -> PlatformSide:
        if not self._ready("discord"):
            if self._enabled.get("discord"):
                return self._side_for_connect_error(
                    "discord", self._connect_errors.get("discord") or "Discord is not connected."
                )
            return self._side_for_disabled("discord", "Discord is not configured.")
        if emit:
            self._progress(stage, "discord", mode="indeterminate", message="Scanning Discord channel history…", active=True)
        try:
            side = self.dc.scan(self.config.discord_channel_id, crypto.key_name, crypto.fingerprint)
        except Exception as exc:  # noqa: BLE001
            side = PlatformSide(platform="discord", ok=False, warning=str(exc), detail="Discord scan failed")
        return side

    def _persist_scan_state(
        self, crypto: VaultCrypto, tg_side: PlatformSide, dc_side: PlatformSide
    ) -> dict[str, Any]:
        state = load_state(self.data_dir)
        if self._ready("telegram") and tg_side.ok:
            tg_state = state.setdefault("tg", {})
            if tg_side.manifest_loaded and isinstance(tg_side.manifest, dict):
                tg_state["manifest"] = tg_side.manifest
                tg_state["manifest_message_id"] = tg_side.manifest_message_id
            else:
                tg_state["manifest"] = None
                tg_state["manifest_message_id"] = tg_side.manifest_message_id
            tg_state["chat_id"] = self.config.telegram_chat_id
            if tg_side.extra.get("chat_title"):
                tg_state["chat_title"] = tg_side.extra.get("chat_title")
        if self._ready("discord") and dc_side.ok:
            dc_state = state.setdefault("dc", {})
            dc_state["channel_id"] = self.config.discord_channel_id
            dc_state["channel_name"] = dc_side.extra.get("channel_name", "")
            dc_state["guild_name"] = dc_side.extra.get("guild_name", "")
        state["key_fingerprint"] = crypto.fingerprint
        save_state(self.data_dir, state)
        return state

    def _scan_core(
        self, crypto: VaultCrypto, emit: bool, stage: str = "scan"
    ) -> tuple[dict[str, PlatformSide], list[Any], dict[str, Any]]:
        sides: dict[str, PlatformSide] = {}
        threads: dict[str, threading.Thread] = {}

        def run_tg() -> None:
            sides["telegram"] = self._scan_tg_side(crypto, emit, stage)

        def run_dc() -> None:
            sides["discord"] = self._scan_dc_side(crypto, emit, stage)

        if not self._ready("telegram"):
            run_tg()
        else:
            t = threading.Thread(target=run_tg, name="orbitvault-scan-tg", daemon=True)
            threads["telegram"] = t
            t.start()
        if not self._ready("discord"):
            run_dc()
        else:
            t = threading.Thread(target=run_dc, name="orbitvault-scan-dc", daemon=True)
            threads["discord"] = t
            t.start()
        for t in threads.values():
            t.join()
        tg_side = sides["telegram"]
        dc_side = sides["discord"]
        if not self._ready("telegram"):
            tg_side = self._side_for_disabled("telegram", "Telegram is not configured.") if not self._enabled.get("telegram") else self._side_for_connect_error("telegram", self._connect_errors.get("telegram") or "Telegram is not connected.")
        if not self._ready("discord"):
            dc_side = self._side_for_disabled("discord", "Discord is not configured.") if not self._enabled.get("discord") else self._side_for_connect_error("discord", self._connect_errors.get("discord") or "Discord is not connected.")
        gallery, report = build_gallery(tg_side, dc_side)
        if emit:
            for platform in ("telegram", "discord"):
                side = tg_side if platform == "telegram" else dc_side
                if not self._enabled.get(platform):
                    continue
                self._progress(
                    stage,
                    platform,
                    mode="idle",
                    done=0,
                    total=0,
                    message=side.warning or side.detail,
                    active=False,
                )
        return {"telegram": tg_side, "discord": dc_side}, gallery, report

    def scan(self) -> dict[str, Any]:
        with self._op_lock:
            self._cancel.clear()
            self._ensure_platforms()
            crypto = self._require_crypto()
            sides, gallery, report = self._scan_core(crypto, emit=True, stage="scan")
            if self._cancel.is_set():
                self._fail_progress("scan", "Scan cancelled.")
                raise OperationCancelled("Scan cancelled.")
            self._last_sides = sides
            self._persist_scan_state(crypto, sides["telegram"], sides["discord"])
            return {
                "gallery": [g.to_view() for g in gallery],
                "report": report,
            }

    # ------------------------------------------------------------------ uploads
    def _run_platform_upload(
        self,
        platform: str,
        jobs: list[UploadJob],
        crypto: VaultCrypto,
        abort: threading.Event,
        stage: str,
        verb: str,
        shared_errors: list[tuple[str, Exception]],
        *,
        total: int | None = None,
        existing: dict[str, PacketRef] | None = None,
        sink: dict[str, PacketRef] | None = None,
        error_sink: dict[str, str] | None = None,
    ) -> dict[str, PacketRef]:
        adapter = self._adapter(platform)
        scheduler = self.tg_sched if platform == "telegram" else self.dc_sched
        channel_id = self._channel_id(platform)
        assert adapter is not None and scheduler is not None
        total = int(total if total is not None else len(jobs))
        results: dict[str, PacketRef] = dict(existing or {})
        lock = threading.Lock()
        work: "queue.Queue[tuple[UploadJob, int]]" = queue.Queue()
        for job in jobs:
            work.put((job, 0))

        stop = threading.Event()
        self._register_abort(stop)

        def fail(message: str) -> None:
            with lock:
                shared_errors.append((platform, EngineError(message)))
                if error_sink is not None:
                    error_sink[platform] = message
            stop.set()

        def worker() -> None:
            while True:
                if stop.is_set() or abort.is_set() or self._cancel.is_set():
                    return
                try:
                    job, attempts = work.get_nowait()
                except queue.Empty:
                    return
                try:
                    bot_id, _ = scheduler.acquire(stop)
                except AcquireCancelled:
                    return
                except SchedulerExhausted as exc:
                    fail(f"{platform.title()}: {exc}")
                    return
                if stop.is_set() or abort.is_set() or self._cancel.is_set():
                    scheduler.release(bot_id)
                    return
                try:
                    started = time.monotonic()
                    try:
                        ref = adapter.upload_packet(
                            channel_id, bot_id, job, job.name, job.caption, crypto.key_name, crypto.fingerprint
                        )
                    except UploadRejected as exc:
                        scheduler.record_failure(bot_id, str(exc), cooldown=5.0)
                        fail(f"{platform.title()} rejected an upload: {exc}")
                        return
                    except PlatformError as exc:
                        if isinstance(exc, RateLimited):
                            scheduler.record_rate_limit(bot_id, exc.retry_after or 1.0)
                            max_attempts = 60
                        elif exc.hard:
                            scheduler.record_failure(bot_id, str(exc), hard=True)
                            max_attempts = 10
                        else:
                            scheduler.record_failure(bot_id, str(exc), cooldown=exc.retry_after or 0.0)
                            max_attempts = 10
                        if attempts + 1 >= max_attempts:
                            fail(f"{platform.title()} upload failed after retries: {exc}")
                            return
                        work.put((job, attempts + 1))
                        self._emit_runtime()
                        continue
                    except Exception as exc:  # noqa: BLE001
                        fail(f"{platform.title()} upload failed: {exc}")
                        return
                    latency = time.monotonic() - started
                    scheduler.record_success(bot_id, latency)
                    with lock:
                        results[job.name] = ref
                        if sink is not None:
                            sink[job.name] = ref
                        done = len(results)
                        self._emit(
                            {
                                "type": "progress",
                                "stage": stage,
                                "platform": platform,
                                "mode": "determinate",
                                "done": done,
                                "total": total,
                                "percent": done * 100 // total if total else 0,
                                "phase": "upload",
                                "unit": "packets",
                                "message": f"{verb} encrypted packets",
                                "active": done < total,
                            }
                        )
                    self._emit_runtime()
                finally:
                    scheduler.release(bot_id)

        worker_count = max(1, len(scheduler.bots))
        threads = [
            threading.Thread(target=worker, name=f"orbitvault-{platform}-up-{i}", daemon=True)
            for i in range(worker_count)
        ]
        try:
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            self._unregister_abort(stop)
        return results

    def _run_uploads(
        self,
        targets: dict[str, list[UploadJob]],
        crypto: VaultCrypto,
        abort: threading.Event,
        stage: str,
        verb: str,
        *,
        existing: dict[str, dict[str, PacketRef]] | None = None,
        totals: dict[str, int] | None = None,
        collect: dict[str, dict[str, PacketRef]] | None = None,
        error_sink: dict[str, str] | None = None,
    ) -> dict[str, dict[str, PacketRef]]:
        shared_errors: list[tuple[str, Exception]] = []
        results: dict[str, dict[str, PacketRef]] = {}
        threads: list[threading.Thread] = []
        existing = existing or {}
        totals = totals or {}
        for platform, jobs in targets.items():
            seed = dict(existing.get(platform, {}))
            total = int(totals.get(platform) or len(jobs))
            if collect is not None:
                destination = collect.setdefault(platform, {})
                destination.update(seed)
                sink: dict[str, PacketRef] | None = destination
            else:
                destination = seed
                sink = None
            results[platform] = destination
            pending = [job for job in jobs if job.name not in seed]
            done_now = len(destination)
            self._progress(
                stage,
                platform,
                mode="determinate",
                done=done_now,
                total=total,
                message=f"{verb} encrypted packets",
                active=bool(pending),
                phase="upload",
                unit="packets",
            )
            if not pending:
                continue

            def runner(
                p: str = platform,
                j: list[UploadJob] = pending,
                t: int = total,
                s: dict[str, PacketRef] = seed,
                out: dict[str, PacketRef] | None = sink,
            ) -> None:
                try:
                    if out is not None:
                        self._run_platform_upload(
                            p, j, crypto, abort, stage, verb, shared_errors,
                            total=t, existing=s, sink=out, error_sink=error_sink,
                        )
                    else:
                        results[p] = self._run_platform_upload(
                            p, j, crypto, abort, stage, verb, shared_errors,
                            total=t, existing=s, error_sink=error_sink,
                        )
                except Exception as exc:  # noqa: BLE001
                    shared_errors.append((p, exc))
                    if error_sink is not None:
                        error_sink.setdefault(p, str(exc))

            t = threading.Thread(target=runner, name=f"orbitvault-{platform}-runner", daemon=True)
            threads.append(t)
            t.start()
        for t in threads:
            t.join()
        if self._cancel.is_set():
            raise OperationCancelled(f"{stage.capitalize()} cancelled.")
        if shared_errors:
            raise shared_errors[0][1]
        if abort.is_set():
            raise EngineError(f"{stage.capitalize()} aborted.")
        for platform, jobs in targets.items():
            got = len(results.get(platform, {}))
            if got != len(jobs):
                message = (
                    f"{platform.title()} uploaded {got} of {len(jobs)} packets. The backup was not completed."
                )
                if error_sink is not None and platform not in error_sink:
                    error_sink[platform] = message
                raise EngineError(message)
        return results

    def _upload_backup_state_locked(
        self,
        state: _BackupResume,
        crypto: VaultCrypto,
        abort: threading.Event,
        stage: str,
        verb: str,
    ) -> dict[str, dict[str, PacketRef]]:
        targets = {platform: list(state.jobs) for platform in state.platforms}
        existing = {platform: dict(state.results.get(platform, {})) for platform in state.platforms}
        totals = {platform: len(state.jobs) for platform in state.platforms}
        return self._run_uploads(
            targets,
            crypto,
            abort,
            stage,
            verb,
            existing=existing,
            totals=totals,
            collect=state.results,
            error_sink=state.errors,
        )

    # ------------------------------------------------------------------ backup
    def backup(self, paths: list[str | Path], mode: str = "file") -> dict[str, Any]:
        path_objs = [Path(p) for p in paths]
        if mode not in ("file", "folder"):
            raise EngineError("Unknown backup mode.")
        with self._op_lock:
            self._cancel.clear()
            self._ensure_platforms()
            crypto = self._require_crypto()
            tg_ok = self._ready("telegram")
            dc_ok = self._ready("discord")
            if not tg_ok and not dc_ok:
                details = []
                for platform in ("telegram", "discord"):
                    if self._enabled.get(platform):
                        details.append(f"{platform.title()}: {self._connect_errors.get(platform) or 'not connected'}")
                raise EngineError(
                    "No storage platform is ready. Check Settings and test your connections."
                    + ((" " + " | ".join(details)) if details else "")
                )
            self._discard_resume_locked()
            self._fail_progress("backup", "")
            stage = "backup"
            workdir = self._resume_root() / f"backup-{uuid.uuid4().hex[:10]}"
            lease = TempLease(workdir)
            abort = threading.Event()
            self._register_abort(abort)
            warnings: list[str] = []
            state: _BackupResume | None = None
            try:
                lease.acquire()
                limit = self._payload_limit(tg_ok, dc_ok)
                if dc_ok and limit < TARGET_PACKET_SIZE:
                    warnings.append(
                        f"Discord's upload limit in this server is below 20 MB, so packets are {limit:,} bytes "
                        "each (still fully encrypted, just split into more parts)."
                    )
                enabled_platforms = [
                    platform for platform, enabled in (("telegram", tg_ok), ("discord", dc_ok)) if enabled
                ]

                def local_report(phase: str, done: int, total: int, message: str) -> None:
                    unit = "bytes" if phase in ("packing", "encrypt") else "steps"
                    for platform in enabled_platforms:
                        self._progress(
                            stage, platform, mode="determinate", done=done, total=total,
                            message=message, active=True, phase=phase, unit=unit,
                        )

                bundle = self._prepare_bundle(
                    crypto, path_objs, mode, limit, workdir, report=local_report, abort=abort
                )

                tg_base: dict[str, Any] | None = None
                tg_prev_id: int | None = None
                if tg_ok:
                    tg_base, tg_prev_id = self._tg_base_for_write(crypto)

                state = _BackupResume(
                    workdir=workdir,
                    lease=lease,
                    entities=bundle.entities,
                    jobs=bundle.jobs,
                    platforms=enabled_platforms,
                    results={platform: {} for platform in enabled_platforms},
                    errors={},
                    limit=limit,
                    warnings=warnings,
                    tg_base=tg_base,
                    tg_prev_id=tg_prev_id,
                    key_name=crypto.key_name,
                    key_fingerprint=crypto.fingerprint,
                )
                self._save_resume_checkpoint_locked(state)
                self._upload_backup_state_locked(state, crypto, abort, stage, "Uploading")
                if self._cancel.is_set():
                    raise OperationCancelled("Backup cancelled.")
                return self._finalize_backup_locked(state, crypto, stage, resumed=False)
            except OperationCancelled:
                if state is not None:
                    self._discard_resume_state_locked(state)
                else:
                    lease.release()
                    shutil.rmtree(workdir, ignore_errors=True)
                self._fail_progress(stage, "Backup cancelled. Incomplete Discord copies may remain as unlisted packets.")
                raise
            except PlatformError as exc:
                if state is not None:
                    details = self._park_resume_locked(state, str(exc), stage)
                    raise EngineError(f"Backup failed: {exc}", details=details) from exc
                lease.release()
                shutil.rmtree(workdir, ignore_errors=True)
                self._fail_progress(stage, f"Backup failed: {exc}")
                raise EngineError(f"Backup failed: {exc}") from exc
            except EngineError as exc:
                if state is not None:
                    details = self._park_resume_locked(state, str(exc), stage)
                    if not exc.details:
                        exc.details = details
                    raise
                lease.release()
                shutil.rmtree(workdir, ignore_errors=True)
                self._fail_progress(stage, str(exc))
                raise
            except Exception as exc:  # noqa: BLE001
                if state is not None:
                    details = self._park_resume_locked(state, str(exc), stage)
                    raise EngineError(f"Backup failed: {exc}", details=details) from exc
                lease.release()
                shutil.rmtree(workdir, ignore_errors=True)
                self._fail_progress(stage, f"Backup failed: {exc}")
                raise EngineError(f"Backup failed: {exc}") from exc
            finally:
                self._unregister_abort(abort)

    def _finalize_backup_locked(
        self,
        state: _BackupResume,
        crypto: VaultCrypto,
        stage: str,
        *,
        resumed: bool,
    ) -> dict[str, Any]:
        results = state.results
        total = len(state.jobs)
        revision = int(load_state(self.data_dir).get("revision") or 0)
        if "telegram" in state.platforms:
            if self.tg is None:
                raise EngineError("Telegram is not available for the final index step.")

            def index_progress(done: int, steps: int, message: str) -> None:
                self._progress(
                    stage, "telegram", mode="determinate", done=done, total=steps,
                    message=message, active=done < steps, phase="index", unit="steps",
                )

            tg_refs = [results["telegram"][job.name] for job in state.jobs]
            new_manifest, revision = self._manifest_after_backup(
                state.tg_base, crypto, state.entities, tg_refs
            )
            caption = (
                f"OrbitVault vault index ? key \"{crypto.key_name}\" ? revision {revision}. "
                "Keep this message pinned; OrbitVault robots update it automatically."
            )
            pub = self.tg.upload_manifest(
                self.config.telegram_chat_id,
                new_manifest,
                manifest_filename(crypto.key_name, crypto.fingerprint),
                caption,
                state.tg_prev_id,
                progress=index_progress,
            )
            state_doc = load_state(self.data_dir)
            state_doc["tg"].update(
                {
                    "manifest": new_manifest,
                    "manifest_message_id": pub["message_id"],
                    "chat_id": self.config.telegram_chat_id,
                    "chat_title": state_doc["tg"].get("chat_title") or "",
                }
            )
            self._progress(
                stage, "telegram", mode="determinate", done=total, total=total,
                message=f"Backed up {total} encrypted packets", active=False,
                phase="complete", unit="packets",
            )
        else:
            state_doc = load_state(self.data_dir)
        if "discord" in state.platforms:
            self._progress(
                stage, "discord", mode="determinate", done=total, total=total,
                message=f"Backed up {total} encrypted packets", active=False,
                phase="complete", unit="packets",
            )
        state_doc["revision"] = revision
        state_doc["last_packet_limit"] = state.limit
        state_doc["key_fingerprint"] = crypto.fingerprint
        if "discord" in state.platforms:
            state_doc.setdefault("dc", {}).update(
                {"channel_id": self.config.discord_channel_id}
            )
        save_state(self.data_dir, state_doc)
        self._last_sides = None
        self._discard_resume_locked(state)
        return {
            "ok": True,
            "resumed": resumed,
            "entities": [state.entities[eid].to_manifest() for eid in sorted(state.entities)],
            "packet_count": total,
            "packet_size_limit": state.limit,
            "platforms": {
                "telegram": "telegram" in state.platforms,
                "discord": "discord" in state.platforms,
            },
            "revision": revision,
            "warnings": list(state.warnings),
        }

    def get_resume_info(self) -> dict[str, Any] | None:
        with self._op_lock:
            state = self._resume
            if state is None:
                return None
            try:
                crypto = self.config.crypto()
            except ConfigError:
                crypto = None
            if (
                crypto is None
                or crypto.fingerprint != state.key_fingerprint
                or crypto.key_name != state.key_name
            ):
                return None
            return self._resume_details(state)

    def discard_resume(self) -> None:
        with self._op_lock:
            self._discard_resume_locked()

    def resume_backup(self) -> dict[str, Any]:
        with self._op_lock:
            self._cancel.clear()
            self._ensure_platforms()
            crypto = self._require_crypto()
            state = self._resume
            if state is None:
                raise EngineError("There is no incomplete backup to resume.")
            if state.key_fingerprint != crypto.fingerprint or state.key_name != crypto.key_name:
                raise EngineError(
                    "The encryption key changed after this backup failed, so it cannot be resumed. Start a new backup."
                )
            if not state.workdir.is_dir():
                self._discard_resume_locked()
                raise EngineError("The saved backup files are gone, so it cannot be resumed. Start a new backup.")
            if any(not job.path.is_file() for job in state.jobs):
                self._discard_resume_locked()
                raise EngineError(
                    "The saved backup files are incomplete, so it cannot be resumed. Start a new backup."
                )
            not_ready: dict[str, str] = {}
            for platform in state.platforms:
                if not self._enabled.get(platform):
                    not_ready[platform] = "Not configured. Re-add it in Settings."
                elif not self._ready(platform):
                    not_ready[platform] = (
                        self._connect_errors.get(platform)
                        or "Not connected. Check Settings and test the connection."
                    )
            if not_ready:
                message = "Cannot resume yet. " + " | ".join(
                    f"{platform.title()}: {error}" for platform, error in not_ready.items()
                )
                raise EngineError(message, details=self._resume_details(state))
            self._fail_progress("backup", "")
            stage = "backup"
            state.errors.clear()
            abort = threading.Event()
            self._register_abort(abort)
            try:
                try:
                    self._save_resume_checkpoint_locked(state)
                except Exception:  # noqa: BLE001
                    pass
                self._upload_backup_state_locked(state, crypto, abort, stage, "Uploading")
                if self._cancel.is_set():
                    raise OperationCancelled("Resume cancelled.")
                return self._finalize_backup_locked(state, crypto, stage, resumed=True)
            except OperationCancelled as exc:
                exc.details = self._park_resume_locked(state, "", stage, cancelled=True)
                raise
            except PlatformError as exc:
                details = self._park_resume_locked(state, str(exc), stage)
                raise EngineError(f"Backup failed: {exc}", details=details) from exc
            except EngineError as exc:
                details = self._park_resume_locked(state, str(exc), stage)
                exc.details = details
                raise
            except Exception as exc:  # noqa: BLE001
                details = self._park_resume_locked(state, str(exc), stage)
                raise EngineError(f"Backup failed: {exc}", details=details) from exc
            finally:
                self._unregister_abort(abort)

    def _manifest_after_backup(
        self,
        base_manifest: dict[str, Any] | None,
        crypto: VaultCrypto,
        new_entities: dict[str, EntityInfo],
        new_refs: list[PacketRef],
    ) -> tuple[dict[str, Any], int]:
        entities, packets, rev = self._manifest_base(base_manifest, crypto)
        rev += 1
        for eid, info in new_entities.items():
            entities[eid] = info
            packets[eid] = {}
        for ref in new_refs:
            ref.fingerprint = crypto.fingerprint
            packets.setdefault(ref.entity_id, {})[ref.name] = ref
        return self._build_manifest_payload(crypto, rev, entities, packets), rev

    # ------------------------------------------------------------------ load / preview
    def _materialize_loaded(
        self, info: EntityInfo, plaintext: bytes, session_dir: Path, sources: dict[str, int]
    ) -> dict[str, Any]:
        folder_like = info.kind == "folder" or info.ext.lower() == "zip"
        if folder_like:
            display = info.display_name or f"{info.base}.zip"
            stem = display[:-4] if display.lower().endswith(".zip") else display
            folder_name = safe_fs_component(stem, "restored-folder")
            dest = session_dir / folder_name
            dest.mkdir(parents=True, exist_ok=True)
            try:
                self._extract_zip_bytes(plaintext, dest)
            except zipfile.BadZipFile as exc:
                if info.kind == "folder":
                    raise EngineError("The restored archive is not a valid ZIP file.") from exc
                shutil.rmtree(dest, ignore_errors=True)
                fname = safe_fs_component(display, "restored.zip")
                path = session_dir / fname
                path.write_bytes(plaintext)
                return {
                    "entity_id": info.entity_id,
                    "display_name": display,
                    "kind": "file",
                    "path": str(path),
                    "size": len(plaintext),
                    "session_dir": str(session_dir),
                    "sources": dict(sources),
                }
            except EngineError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise EngineError(f"Could not unpack the restored archive: {exc}") from exc
            return {
                "entity_id": info.entity_id,
                "display_name": display,
                "kind": "folder",
                "path": str(dest),
                "size": len(plaintext),
                "session_dir": str(session_dir),
                "sources": dict(sources),
            }
        display = info.display_name or f"{info.base}.{info.ext}"
        fname = safe_fs_component(display, "restored.bin")
        path = session_dir / fname
        path.write_bytes(plaintext)
        return {
            "entity_id": info.entity_id,
            "display_name": display,
            "kind": "file",
            "path": str(path),
            "size": len(plaintext),
            "session_dir": str(session_dir),
            "sources": dict(sources),
        }

    def _extract_zip_bytes(self, data: bytes, dest: Path) -> None:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for member in zf.infolist():
                raw = member.filename.replace("\\", "/")
                if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
                    raise EngineError("The archive contains an unsafe absolute path.")
                parts = [p for p in raw.split("/") if p not in ("", ".")]
                if any(p == ".." for p in parts):
                    raise EngineError("The archive contains an unsafe parent path.")
                if not parts:
                    continue
                mode = (member.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    continue
                target = dest.joinpath(*parts)
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src, target.open("wb") as out:
                    shutil.copyfileobj(src, out)

    def load_entity(self, entity_id: str) -> dict[str, Any]:
        with self._op_lock:
            self._cancel.clear()
            self._ensure_platforms()
            crypto = self._require_crypto()
            cached = self._loaded.get(entity_id)
            if cached and Path(cached["path"]).exists():
                return cached
            if self._last_sides is None:
                sides, _gallery, _report = self._scan_core(crypto, emit=True, stage="load")
                if not self._ready("telegram") or not self._ready("discord"):
                    pass
                self._last_sides = sides
                self._persist_scan_state(crypto, sides["telegram"], sides["discord"])
            tg_side = self._last_sides["telegram"]
            dc_side = self._last_sides["discord"]
            infos = merged_infos(tg_side, dc_side)
            info = infos.get(entity_id)
            if info is None:
                self._fail_progress("load", "Item not found in the current vault index.")
                raise EngineError("This item is no longer in the vault. Refresh the scan.")
            total = max(1, int(info.total_parts or 1))
            tg_map = part_map(tg_side.packets.get(entity_id), total)
            dc_map = part_map(dc_side.packets.get(entity_id), total)
            union = set(tg_map) | set(dc_map)
            if len(union) < total:
                missing = [p for p in range(1, total + 1) if p not in union]
                self._fail_progress("load", f"Missing packets: {missing}")
                raise EngineError(
                    "This item is incomplete on both platforms. Run Sync check to see what is missing."
                )

            # Spread available parts across both platforms when possible.
            assignments: dict[str, list[int]] = {"telegram": [], "discord": []}
            candidates: dict[int, list[PacketRef]] = {}
            for part in range(1, total + 1):
                options: list[tuple[str, PacketRef]] = []
                if part in tg_map:
                    options.append(("telegram", tg_map[part]))
                if part in dc_map:
                    options.append(("discord", dc_map[part]))
                options.sort(key=lambda item: (len(assignments[item[0]]), 0 if item[0] == "telegram" else 1))
                primary_platform, primary_ref = options[0]
                assignments[primary_platform].append(part)
                refs = [primary_ref] + [ref for _p, ref in options[1:]]
                candidates[part] = refs

            for platform in ("telegram", "discord"):
                assigned = len(assignments[platform])
                if not self._enabled.get(platform):
                    continue
                if assigned:
                    self._progress(
                        "load", platform, mode="determinate", done=0, total=total,
                        message=f"Loading {info.display_name}", active=True, phase="load", unit="packets",
                    )
                else:
                    self._progress(
                        "load", platform, mode="idle", done=0, total=0,
                        message="Not needed for this item", active=False,
                    )

            session_dir = temp_dir(self.data_dir) / f"load-{uuid.uuid4().hex[:12]}"
            try:
                self._acquire_lease(session_dir)
            except OSError as exc:
                self._discard_temp_dir(session_dir)
                raise EngineError(f"Could not prepare temporary storage: {exc}") from exc
            abort = threading.Event()
            self._register_abort(abort)
            lock = threading.Lock()
            results: dict[int, bytes] = {}
            sources: dict[str, int] = {"telegram": 0, "discord": 0}
            errors: list[tuple[int, str]] = []

            def load_part(part: int) -> None:
                if abort.is_set() or self._cancel.is_set():
                    return
                last_error: str | None = None
                for ref in candidates[part]:
                    adapter = self._adapter(ref.platform)
                    for attempt in range(2):
                        if abort.is_set() or self._cancel.is_set():
                            return
                        try:
                            data = adapter.download_packet(ref)
                            if len(data) != ref.size:
                                raise PlatformError(
                                    f"Downloaded size mismatch (got {len(data)}, expected {ref.size})."
                                )
                            plain = crypto.decrypt_bytes(data)
                            with lock:
                                results[part] = plain
                                sources[ref.platform] += 1
                                done = len(results)
                                snapshot = dict(sources)
                                message = (
                                    f"Loaded {done}/{total} packets "
                                    f"(Telegram {snapshot['telegram']} • Discord {snapshot['discord']})"
                                )
                                for pform in ("telegram", "discord"):
                                    if self._enabled.get(pform):
                                        self._progress(
                                            "load", pform, mode="determinate", done=done, total=total,
                                            message=message, active=done < total, phase="load", unit="packets",
                                        )
                            return
                        except RateLimited as exc:
                            last_error = str(exc)
                            if attempt == 0:
                                wait = min(float(exc.retry_after or 1.0), 30.0)
                                if abort.wait(wait):
                                    return
                                continue
                            break
                        except DecryptionError as exc:
                            last_error = str(exc)
                            break
                        except PlatformError as exc:
                            last_error = str(exc)
                            break
                        except Exception as exc:  # noqa: BLE001
                            last_error = str(exc)
                            break
                with lock:
                    errors.append((part, last_error or "Unknown error"))
                abort.set()

            try:
                with ThreadPoolExecutor(max_workers=min(6, total)) as pool:
                    list(pool.map(load_part, range(1, total + 1)))
                if self._cancel.is_set():
                    raise OperationCancelled("Load cancelled.")
                if errors or len(results) != total:
                    if errors:
                        part, message = errors[0]
                        raise EngineError(f"Could not load packet {part}/{total}: {message}")
                    raise EngineError("Not all packets could be loaded.")
                plaintext = b"".join(results[p] for p in range(1, total + 1))
                if info.original_size and len(plaintext) != info.original_size:
                    raise EngineError(
                        f"Restored data size mismatch (got {len(plaintext):,} bytes, expected {info.original_size:,}). "
                        "The backup may contain mixed or damaged parts."
                    )
                try:
                    loaded = self._materialize_loaded(info, plaintext, session_dir, sources)
                except Exception:
                    self._discard_temp_dir(session_dir)
                    raise
                self._loaded[entity_id] = loaded
                final_message = (
                    f"Loaded {info.display_name} • {total} packets "
                    f"(Telegram {sources['telegram']} • Discord {sources['discord']})"
                )
                for platform in ("telegram", "discord"):
                    if self._enabled.get(platform):
                        self._progress(
                            "load", platform, mode="determinate", done=total, total=total,
                            message=final_message, active=False, phase="complete", unit="packets",
                        )
                return loaded
            except OperationCancelled:
                self._discard_temp_dir(session_dir)
                self._fail_progress("load", "Load cancelled.")
                raise
            except EngineError as exc:
                self._discard_temp_dir(session_dir)
                self._fail_progress("load", str(exc))
                raise
            except Exception as exc:  # noqa: BLE001
                self._discard_temp_dir(session_dir)
                self._fail_progress("load", f"Load failed: {exc}")
                raise EngineError(f"Load failed: {exc}") from exc
            finally:
                self._unregister_abort(abort)

    def _clear_loaded_unlocked(self) -> None:
        dirs = {item.get("session_dir") for item in self._loaded.values() if item.get("session_dir")}
        self._loaded.clear()
        for directory in dirs:
            self._discard_temp_dir(directory)

    def clear_loaded(self) -> None:
        with self._op_lock:
            self._clear_loaded_unlocked()

    # ------------------------------------------------------------------ resync
    def resync(self) -> dict[str, Any]:
        with self._op_lock:
            self._cancel.clear()
            self._ensure_platforms()
            crypto = self._require_crypto()
            if not self._ready("telegram") or not self._ready("discord"):
                raise EngineError("Resync requires both Telegram and Discord to be configured and connected. Check Settings.")
            stage = "resync"
            self._last_sides = None
            sides, _gallery, _report = self._scan_core(crypto, emit=True, stage=stage)
            if self._cancel.is_set():
                self._fail_progress(stage, "Resync cancelled.")
                raise OperationCancelled("Resync cancelled.")
            tg_side = sides["telegram"]
            dc_side = sides["discord"]
            if not (tg_side.ok and dc_side.ok):
                notes = []
                if not tg_side.ok:
                    notes.append(f"Telegram: {tg_side.warning}")
                if not dc_side.ok:
                    notes.append(f"Discord: {dc_side.warning}")
                self._fail_progress(stage, "Both scans must succeed before resync.")
                raise EngineError("Resync needs a successful scan of both platforms. " + " | ".join(notes))

            plan_to_tg, plan_to_dc = plan_resync(tg_side, dc_side)
            total = len(plan_to_tg) + len(plan_to_dc)
            state = self._persist_scan_state(crypto, tg_side, dc_side)
            if total == 0:
                for platform in ("telegram", "discord"):
                    self._progress(
                        stage, platform, mode="determinate", done=0, total=0,
                        message="Both platforms already match", active=False,
                    )
                return {"copied": 0, "to_telegram": 0, "to_discord": 0, "revision": int(state.get("revision") or 0)}

            if plan_to_dc:
                try:
                    dc_info = self.dc.verify_channel(self.config.discord_channel_id)
                except Exception as exc:  # noqa: BLE001
                    self._fail_progress(stage, str(exc))
                    raise EngineError(f"Could not verify the Discord channel: {exc}") from exc
                limit = int(dc_info.get("filesize_limit") or 0)
                too_big = [ref for _info, ref in plan_to_dc if ref.size > limit]
                if too_big:
                    message = (
                        f"{len(too_big)} Telegram packet(s) are larger than Discord's {limit:,}-byte upload limit "
                        "in this server, so they cannot be copied. Use a channel with a higher upload limit or "
                        "reset with smaller packets."
                    )
                    self._fail_progress(stage, message)
                    raise EngineError(message)

            infos = merged_infos(tg_side, dc_side)
            workdir = temp_dir(self.data_dir) / f"resync-{uuid.uuid4().hex[:10]}"
            lease = TempLease(workdir)
            abort = threading.Event()
            self._register_abort(abort)
            try:
                lease.acquire()
                for platform in ("telegram", "discord"):
                    self._progress(
                        stage, platform, mode="determinate", done=0, total=total,
                        message="Fetching packets to mirror", active=True, phase="fetch", unit="packets",
                    )
                targets_in_order: list[tuple[str, EntityInfo, PacketRef]] = []
                for info, ref in plan_to_tg:
                    targets_in_order.append(("telegram", infos.get(ref.entity_id, info), ref))
                for info, ref in plan_to_dc:
                    targets_in_order.append(("discord", infos.get(ref.entity_id, info), ref))

                fetched: dict[int, Path] = {}
                fetch_errors: list[str] = []
                lock = threading.Lock()

                def fetch(idx: int, target_platform: str, info: EntityInfo, ref: PacketRef) -> None:
                    if abort.is_set() or self._cancel.is_set():
                        return
                    try:
                        data = self._adapter(ref.platform).download_packet(ref)
                        if len(data) != ref.size:
                            raise PlatformError(f"Downloaded size mismatch (got {len(data)}, expected {ref.size}).")
                        path = workdir / f"{idx:05d}_{ref.name}"
                        path.write_bytes(data)
                        with lock:
                            fetched[idx] = path
                            count = len(fetched)
                            for pform in ("telegram", "discord"):
                                self._progress(
                                    stage, pform, mode="determinate", done=count, total=total,
                                    message="Fetching packets to mirror", active=count < total, phase="fetch", unit="packets",
                                )
                    except Exception as exc:  # noqa: BLE001
                        with lock:
                            fetch_errors.append(f"Could not fetch {ref.name} from {ref.platform.title()}: {exc}")
                        abort.set()

                with ThreadPoolExecutor(max_workers=min(6, total)) as pool:
                    list(pool.map(lambda item: fetch(item[0], *item[1]), enumerate(targets_in_order)))
                if self._cancel.is_set():
                    raise OperationCancelled("Resync cancelled.")
                if fetch_errors:
                    raise EngineError(fetch_errors[0])
                if len(fetched) != total:
                    raise EngineError("Not all packets could be fetched for resync.")

                jobs_tg: list[UploadJob] = []
                jobs_dc: list[UploadJob] = []
                job_to_index: dict[tuple[str, str], int] = {}
                for idx, (target_platform, info, ref) in enumerate(targets_in_order):
                    caption = build_caption(
                        base=ref.base,
                        ext=ref.ext,
                        keyname=ref.keyname,
                        part=ref.part,
                        total=ref.total,
                        method=ref.method,
                        size=ref.size,
                        display_name=info.display_name,
                        kind=info.kind,
                        source_size=int(info.original_size or ref.source_size),
                        fingerprint=crypto.fingerprint,
                    )
                    job = UploadJob(
                        name=ref.name,
                        caption=caption,
                        path=fetched[idx],
                        label=f"{info.display_name} • part {ref.part}/{ref.total}",
                    )
                    if target_platform == "telegram":
                        jobs_tg.append(job)
                    else:
                        jobs_dc.append(job)
                    job_to_index[(target_platform, ref.name)] = idx

                targets: dict[str, list[UploadJob]] = {}
                if jobs_tg:
                    targets["telegram"] = jobs_tg
                if jobs_dc:
                    targets["discord"] = jobs_dc
                if not jobs_tg:
                    self._progress(stage, "telegram", mode="idle", done=0, total=0, message="Nothing to copy to Telegram", active=False)
                if not jobs_dc:
                    self._progress(stage, "discord", mode="idle", done=0, total=0, message="Nothing to copy to Discord", active=False)

                results = self._run_uploads(targets, crypto, abort, stage, "Mirroring")
                if self._cancel.is_set():
                    raise OperationCancelled("Resync cancelled.")

                revision = int((tg_side.manifest or {}).get("revision") or state.get("revision") or 0) if isinstance(tg_side.manifest, dict) else int(state.get("revision") or 0)
                if jobs_tg:
                    def resync_index_progress(done: int, steps: int, message: str) -> None:
                        self._progress(
                            stage, "telegram", mode="determinate", done=done, total=steps,
                            message=message, active=done < steps, phase="index", unit="steps",
                        )

                    base_manifest = tg_side.manifest if (tg_side.manifest_loaded and isinstance(tg_side.manifest, dict)) else None
                    new_manifest, revision = self._manifest_after_resync(
                        base_manifest, crypto, targets_in_order, results["telegram"], job_to_index
                    )
                    pub = self.tg.upload_manifest(
                        self.config.telegram_chat_id,
                        new_manifest,
                        manifest_filename(crypto.key_name, crypto.fingerprint),
                        f"OrbitVault vault index • key \"{crypto.key_name}\" • revision {revision}. Keep this message pinned.",
                        tg_side.manifest_message_id,
                        progress=resync_index_progress,
                    )
                    state = load_state(self.data_dir)
                    state["tg"].update(
                        {
                            "manifest": new_manifest,
                            "manifest_message_id": pub["message_id"],
                            "chat_id": self.config.telegram_chat_id,
                            "chat_title": tg_side.extra.get("chat_title") or state["tg"].get("chat_title") or "",
                        }
                    )
                    self._progress(
                        stage, "telegram", mode="determinate", done=len(jobs_tg), total=len(jobs_tg),
                        message=f"Mirrored {len(jobs_tg)} packets to Telegram", active=False,
                        phase="complete", unit="packets",
                    )
                state["revision"] = revision
                state["key_fingerprint"] = crypto.fingerprint
                save_state(self.data_dir, state)
                self._last_sides = None
                return {
                    "copied": total,
                    "to_telegram": len(jobs_tg),
                    "to_discord": len(jobs_dc),
                    "revision": revision,
                }
            except OperationCancelled:
                self._fail_progress(stage, "Resync cancelled. Any copies already uploaded are incomplete.")
                raise
            except PlatformError as exc:
                self._fail_progress(stage, f"Resync failed: {exc}")
                raise EngineError(f"Resync failed: {exc}") from exc
            except EngineError as exc:
                self._fail_progress(stage, str(exc))
                raise
            except Exception as exc:  # noqa: BLE001
                self._fail_progress(stage, f"Resync failed: {exc}")
                raise EngineError(f"Resync failed: {exc}") from exc
            finally:
                self._unregister_abort(abort)
                lease.release()
                shutil.rmtree(workdir, ignore_errors=True)

    def _manifest_after_resync(
        self,
        base_manifest: dict[str, Any] | None,
        crypto: VaultCrypto,
        ordered: list[tuple[str, EntityInfo, PacketRef]],
        tg_results: dict[str, PacketRef],
        job_to_index: dict[tuple[str, str], int],
    ) -> tuple[dict[str, Any], int]:
        entities, packets, rev = self._manifest_base(base_manifest, crypto)
        rev += 1
        for idx, (_target, info, _src_ref) in enumerate(ordered):
            ref = tg_results.get(_src_ref.name)
            if ref is None:
                # Not a Telegram-targeted copy; result names are unique per target.
                continue
            entities.setdefault(ref.entity_id, info)
            packets.setdefault(ref.entity_id, {})[ref.name] = ref
        return self._build_manifest_payload(crypto, rev, entities, packets), rev

    # ------------------------------------------------------------------ key reset
    def reset_key(self, new_key_name: str, new_passphrase: str, confirm_passphrase: str) -> dict[str, Any]:
        if new_passphrase != confirm_passphrase:
            raise EngineError("The new key and confirmation do not match.")
        try:
            validate_passphrase(new_passphrase)
            new_crypto = VaultCrypto.create(new_key_name, new_passphrase)
        except (ValueError, CryptoError) as exc:
            raise EngineError(str(exc)) from exc
        with self._op_lock:
            self._cancel.clear()
            self._ensure_platforms()
            old_crypto = self._require_crypto()
            if new_crypto.fingerprint == old_crypto.fingerprint:
                raise EngineError("The new encryption key is identical to the current key. Use a different key name or passphrase.")
            enabled_platforms = [p for p in ("telegram", "discord") if self._enabled.get(p)]
            if not enabled_platforms:
                raise EngineError("Configure at least one channel before resetting the encryption key.")
            not_ready = [p for p in enabled_platforms if not self._ready(p)]
            if not_ready:
                details = "; ".join(
                    f"{p.title()}: {self._connect_errors.get(p) or 'not connected'}" for p in not_ready
                )
                raise EngineError(
                    "Cannot reset the key while a configured channel is unavailable. Fix or remove it in Settings first. " + details
                )
            stage = "key_reset"
            notice = build_reset_notice(new_crypto.key_name, new_crypto.fingerprint)
            try:
                # Validate destinations before posting anything.
                if "telegram" in enabled_platforms:
                    self.tg.verify_chat(self.config.telegram_chat_id)
                if "discord" in enabled_platforms:
                    self.dc.verify_channel(self.config.discord_channel_id)
            except Exception as exc:  # noqa: BLE001
                raise EngineError(f"Could not verify the destination channel: {exc}") from exc

            posted: list[str] = []
            for platform in enabled_platforms:
                self._progress(
                    stage, platform, mode="indeterminate", done=0, total=0,
                    message="Posting key reset notice…", active=True,
                )
                try:
                    if platform == "telegram":
                        self.tg.send_reset_notice(self.config.telegram_chat_id, notice)
                    else:
                        self.dc.send_reset_notice(self.config.discord_channel_id, notice)
                    posted.append(platform)
                except Exception as exc:  # noqa: BLE001
                    note = ""
                    if posted:
                        note = (
                            " A reset notice for the unused new key was already posted to "
                            + ", ".join(p.title() for p in posted)
                            + "; it has no effect on your current key."
                        )
                    self._fail_progress(stage, f"Key reset failed: {exc}")
                    raise EngineError(f"Key reset failed while posting to {platform.title()}: {exc}.{note}") from exc

            # Everything posted: switch locally and forget everything from the old key.
            self._clear_loaded_unlocked()
            self._discard_resume_locked()
            reset_state(self.data_dir)
            self.config.clear_key()
            self.config.set_key(new_crypto.key_name, new_passphrase)
            self.config.save()
            self._last_sides = None
            try:
                state = default_state()
                state["tg"]["chat_id"] = self.config.telegram_chat_id or None
                state["dc"]["channel_id"] = self.config.discord_channel_id or None
                state["key_fingerprint"] = new_crypto.fingerprint
                save_state(self.data_dir, state)
            except Exception:  # noqa: BLE001
                pass
            for platform in enabled_platforms:
                self._progress(
                    stage, platform, mode="determinate", done=1, total=1,
                    message="Key reset • old backups forgotten", active=False,
                )
            self._emit_runtime()
            return {
                "key_name": new_crypto.key_name,
                "fingerprint": new_crypto.fingerprint,
                "platforms": posted,
                "message": "Encryption key reset. Old backups were forgotten and cannot be listed or retrieved by OrbitVault.",
            }

    # ------------------------------------------------------------------ shutdown
    def shutdown(self) -> None:
        self._cancel.set()
        with self._abort_lock:
            for event in list(self._abort_events):
                event.set()
        try:
            self._op_lock.acquire(timeout=15.0)
        except Exception:  # noqa: BLE001
            pass
        try:
            self._loaded.clear()
            for lease in list(self._leases.values()):
                lease.release()
            self._leases.clear()
            if self._resume is not None and self._resume.lease is not None:
                self._resume.lease.release()
                self._resume.lease = None
            self._resume = None
            shutil.rmtree(temp_dir(self.data_dir), ignore_errors=True)
            self._close_adapters()
        finally:
            try:
                self._op_lock.release()
            except RuntimeError:
                pass
