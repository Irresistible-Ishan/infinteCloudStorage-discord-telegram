from __future__ import annotations

import copy
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from orbitvault.config import AppConfig, temp_dir
from orbitvault.constants import ENCRYPTION_METHOD
from orbitvault.engine import VaultEngine
from orbitvault.models import EntityInfo, PacketRef, PlatformSide, UploadJob
from orbitvault.packets import parse_packet_message, parse_reset_notice
from orbitvault.scheduler import AdaptiveScheduler


def _make_ref(parsed, meta, *, platform, message_id, order, channel_id, owner_id=None, file_id=None, attachment_id=None) -> PacketRef:
    return PacketRef(
        name=parsed.name,
        entity_id=parsed.entity_id,
        base=parsed.base,
        ext=parsed.ext,
        keyname=parsed.keyname,
        part=parsed.part,
        total=parsed.total,
        method=parsed.method,
        size=parsed.size,
        display_name=str(meta["name"]),
        kind=str(meta["kind"]),
        source_size=int(meta["source_size"]),
        fingerprint=str(meta["fingerprint"]),
        platform=platform,
        message_id=message_id,
        file_id=file_id,
        attachment_id=attachment_id,
        url="https://example.invalid/attachment" if platform == "discord" else None,
        channel_id=str(channel_id),
        owner_bot_id=owner_id,
        owner_bot_username="fake",
        order=order,
    )


class FakeTelegram:
    def __init__(self) -> None:
        self.connected = True
        self._enabled = True
        self.workers = [SimpleNamespace(valid=True)]
        self.manifest: dict[str, Any] | None = None
        self.manifest_message_id: int | None = None
        self._next_message_id = 1000
        self._next_manifest_id = 50
        self._seq = 1000
        self.packets: dict[str, tuple[PacketRef, bytes]] = {}
        self.notices: list[str] = []
        self.connect_warnings: list[str] = []
        self.fail_next = 0

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled

    def close(self) -> None:
        self.connected = False

    def _new_order(self) -> int:
        self._seq += 1
        self._next_message_id += 1
        return self._next_message_id

    def upload_packet(self, chat_id, bot_id, job: UploadJob, filename, caption, keyname, fp) -> PacketRef:
        if self.fail_next > 0:
            self.fail_next -= 1
            from orbitvault.platforms.common import RateLimited
            raise RateLimited("fake rate limit", retry_after=0.01)
        parsed = parse_packet_message(filename, caption, keyname, fp)
        assert parsed is not None
        pkt, meta = parsed
        blob = job.path.read_bytes()
        message_id = self._new_order()
        ref = _make_ref(
            pkt, meta, platform="telegram", message_id=message_id, order=message_id,
            channel_id=chat_id, owner_id=int(bot_id), file_id=f"tg-{message_id}",
        )
        self.packets[ref.file_id] = (ref, blob)
        return ref

    def upload_manifest(self, chat_id, payload, filename, caption, previous_message_id=None, progress=None):
        if progress is not None:
            progress(0, 3, "Uploading Telegram index document")
        self._next_manifest_id += 1
        self.manifest = copy.deepcopy(payload)
        self.manifest_message_id = self._next_manifest_id
        if progress is not None:
            progress(1, 3, "Pinning Telegram index")
            progress(2, 3, "Publishing Telegram index")
            progress(3, 3, "Telegram index published")
        return {"message_id": self.manifest_message_id, "bot_id": 1, "file_id": f"mf-{self._next_manifest_id}"}

    def scan(self, chat_id, keyname, fp) -> PlatformSide:
        side = PlatformSide(platform="telegram")
        side.extra["chat_title"] = "Fake Telegram Group"
        if self.manifest is None:
            side.warning = "No OrbitVault index is pinned in this Telegram chat yet."
            side.detail = "Fake Telegram — no index pinned."
            return side
        if self.manifest.get("keyname") != keyname or self.manifest.get("fingerprint") != fp:
            side.manifest_mismatch = True
            side.manifest_message_id = self.manifest_message_id
            side.warning = "The pinned Telegram index belongs to a different key; it will be replaced after the next backup."
            side.detail = "Fake Telegram — stale index pinned."
            return side
        doc = copy.deepcopy(self.manifest)
        entities: dict[str, EntityInfo] = {}
        packets: dict[str, dict[str, PacketRef]] = {}
        for raw in doc.get("entities", []):
            info = EntityInfo.from_manifest(raw, fp)
            entities[info.entity_id] = info
            packets.setdefault(info.entity_id, {})
        for raw in doc.get("packets", []):
            ref = PacketRef.from_manifest(raw)
            if ref.file_id not in self.packets:
                continue
            if ref.entity_id in entities and ref.total == entities[ref.entity_id].total_parts:
                ref.channel_id = str(chat_id)
                packets.setdefault(ref.entity_id, {})[ref.name] = ref
        side.entities = entities
        side.packets = packets
        side.manifest_loaded = True
        side.manifest = doc
        side.manifest_message_id = self.manifest_message_id
        side.detail = f"Telegram index rev {doc.get('revision', 0)}: {len(entities)} items, {side.packet_count()} packets."
        return side

    def download_packet(self, ref: PacketRef) -> bytes:
        if ref.file_id not in self.packets:
            from orbitvault.platforms.common import PlatformError
            raise PlatformError("Telegram packet not found", fatal=True)
        return self.packets[ref.file_id][1]

    def send_reset_notice(self, chat_id, text):
        self.notices.append(text)
        return {"message_id": 1, "bot_id": 1, "bot_username": "fake"}

    def verify_chat(self, chat_id):
        return {"id": chat_id, "title": "Fake Telegram Group", "type": "supergroup"}

    def discover_chats(self):
        return []


class FakeDiscord:
    def __init__(self) -> None:
        self.connected = True
        self._enabled = True
        self.workers = [SimpleNamespace(valid=True)]
        self.messages: list[dict[str, Any]] = []
        self.notices: list[str] = []
        self.connect_warnings: list[str] = []
        self.fail_next = 0
        self.filesize_limit = 100_000
        self._next_id = 5000
        self._seq = 5000

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled

    def close(self) -> None:
        self.connected = False

    def upload_packet(self, channel_id, bot_id, job: UploadJob, filename, caption, keyname, fp) -> PacketRef:
        if self.fail_next > 0:
            self.fail_next -= 1
            from orbitvault.platforms.common import RateLimited
            raise RateLimited("fake rate limit", retry_after=0.01)
        parsed = parse_packet_message(filename, caption, keyname, fp)
        assert parsed is not None
        pkt, meta = parsed
        self._seq += 1
        self._next_id += 1
        message_id = self._next_id
        ref = _make_ref(
            pkt, meta, platform="discord", message_id=message_id, order=self._seq,
            channel_id=channel_id, owner_id=int(bot_id), attachment_id=message_id,
        )
        self.messages.append({"id": message_id, "caption": caption, "filename": filename, "blob": job.path.read_bytes(), "ref": ref})
        return ref

    def verify_channel(self, channel_id):
        return {
            "id": str(channel_id), "name": "storage-unit-backup", "guild_name": "CODE7X",
            "filesize_limit": self.filesize_limit, "premium_tier": 0, "bot_username": "fake",
        }

    def scan(self, channel_id, keyname, fp) -> PlatformSide:
        side = PlatformSide(platform="discord")
        side.extra.update({"channel_name": "storage-unit-backup", "guild_name": "CODE7X", "filesize_limit": self.filesize_limit})
        entities: dict[str, EntityInfo] = {}
        packets: dict[str, dict[str, PacketRef]] = {}
        boundary = False
        scanned = 0
        for msg in reversed(self.messages):
            scanned += 1
            notice = parse_reset_notice(msg.get("caption"))
            if notice is not None:
                if notice["key"] == keyname and notice["fp"] == fp:
                    boundary = True
                    break
                continue
            parsed = parse_packet_message(msg["filename"], msg["caption"], keyname, fp)
            if parsed is None:
                continue
            pkt, meta = parsed
            ref = msg["ref"]
            ref.fingerprint = fp
            bucket = packets.setdefault(pkt.entity_id, {})
            if ref.name not in bucket:
                bucket[ref.name] = ref
            if pkt.entity_id not in entities:
                entities[pkt.entity_id] = EntityInfo(
                    entity_id=pkt.entity_id, base=pkt.base, ext=pkt.ext, keyname=pkt.keyname,
                    display_name=str(meta["name"]), kind=str(meta["kind"]), total_parts=pkt.total,
                    original_size=int(meta["source_size"]), part_size=pkt.size, key_fingerprint=fp,
                )
        side.entities = entities
        side.packets = packets
        side.messages_scanned = scanned
        side.manifest_loaded = True
        side.detail = f"Discord #storage-unit-backup: {len(entities)} items, {side.packet_count()} packets from {scanned} messages."
        return side

    def download_packet(self, ref: PacketRef) -> bytes:
        for msg in self.messages:
            if msg["id"] == ref.message_id and msg["filename"] == ref.name:
                return msg["blob"]
        from orbitvault.platforms.common import PlatformError
        raise PlatformError("Discord packet not found", fatal=True)

    def send_reset_notice(self, channel_id, text):
        self.notices.append(text)
        self._seq += 1
        self.messages.append({"id": 900000 + len(self.notices), "caption": text, "filename": "", "blob": b"", "ref": None})
        return {"message_id": 1, "bot_id": 1, "bot_username": "fake"}


def make_engine(tmp_path: Path, *, with_discord: bool = True, dc_limit: int = 100_000, key_name: str = "vaultkey", passphrase: str = "correct-horse-42") -> tuple[VaultEngine, AppConfig, FakeTelegram, FakeDiscord | None]:
    data_dir = tmp_path / "data"
    cfg = AppConfig(data_dir=data_dir)
    cfg.discord_channel_id = "1585752346007183360" if with_discord else ""
    cfg.telegram_chat_id = "-1001234567890"
    cfg.discord_bots = [cfg.discord_bots[0]] if False else []
    cfg.telegram_bots = []
    cfg.set_key(key_name, passphrase)
    cfg.save()
    events: list[dict[str, Any]] = []
    engine = VaultEngine(cfg, events.append)
    engine.events = events  # type: ignore[attr-defined]
    tg = FakeTelegram()
    dc = FakeDiscord() if with_discord else None
    if dc is not None:
        dc.filesize_limit = dc_limit
    engine.tg = tg  # type: ignore[assignment]
    engine.dc = dc  # type: ignore[assignment]
    engine._built = True
    engine._enabled = {"telegram": True, "discord": bool(dc)}
    engine._connect_errors = {"telegram": None, "discord": None}
    engine.tg_sched = AdaptiveScheduler(
        "telegram", [{"bot_id": "1", "name": "@fake_tg"}],
        window_seconds=60, max_messages=500, min_interval=0.0,
    )
    engine.dc_sched = AdaptiveScheduler(
        "discord", [{"bot_id": "2", "name": "fake_dc"}],
        window_seconds=5, max_messages=500, min_interval=0.0,
    ) if dc is not None else None
    return engine, cfg, tg, dc


@pytest.fixture
def engine_env(tmp_path):
    return make_engine(tmp_path)
