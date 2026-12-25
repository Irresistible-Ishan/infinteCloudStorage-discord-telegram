from __future__ import annotations

import asyncio
import io
import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from telegram import Bot, InputFile
from telegram.error import (
    BadRequest,
    Conflict,
    Forbidden,
    InvalidToken,
    NetworkError,
    RetryAfter,
    TelegramError,
    TimedOut,
)
from telegram.request import HTTPXRequest

from ..constants import MANIFEST_EXT, MANIFEST_PREFIX, MANIFEST_VERSION
from ..models import EntityInfo, PacketRef, PlatformSide, UploadJob
from ..packets import manifest_filename, parse_packet_message, parse_packet_name
from .common import (
    AsyncRunner,
    AuthError,
    PlatformError,
    RateLimited,
    UploadRejected,
    retry_after_seconds,
)


def _as_chat_id(value: str | int) -> int | str:
    text = str(value).strip()
    if re.fullmatch(r"-?\d+", text):
        try:
            return int(text)
        except ValueError:
            pass
    return text


def _is_manifest_name(filename: str | None) -> bool:
    return bool(filename and filename.startswith(MANIFEST_PREFIX) and filename.endswith(MANIFEST_EXT))


def _chat_type(chat: Any) -> str:
    value = getattr(chat, "type", "")
    return str(getattr(value, "value", value))


@dataclass
class TgWorker:
    index: int
    username: str
    label: str
    token: str
    bot: Bot | None = None
    bot_id: int = 0
    name: str = ""
    valid: bool = False
    error: str = ""


class TelegramPlatform:
    def __init__(self, bots: list[dict[str, str]]) -> None:
        self._runner = AsyncRunner()
        self.workers: list[TgWorker] = [
            TgWorker(
                index=i,
                username=str(b.get("username") or "").strip().lstrip("@"),
                label=str(b.get("label") or "").strip(),
                token=str(b.get("token") or "").strip(),
            )
            for i, b in enumerate(bots)
            if str(b.get("token") or "").strip()
        ]
        self.connected = False
        self.connect_warnings: list[str] = []
        self._enabled = True

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    @property
    def enabled(self) -> bool:
        return self._enabled and bool(self.workers)

    # ------------------------------------------------------------------ lifecycle
    def connect(self) -> list[dict[str, Any]]:
        self._runner.start()
        self._runner.call(self._initialize(), timeout=90.0)
        live = [w for w in self.workers if w.valid and w.bot is not None]
        if not live:
            if self.workers and all(w.error for w in self.workers):
                raise AuthError(self._all_failed_message())
            raise AuthError("No working Telegram bots are configured.")
        self.connected = True
        return self.bot_descriptors()

    def _all_failed_message(self) -> str:
        first = next((w.error for w in self.workers if w.error), "unknown error")
        return f"Telegram rejected all {len(self.workers)} bot token(s): {first}"

    def close(self) -> None:
        if self._runner._loop is not None:
            try:
                self._runner.call(self._shutdown_bots(), timeout=20.0)
            except Exception:  # noqa: BLE001
                pass
        self._runner.stop()
        self.connected = False

    async def _shutdown_bots(self) -> None:
        for w in self.workers:
            bot = w.bot
            if bot is None:
                continue
            try:
                await bot.shutdown()
            except Exception:  # noqa: BLE001
                pass
            w.bot = None

    def _new_bot(self, token: str) -> Bot:
        request = HTTPXRequest(
            connection_pool_size=8,
            read_timeout=180.0,
            write_timeout=300.0,
            connect_timeout=30.0,
            pool_timeout=30.0,
            media_write_timeout=600.0,
        )
        return Bot(token=token, request=request)

    async def _initialize(self) -> None:
        self.connect_warnings = []
        for w in self.workers:
            bot = self._new_bot(w.token)
            try:
                await bot.initialize()
                me = await bot.get_me()
            except (InvalidToken, Forbidden) as exc:
                w.error = f"{w.username or w.label or 'bot'}: token rejected ({exc})"
                self.connect_warnings.append(w.error)
                try:
                    await bot.shutdown()
                except Exception:  # noqa: BLE001
                    pass
                continue
            except RetryAfter as exc:
                w.error = f"{w.username or w.label or 'bot'}: rate limited during connect"
                self.connect_warnings.append(w.error)
                try:
                    await bot.shutdown()
                except Exception:  # noqa: BLE001
                    pass
                continue
            except (TimedOut, NetworkError, TelegramError) as exc:
                w.error = f"{w.username or w.label or 'bot'}: {exc}"
                self.connect_warnings.append(w.error)
                try:
                    await bot.shutdown()
                except Exception:  # noqa: BLE001
                    pass
                continue
            except Exception as exc:  # noqa: BLE001
                w.error = f"{w.username or w.label or 'bot'}: {exc}"
                self.connect_warnings.append(w.error)
                try:
                    await bot.shutdown()
                except Exception:  # noqa: BLE001
                    pass
                continue
            w.bot = bot
            w.valid = True
            w.bot_id = int(me.id)
            w.username = (me.username or w.username or str(me.id)).lstrip("@")
            w.name = " ".join(x for x in [me.first_name or "", me.last_name or ""] if x).strip()

    def bot_descriptors(self) -> list[dict[str, Any]]:
        return [
            {
                "bot_id": str(w.bot_id),
                "name": f"@{w.username}" if w.username else (w.label or f"bot{w.index + 1}"),
                "username": w.username,
                "label": w.label,
            }
            for w in self.workers
            if w.valid and w.bot is not None
        ]

    def _live(self) -> list[TgWorker]:
        return [w for w in self.workers if w.valid and w.bot is not None]

    def _worker_by_id(self, bot_id: str | int) -> TgWorker | None:
        try:
            target = int(str(bot_id))
        except (TypeError, ValueError):
            return None
        for w in self._live():
            if w.bot_id == target:
                return w
        return None

    # ------------------------------------------------------------------ errors
    def _translate(self, exc: Exception, *, upload: bool = False) -> PlatformError:
        if isinstance(exc, RetryAfter):
            return RateLimited("Telegram rate limit", retry_after=retry_after_seconds(exc.retry_after))
        if isinstance(exc, (InvalidToken,)):
            return AuthError("Telegram rejected the bot token.")
        if isinstance(exc, Forbidden):
            text = str(exc)
            if upload:
                return PlatformError(f"Telegram refused this bot in the chat: {text}", retry_after=60.0)
            return PlatformError(f"Telegram refused access: {text}")
        if isinstance(exc, BadRequest):
            if upload:
                return UploadRejected(f"Telegram rejected the upload: {exc}")
            return PlatformError(f"Telegram rejected the request: {exc}", fatal=True)
        if isinstance(exc, (TimedOut, NetworkError)):
            return PlatformError(f"Telegram network problem: {exc}")
        if isinstance(exc, Conflict):
            return PlatformError("Telegram polling conflict (another process is using the bot).")
        if isinstance(exc, TelegramError):
            return PlatformError(f"Telegram error: {exc}")
        if isinstance(exc, ValueError):
            return PlatformError(f"Invalid Telegram value: {exc}", fatal=True)
        return PlatformError(f"Telegram error: {exc}")

    # ------------------------------------------------------------------ chat info
    def verify_chat(self, chat_id: str | int) -> dict[str, Any]:
        return self._runner.call(self._verify_chat_async(chat_id), timeout=60.0)

    async def _verify_chat_async(self, chat_id: str | int) -> dict[str, Any]:
        target = _as_chat_id(chat_id)
        last_exc: Exception | None = None
        for w in self._live():
            try:
                chat = await w.bot.get_chat(target)
                pinned = getattr(chat, "pinned_message", None)
                return {
                    "id": chat.id,
                    "title": chat.title or chat.username or chat.full_name or str(chat.id),
                    "type": _chat_type(chat),
                    "pinned_message_id": getattr(pinned, "message_id", None) if pinned else None,
                    "bot_username": w.username,
                }
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                continue
        if last_exc is not None:
            err = self._translate(last_exc)
            if "chat not found" in str(last_exc).lower():
                raise PlatformError("Telegram chat not found. Check the Telegram Chat ID and that the bot is in the group.", fatal=True)
            raise err
        raise AuthError("No working Telegram bots are connected.")

    # ------------------------------------------------------------------ scan
    def scan(self, chat_id: str | int, keyname: str, fingerprint: str) -> PlatformSide:
        return self._runner.call(self._scan_async(chat_id, keyname, fingerprint), timeout=240.0)

    async def _scan_async(self, chat_id: str | int, keyname: str, fingerprint: str) -> PlatformSide:
        side = PlatformSide(platform="telegram")
        target = _as_chat_id(chat_id)
        last_exc: Exception | None = None
        chat = None
        reader: TgWorker | None = None
        for w in self._live():
            try:
                chat = await w.bot.get_chat(target)
                reader = w
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
        if chat is None or reader is None:
            err = self._translate(last_exc or RuntimeError("No workers"))
            side.ok = False
            side.warning = str(err)
            side.detail = "Telegram unavailable"
            return side

        side.extra["chat_title"] = chat.title or chat.username or str(chat.id)
        side.extra["chat_id"] = chat.id
        pinned = getattr(chat, "pinned_message", None)
        doc = getattr(pinned, "document", None) if pinned else None
        if not pinned or not doc or not _is_manifest_name(getattr(doc, "file_name", None)):
            side.ok = True
            side.manifest_loaded = False
            side.warning = "No OrbitVault index is pinned in this Telegram chat yet."
            side.detail = f"Telegram chat: {side.extra['chat_title']} — no index pinned."
            return side

        side.manifest_message_id = getattr(pinned, "message_id", None)
        raw = await self._download_manifest_document(reader, doc)
        if raw is None:
            side.ok = False
            side.warning = "The pinned Telegram index could not be read. Check the pinned message and bot permissions."
            side.detail = "Telegram index unreadable"
            return side
        parsed, reason = self._parse_manifest(raw, keyname, fingerprint, str(chat.id))
        if parsed is None:
            if reason == "mismatch":
                side.ok = True
                side.manifest_loaded = False
                side.manifest_mismatch = True
                side.warning = "The pinned Telegram index belongs to a different key; it will be replaced after the next backup."
                side.detail = f"Telegram chat: {side.extra['chat_title']} — stale index pinned."
                return side
            side.ok = False
            side.warning = "The pinned Telegram index is corrupt or incomplete. A new backup will publish a fresh index."
            side.detail = "Telegram index corrupt"
            return side

        doc, entities, packets, revision = parsed
        side.entities = entities
        side.packets = packets
        side.manifest_loaded = True
        side.manifest = doc
        side.detail = (
            f"Telegram index rev {revision}: {len(entities)} items, {side.packet_count()} packets "
            f"in {side.extra['chat_title']}."
        )
        return side

    async def _download_manifest_document(self, worker: TgWorker, doc: Any) -> bytes | None:
        try:
            file = await worker.bot.get_file(doc.file_id)
            data = await file.download_as_bytearray()
            raw = bytes(data)
            if len(raw) > 64 * 1024 * 1024:
                return None
            return raw
        except Exception:  # noqa: BLE001
            return None

    def _parse_manifest(
        self, raw: bytes, keyname: str, fingerprint: str, chat_id: str
    ) -> tuple[tuple[dict[str, Any], dict[str, EntityInfo], dict[str, dict[str, PacketRef]], int] | None, str]:
        try:
            doc = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return None, "corrupt"
        if not isinstance(doc, dict) or doc.get("version") != MANIFEST_VERSION:
            return None, "corrupt"
        if doc.get("keyname") != keyname or doc.get("fingerprint") != fingerprint:
            return None, "mismatch"
        try:
            revision = int(doc.get("revision") or 0)
        except (TypeError, ValueError):
            return None, "corrupt"
        entities: dict[str, EntityInfo] = {}
        packets: dict[str, dict[str, PacketRef]] = {}
        raw_entities = doc.get("entities")
        raw_packets = doc.get("packets")
        if not isinstance(raw_entities, list) or not isinstance(raw_packets, list):
            return None, "corrupt"
        try:
            for item in raw_entities:
                if not isinstance(item, dict):
                    continue
                info = EntityInfo.from_manifest(item, fingerprint)
                if info.keyname != keyname:
                    continue
                entities[info.entity_id] = info
                packets.setdefault(info.entity_id, {})
            for item in raw_packets:
                if not isinstance(item, dict):
                    continue
                ref = PacketRef.from_manifest(item)
                if ref.keyname != keyname or ref.fingerprint != fingerprint:
                    continue
                if ref.entity_id not in entities or not ref.file_id or ref.message_id is None:
                    continue
                info = entities[ref.entity_id]
                if ref.total != info.total_parts:
                    continue
                ref.channel_id = chat_id
                packets.setdefault(ref.entity_id, {})[ref.name] = ref
        except Exception:  # noqa: BLE001
            return None, "corrupt"
        return (doc, entities, packets, revision), "ok"

    # ------------------------------------------------------------------ manifest
    def upload_manifest(
        self,
        chat_id: str | int,
        payload: dict[str, Any],
        filename: str,
        caption: str,
        previous_message_id: int | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        return self._runner.call(
            self._upload_manifest_async(chat_id, payload, filename, caption, previous_message_id, progress),
            timeout=300.0,
        )

    async def _upload_manifest_async(
        self,
        chat_id: str | int,
        payload: dict[str, Any],
        filename: str,
        caption: str,
        previous_message_id: int | None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        target = _as_chat_id(chat_id)
        if progress is not None:
            progress(0, 3, "Uploading Telegram index document")
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        last_exc: Exception | None = None
        sender: TgWorker | None = None
        message = None
        for w in self._live():
            try:
                file_input = InputFile(io.BytesIO(data), filename=filename)
                message = await w.bot.send_document(
                    chat_id=target,
                    document=file_input,
                    caption=caption,
                    read_timeout=120.0,
                    write_timeout=300.0,
                    connect_timeout=30.0,
                )
                sender = w
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                continue
        if message is None or sender is None:
            raise self._translate(last_exc or RuntimeError("No workers"), upload=True)
        if progress is not None:
            progress(1, 3, "Pinning Telegram index")

        try:
            await sender.bot.pin_chat_message(target, message.message_id, disable_notification=True)
        except Exception as exc:  # noqa: BLE001
            raise PlatformError(f"Index uploaded but pinning failed: {exc}")
        if progress is not None:
            progress(2, 3, "Publishing Telegram index")

        if previous_message_id and previous_message_id != message.message_id:
            try:
                await sender.bot.unpin_chat_message(target, previous_message_id)
            except Exception:  # noqa: BLE001
                pass
        if progress is not None:
            progress(3, 3, "Telegram index published")
        return {
            "message_id": message.message_id,
            "bot_id": sender.bot_id,
            "file_id": getattr(message.document, "file_id", None),
        }

    # ------------------------------------------------------------------ notices
    def send_reset_notice(self, chat_id: str | int, text: str) -> dict[str, Any]:
        return self._runner.call(self._send_reset_async(chat_id, text), timeout=90.0)

    async def _send_reset_async(self, chat_id: str | int, text: str) -> dict[str, Any]:
        target = _as_chat_id(chat_id)
        last_exc: Exception | None = None
        for w in self._live():
            try:
                message = await w.bot.send_message(target, text, disable_web_page_preview=True)
                return {"message_id": message.message_id, "bot_id": w.bot_id, "bot_username": w.username}
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                continue
        raise self._translate(last_exc or RuntimeError("No workers"), upload=True)

    # ------------------------------------------------------------------ packets
    def upload_packet(
        self,
        chat_id: str | int,
        bot_id: str,
        job: UploadJob,
        filename: str,
        caption: str,
        keyname: str,
        fingerprint: str,
    ) -> PacketRef:
        return self._runner.call(
            self._upload_packet_async(chat_id, bot_id, job, filename, caption, keyname, fingerprint),
            timeout=720.0,
        )

    async def _upload_packet_async(
        self,
        chat_id: str | int,
        bot_id: str,
        job: UploadJob,
        filename: str,
        caption: str,
        keyname: str,
        fingerprint: str,
    ) -> PacketRef:
        worker = self._worker_by_id(bot_id)
        if worker is None:
            raise AuthError("Telegram bot is not connected.")
        parsed = parse_packet_message(filename, caption, keyname, fingerprint)
        if parsed is None:
            raise UploadRejected("Refusing to upload: packet metadata does not match filename.")
        pkt, meta = parsed
        target = _as_chat_id(chat_id)
        try:
            data = job.path.read_bytes()
        except OSError as exc:
            raise UploadRejected(f"Could not read packet {filename}: {exc}")
        try:
            file_input = InputFile(io.BytesIO(data), filename=filename, read_file_handle=False)
            message = await worker.bot.send_document(
                chat_id=target,
                document=file_input,
                caption=caption,
                read_timeout=120.0,
                write_timeout=600.0,
                connect_timeout=30.0,
            )
        except Exception as exc:  # noqa: BLE001
            raise self._translate(exc, upload=True)
        doc = message.document
        if doc is None:
            raise UploadRejected("Telegram accepted the message but returned no document.")
        return PacketRef(
            name=pkt.name,
            entity_id=pkt.entity_id,
            base=pkt.base,
            ext=pkt.ext,
            keyname=pkt.keyname,
            part=pkt.part,
            total=pkt.total,
            method=pkt.method,
            size=pkt.size,
            display_name=str(meta["name"]),
            kind=str(meta["kind"]),
            source_size=int(meta["source_size"]),
            fingerprint=str(meta["fingerprint"]),
            platform="telegram",
            message_id=message.message_id,
            file_id=doc.file_id,
            file_unique_id=doc.file_unique_id,
            owner_bot_id=worker.bot_id,
            owner_bot_username=worker.username,
            channel_id=str(target),
            order=int(message.message_id),
        )

    def download_packet(self, ref: PacketRef) -> bytes:
        return self._runner.call(self._download_packet_async(ref), timeout=720.0)

    async def _download_packet_async(self, ref: PacketRef) -> bytes:
        worker = self._worker_by_id(ref.owner_bot_id) if ref.owner_bot_id is not None else None
        if worker is None:
            raise PlatformError(
                "The Telegram bot that owns this packet is not connected. Restore that bot or recover the packet from Discord.",
                fatal=True,
            )
        if not ref.file_id:
            raise PlatformError("Telegram packet reference has no file id.", fatal=True)
        try:
            file = await worker.bot.get_file(ref.file_id)
            data = await file.download_as_bytearray()
            return bytes(data)
        except Exception as exc:  # noqa: BLE001
            err = self._translate(exc, upload=False)
            if isinstance(exc, BadRequest):
                return_error = PlatformError(f"Telegram cannot download packet {ref.name}: {exc}", fatal=True)
                raise return_error
            raise err

    # ------------------------------------------------------------------ discovery
    def discover_chats(self) -> list[dict[str, Any]]:
        return self._runner.call(self._discover_async(), timeout=90.0)

    async def _discover_async(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for w in self._live():
            try:
                updates = await w.bot.get_updates(
                    offset=-1,
                    limit=1,
                    timeout=0,
                    allowed_updates=["message", "channel_post", "my_chat_member"],
                )
            except Exception:  # noqa: BLE001
                continue
            for update in updates:
                candidates: list[tuple[Any, int | None]] = []
                if getattr(update, "message", None) is not None:
                    candidates.append((update.message.chat, update.message.message_id))
                if getattr(update, "channel_post", None) is not None:
                    candidates.append((update.channel_post.chat, update.channel_post.message_id))
                if getattr(update, "my_chat_member", None) is not None:
                    candidates.append((update.my_chat_member.chat, None))
                for chat, message_id in candidates:
                    ctype = _chat_type(chat)
                    if ctype not in ("group", "supergroup", "channel"):
                        continue
                    found.append(
                        {
                            "chat_id": str(chat.id),
                            "title": chat.title or chat.username or str(chat.id),
                            "type": ctype,
                            "bot_username": f"@{w.username}" if w.username else "",
                            "message_id": message_id,
                        }
                    )
        seen: set[str] = set()
        unique: list[dict[str, Any]] = []
        for item in found:
            if item["chat_id"] in seen:
                continue
            seen.add(item["chat_id"])
            unique.append(item)
        return unique
