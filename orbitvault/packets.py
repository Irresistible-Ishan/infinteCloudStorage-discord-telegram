from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .constants import (
    ENCRYPTION_METHOD,
    ENC_OVERHEAD,
    MANIFEST_EXT,
    MANIFEST_PREFIX,
    MAX_PACKET_BASE_LENGTH,
    PACKET_EXT,
    PACKET_CAPTION_HEADER,
    RESET_MARKER,
    RESET_HEADER,
)
from .crypto import manual_decryption_text, normalize_key_name

_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


@dataclass(frozen=True)
class PacketName:
    name: str
    base: str
    ext: str
    part: int
    total: int
    keyname: str
    method: str
    size: int

    @property
    def entity_id(self) -> str:
        return f"{self.base}.{self.ext}"


def sanitize_base(name: str, max_len: int = MAX_PACKET_BASE_LENGTH) -> str:
    text = unicodedata.normalize("NFC", name or "").strip()
    text = re.sub(r"[^\w.\- ]+", "_", text, flags=re.UNICODE)
    text = re.sub(r"\s+", "_", text)
    text = re.sub(r"_+", "_", text)
    text = text.strip("._-")
    if not text:
        text = "file"
    text = text[:max_len].rstrip("._-")
    return text or "file"


def sanitize_ext(ext: str) -> str:
    text = unicodedata.normalize("NFKC", ext or "").strip().lower().lstrip(".")
    text = re.sub(r"[^a-z0-9]+", "", text)
    return text[:10] or "bin"


def sanitize_keyname_field(keyname: str) -> str:
    return normalize_key_name(keyname)


def make_packet_name(
    base: str,
    ext: str,
    part: int,
    total: int,
    keyname: str,
    size: int,
    method: str = ENCRYPTION_METHOD,
) -> str:
    width = max(3, len(str(total)))
    return (
        f"{base}_{part:0{width}d}_of_{total:0{width}d}_"
        f"{keyname}_{ext}_{method}_{size}{PACKET_EXT}"
    )


def parse_packet_name(filename: str) -> PacketName | None:
    if not filename or not filename.lower().endswith(PACKET_EXT):
        return None
    stem = filename[: -len(PACKET_EXT)]
    parts = stem.rsplit("_", 7)
    if len(parts) != 8:
        return None
    base, part_s, of_s, total_s, keyname, ext, method, size_s = parts
    if of_s != "of":
        return None
    if not base or not part_s.isdigit() or not total_s.isdigit() or not size_s.isdigit():
        return None
    if not re.fullmatch(r"[A-Za-z0-9-]{1,32}", keyname):
        return None
    if not re.fullmatch(r"[a-z0-9]{1,10}", ext):
        return None
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,30}", method):
        return None
    part = int(part_s)
    total = int(total_s)
    size = int(size_s)
    if total < 1 or total > 1_000_000 or part < 1 or part > total:
        return None
    if size < ENC_OVERHEAD or len(size_s) > 12:
        return None
    return PacketName(
        name=filename,
        base=base,
        ext=ext,
        part=part,
        total=total,
        keyname=keyname,
        method=method,
        size=size,
    )


def _one_line(text: str) -> str:
    return re.sub(r"[\r\n]+", " ", text or "").strip()


def build_caption(
    *,
    base: str,
    ext: str,
    keyname: str,
    part: int,
    total: int,
    method: str,
    size: int,
    display_name: str,
    kind: str,
    source_size: int,
    fingerprint: str,
) -> str:
    packet = make_packet_name(base, ext, part, total, keyname, size, method)
    return "\n".join(
        [
            PACKET_CAPTION_HEADER,
            f"packet: {packet}",
            f"name: {_one_line(display_name)}",
            f"part: {part}/{total}",
            f"key: {keyname}",
            f"type: {ext}",
            f"kind: {kind}",
            f"encryption: {method}",
            f"size: {size}",
            f"source_size: {source_size}",
            f"fp: {fingerprint}",
        ]
    )


def parse_caption(text: str | None) -> dict[str, object] | None:
    if not text:
        return None
    lines = [line.strip() for line in text.replace("\r", "\n").split("\n")]
    if not lines or lines[0] != PACKET_CAPTION_HEADER:
        return None
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        fields[key.strip()] = value.strip()
    part_total = fields.get("part", "")
    if "/" not in part_total:
        return None
    try:
        part_s, total_s = part_total.split("/", 1)
        part = int(part_s)
        total = int(total_s)
        size = int(fields["size"])
        source_size = int(fields.get("source_size") or 0)
    except (ValueError, KeyError):
        return None
    kind = fields.get("kind", "file")
    if kind not in ("file", "folder"):
        kind = "file"
    required = ("packet", "name", "key", "type", "encryption", "fp")
    if any(not fields.get(k) for k in required):
        return None
    return {
        "packet": fields["packet"],
        "name": fields["name"],
        "part": part,
        "total": total,
        "key": fields["key"],
        "type": fields["type"],
        "kind": kind,
        "encryption": fields["encryption"],
        "size": size,
        "source_size": source_size,
        "fingerprint": fields["fp"],
    }


def parse_packet_message(
    filename: str, caption_text: str | None, expected_keyname: str, expected_fingerprint: str
) -> tuple[PacketName, dict[str, object]] | None:
    parsed = parse_packet_name(filename)
    if not parsed or parsed.keyname != expected_keyname:
        return None
    meta = parse_caption(caption_text)
    if not meta:
        return None
    if meta["fingerprint"] != expected_fingerprint:
        return None
    if (
        meta["packet"] != parsed.name
        or meta["part"] != parsed.part
        or meta["total"] != parsed.total
        or meta["key"] != parsed.keyname
        or meta["type"] != parsed.ext
        or meta["encryption"] != parsed.method
        or meta["size"] != parsed.size
    ):
        return None
    return parsed, meta


def build_reset_notice(keyname: str, fingerprint: str) -> str:
    return (
        f"{RESET_HEADER}\n"
        f"key: {keyname}\n"
        f"fp: {fingerprint}\n\n"
        "The encryption key for this vault was reset. Every OrbitVault backup posted before this message "
        "was encrypted with a previous key and is forgotten forever. OrbitVault will not list, download or "
        "retrieve those files again. This channel is now a fresh vault using the new key.\n\n"
        f"{manual_decryption_text(keyname)}"
    )


def parse_reset_notice(text: str | None) -> dict[str, str] | None:
    if not text or RESET_MARKER not in text:
        return None
    if RESET_HEADER not in text and RESET_MARKER not in text:
        return None
    key = None
    fp = None
    for line in text.replace("\r", "\n").split("\n"):
        low = line.strip().lower()
        if low.startswith("key:") and len(low) > 4:
            key = line.split(":", 1)[1].strip()
        elif low.startswith("fp:") and len(low) > 3:
            fp = line.split(":", 1)[1].strip()
    if not key or not fp:
        return None
    return {"key": key, "fp": fp}


def manifest_filename(keyname: str, fingerprint: str) -> str:
    return f"{MANIFEST_PREFIX}{keyname}_{fingerprint}{MANIFEST_EXT}"


def safe_fs_component(name: str, fallback: str = "file") -> str:
    text = unicodedata.normalize("NFC", name or "").strip()
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    if not text:
        text = fallback
    stem = text.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED:
        text = "_" + text
    if len(text) > 180:
        if "." in text:
            head, tail = text.rsplit(".", 1)
            tail = tail[:16]
            text = head[: 180 - len(tail) - 1].rstrip(" .") + "." + tail
        else:
            text = text[:180].rstrip(" .")
    return text or fallback


def format_size(num: int | float | None) -> str:
    if num is None:
        return "—"
    value = float(max(0, num))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1000.0
    return f"{value:.1f} TB"


def format_duration(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return ""
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {sec:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"
