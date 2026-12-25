from __future__ import annotations

from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


@dataclass
class EntityInfo:
    entity_id: str
    base: str
    ext: str
    keyname: str
    display_name: str
    kind: str = "file"  # "file" | "folder"
    total_parts: int = 1
    original_size: int = 0
    part_size: int = 0
    key_fingerprint: str = ""

    def to_manifest(self) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "base": self.base,
            "ext": self.ext,
            "keyname": self.keyname,
            "display_name": self.display_name,
            "kind": self.kind,
            "total_parts": self.total_parts,
            "original_size": self.original_size,
            "part_size": self.part_size,
        }

    @classmethod
    def from_manifest(cls, data: dict[str, Any], fingerprint: str = "") -> "EntityInfo":
        return cls(
            entity_id=str(data["entity_id"]),
            base=str(data["base"]),
            ext=str(data["ext"]),
            keyname=str(data["keyname"]),
            display_name=str(data.get("display_name") or f"{data['base']}.{data['ext']}"),
            kind=str(data.get("kind") or "file"),
            total_parts=int(data.get("total_parts") or 1),
            original_size=int(data.get("original_size") or 0),
            part_size=int(data.get("part_size") or 0),
            key_fingerprint=fingerprint,
        )


@dataclass
class PacketRef:
    name: str
    entity_id: str
    base: str
    ext: str
    keyname: str
    part: int
    total: int
    method: str
    size: int
    display_name: str = ""
    kind: str = "file"
    source_size: int = 0
    fingerprint: str = ""
    platform: str = ""
    message_id: int | str | None = None
    file_id: str | None = None
    file_unique_id: str | None = None
    owner_bot_id: int | None = None
    owner_bot_username: str | None = None
    attachment_id: int | str | None = None
    url: str | None = None
    channel_id: str | None = None
    order: int = 0

    def caption_meta(self) -> dict[str, Any]:
        return {
            "packet": self.name,
            "name": self.display_name or f"{self.base}.{self.ext}",
            "part": self.part,
            "total": self.total,
            "key": self.keyname,
            "ext": self.ext,
            "method": self.method,
            "size": self.size,
            "kind": self.kind,
            "source_size": self.source_size,
            "fingerprint": self.fingerprint,
        }

    def to_manifest(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "entity_id": self.entity_id,
            "base": self.base,
            "ext": self.ext,
            "keyname": self.keyname,
            "part": self.part,
            "total": self.total,
            "method": self.method,
            "size": self.size,
            "display_name": self.display_name,
            "kind": self.kind,
            "source_size": self.source_size,
            "fingerprint": self.fingerprint,
            "message_id": self.message_id,
            "file_id": self.file_id,
            "file_unique_id": self.file_unique_id,
            "owner_bot_id": self.owner_bot_id,
            "owner_bot_username": self.owner_bot_username,
            "chat_id": self.channel_id,
            "order": self.order,
        }

    @classmethod
    def from_manifest(cls, data: dict[str, Any]) -> "PacketRef":
        return cls(
            name=str(data["name"]),
            entity_id=str(data["entity_id"]),
            base=str(data["base"]),
            ext=str(data["ext"]),
            keyname=str(data["keyname"]),
            part=int(data["part"]),
            total=int(data["total"]),
            method=str(data.get("method") or "aes-256-gcm"),
            size=int(data["size"]),
            display_name=str(data.get("display_name") or ""),
            kind=str(data.get("kind") or "file"),
            source_size=int(data.get("source_size") or 0),
            fingerprint=str(data.get("fingerprint") or ""),
            platform="telegram",
            message_id=data.get("message_id"),
            file_id=data.get("file_id"),
            file_unique_id=data.get("file_unique_id"),
            owner_bot_id=int(data["owner_bot_id"]) if data.get("owner_bot_id") is not None else None,
            owner_bot_username=data.get("owner_bot_username"),
            channel_id=str(data["chat_id"]) if data.get("chat_id") is not None else None,
            order=int(data.get("order") or 0),
        )


@dataclass
class UploadJob:
    name: str
    caption: str
    path: Path
    label: str = ""


@dataclass
class PlatformSide:
    platform: str
    ok: bool = True
    available: bool = True
    warning: str | None = None
    detail: str = ""
    entities: dict[str, EntityInfo] = field(default_factory=dict)
    packets: dict[str, dict[str, PacketRef]] = field(default_factory=dict)
    manifest_loaded: bool = False
    manifest: dict[str, Any] | None = None
    manifest_message_id: int | None = None
    manifest_mismatch: bool = False
    messages_scanned: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    def packet_count(self) -> int:
        return sum(len(v) for v in self.packets.values())


@dataclass
class GalleryEntity:
    entity_id: str
    display_name: str
    base: str
    ext: str
    kind: str
    total_parts: int
    original_size: int
    tg_parts: int
    dc_parts: int
    tg_complete: bool
    dc_complete: bool
    can_load: bool
    union_parts: int = 0
    tg_packet_size: int = 0
    dc_packet_size: int = 0

    @property
    def loaded_size(self) -> int:
        if self.original_size:
            return self.original_size
        return max(self.tg_packet_size, self.dc_packet_size)

    def to_view(self) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "display_name": self.display_name,
            "base": self.base,
            "ext": self.ext,
            "kind": self.kind,
            "total_parts": self.total_parts,
            "original_size": self.original_size,
            "size_bytes": self.loaded_size,
            "tg_parts": self.tg_parts,
            "dc_parts": self.dc_parts,
            "tg_complete": self.tg_complete,
            "dc_complete": self.dc_complete,
            "can_load": self.can_load,
            "union_parts": self.union_parts,
        }


def dataclass_to_dict(obj: Any) -> Any:
    return asdict(obj)
