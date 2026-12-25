from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any

import aiohttp
import discord

from ..constants import PACKET_CAPTION_HEADER, PACKET_EXT
from ..models import EntityInfo, PacketRef, PlatformSide, UploadJob
from ..packets import parse_packet_message, parse_reset_notice
from .common import (
    AsyncRunner,
    AuthError,
    PlatformError,
    RateLimited,
    UploadRejected,
    retry_after_seconds,
)

EMBED_COLOR = 0x0A84FF
EMBED_TITLE = "OrbitVault packet"
DISCORD_DEFAULT_UPLOAD_LIMIT = 20 * 1024 * 1024


def _guild_upload_limit(guild: Any) -> int:
    # discord.py 2.7.1 still computes Guild.filesize_limit from its old boost table
    # (10 MiB for tiers 0/1). Discord's default limit for bots is 20 MiB, while
    # boosted tiers report 50/100 MiB, so take the larger of the two.
    reported = int(getattr(guild, "filesize_limit", 0) or 0)
    return max(DISCORD_DEFAULT_UPLOAD_LIMIT, reported)


@dataclass
class DcWorker:
    index: int
    configured_username: str
    label: str
    token: str
    client: discord.Client | None = None
    bot_id: str = ""
    username: str = ""
    valid: bool = False
    error: str = ""
    channels: dict[int, Any] = field(default_factory=dict)


def _parse_channel_id(value: str | int) -> int:
    text = str(value).strip()
    if not re.fullmatch(r"\d{5,25}", text):
        raise PlatformError("Discord Channel ID must be a numeric channel ID.", fatal=True)
    return int(text)


def _message_texts(message: discord.Message) -> list[str]:
    texts: list[str] = []
    for embed in getattr(message, "embeds", []) or []:
        description = getattr(embed, "description", None)
        if description:
            texts.append(description)
    content = getattr(message, "content", None)
    if content:
        texts.append(content)
    return texts


def _packet_caption(message: discord.Message) -> str | None:
    for text in _message_texts(message):
        stripped = text.lstrip()
        if stripped.startswith(PACKET_CAPTION_HEADER):
            return stripped
    return None


class DiscordPlatform:
    def __init__(self, bots: list[dict[str, str]]) -> None:
        self._runner = AsyncRunner()
        self.workers: list[DcWorker] = [
            DcWorker(
                index=i,
                configured_username=str(b.get("username") or "").strip(),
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
        live = self._live()
        if not live:
            if self.workers and all(w.error for w in self.workers):
                first = next((w.error for w in self.workers if w.error), "unknown error")
                raise AuthError(f"Discord rejected all {len(self.workers)} bot token(s): {first}")
            raise AuthError("No working Discord bots are configured.")
        self.connected = True
        return self.bot_descriptors()

    def close(self) -> None:
        if self._runner._loop is not None:
            try:
                self._runner.call(self._shutdown_clients(), timeout=20.0)
            except Exception:  # noqa: BLE001
                pass
        self._runner.stop()
        self.connected = False

    async def _shutdown_clients(self) -> None:
        for w in self.workers:
            client = w.client
            if client is None:
                continue
            try:
                await client.close()
            except Exception:  # noqa: BLE001
                pass
            w.client = None

    async def _login(self, token: str) -> discord.Client:
        client = discord.Client(intents=discord.Intents.none())
        try:
            await client.login(token)
            return client
        except Exception:
            try:
                await client.close()
            except Exception:  # noqa: BLE001
                pass
            raise

    async def _init_worker(self, w: DcWorker) -> None:
        try:
            client = await self._login(w.token)
        except discord.LoginFailure as exc:
            w.error = f"{w.configured_username or w.label or 'bot'}: token rejected ({exc})"
            return
        except Exception as exc:  # noqa: BLE001
            w.error = f"{w.configured_username or w.label or 'bot'}: {exc}"
            return
        user = client.user
        if user is None:
            w.error = f"{w.configured_username or w.label or 'bot'}: login returned no user"
            try:
                await client.close()
            except Exception:  # noqa: BLE001
                pass
            return
        w.client = client
        w.bot_id = str(user.id)
        w.username = user.name
        w.valid = True

    async def _initialize(self) -> None:
        self.connect_warnings = []
        if not self.workers:
            return
        await asyncio.gather(*(self._init_worker(w) for w in self.workers))
        for w in self.workers:
            if not w.valid:
                self.connect_warnings.append(w.error or f"{w.configured_username or w.label or 'bot'}: login failed")

    def bot_descriptors(self) -> list[dict[str, Any]]:
        return [
            {
                "bot_id": w.bot_id,
                "name": w.username or w.configured_username or w.label or f"bot{w.index + 1}",
                "username": w.username,
                "label": w.label,
            }
            for w in self._live()
        ]

    def _live(self) -> list[DcWorker]:
        return [w for w in self.workers if w.valid and w.client is not None]

    def _worker_by_id(self, bot_id: str | int) -> DcWorker | None:
        target = str(bot_id)
        for w in self._live():
            if w.bot_id == target:
                return w
        return None

    # ------------------------------------------------------------------ errors
    def _translate(self, exc: Exception, *, upload: bool = False) -> PlatformError:
        if isinstance(exc, PlatformError):
            return exc
        if isinstance(exc, discord.RateLimited):
            return RateLimited("Discord rate limit", retry_after=retry_after_seconds(exc.retry_after))
        if isinstance(exc, discord.LoginFailure):
            return AuthError("Discord rejected the bot token.")
        if isinstance(exc, discord.Forbidden):
            if upload:
                return PlatformError(f"Discord refused the bot in this channel: {exc}", hard=True)
            return PlatformError(f"Discord refused access: {exc}", fatal=True)
        if isinstance(exc, discord.NotFound):
            if upload:
                return UploadRejected("Discord channel or message was not found.")
            return PlatformError("Discord channel not found or the bot cannot see it.", fatal=True)
        if isinstance(exc, discord.HTTPException):
            status = int(getattr(exc, "status", 0) or 0)
            retry: float | None = None
            response = getattr(exc, "response", None)
            if response is not None:
                headers = getattr(response, "headers", None) or {}
                if "Retry-After" in headers:
                    try:
                        retry = float(headers["Retry-After"])
                    except (TypeError, ValueError):
                        retry = None
            if status == 429:
                return RateLimited("Discord rate limit", retry_after=retry or 5.0)
            text = f"Discord HTTP {status}: {getattr(exc, 'text', str(exc))}"
            if upload and 400 <= status < 500 and status != 429:
                return UploadRejected(text)
            if status >= 500:
                return PlatformError(text)
            return PlatformError(text, fatal=True)
        if isinstance(exc, (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError, OSError)):
            return PlatformError(f"Discord network problem: {exc}")
        return PlatformError(f"Discord error: {exc}")

    # ------------------------------------------------------------------ channels
    async def _channel_for(self, worker: DcWorker, channel_id: int):
        cached = worker.channels.get(channel_id)
        if cached is not None:
            return cached
        channel = await worker.client.fetch_channel(channel_id)
        worker.channels[channel_id] = channel
        return channel

    async def _pick_channel(self, channel_id: int):
        last_exc: Exception | None = None
        for w in self._live():
            try:
                channel = await self._channel_for(w, channel_id)
                if not hasattr(channel, "history") or not hasattr(channel, "send"):
                    raise PlatformError("The Discord channel is not a text channel.", fatal=True)
                return w, channel
            except PlatformError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                continue
        if last_exc is not None:
            raise self._translate(last_exc)
        raise AuthError("No working Discord bots are connected.")

    def verify_channel(self, channel_id: str | int) -> dict[str, Any]:
        return self._runner.call(self._verify_channel_async(channel_id), timeout=60.0)

    async def _verify_channel_async(self, channel_id: str | int) -> dict[str, Any]:
        cid = _parse_channel_id(channel_id)
        worker, channel = await self._pick_channel(cid)
        guild = getattr(channel, "guild", None)
        return {
            "id": str(channel.id),
            "name": getattr(channel, "name", str(channel.id)),
            "guild_id": str(getattr(guild, "id", "")),
            "guild_name": getattr(guild, "name", ""),
            "filesize_limit": _guild_upload_limit(guild),
            "premium_tier": int(getattr(guild, "premium_tier", 0)),
            "bot_username": worker.username,
            "type": str(getattr(channel, "type", "text")),
        }

    # ------------------------------------------------------------------ scan
    def scan(self, channel_id: str | int, keyname: str, fingerprint: str) -> PlatformSide:
        return self._runner.call(self._scan_async(channel_id, keyname, fingerprint), timeout=1800.0)

    async def _scan_async(self, channel_id: str | int, keyname: str, fingerprint: str) -> PlatformSide:
        side = PlatformSide(platform="discord")
        try:
            cid = _parse_channel_id(channel_id)
        except PlatformError as exc:
            side.ok = False
            side.warning = str(exc)
            side.detail = "Discord unavailable"
            return side
        if not self._live():
            side.ok = False
            side.warning = "No working Discord bots are connected."
            side.detail = "Discord unavailable"
            return side
        try:
            worker, channel = await self._pick_channel(cid)
        except PlatformError as exc:
            side.ok = False
            side.warning = str(exc)
            side.detail = "Discord unavailable"
            return side

        guild = getattr(channel, "guild", None)
        channel_name = getattr(channel, "name", str(cid))
        side.extra.update(
            {
                "channel_name": channel_name,
                "channel_id": str(getattr(channel, "id", cid)),
                "guild_name": getattr(guild, "name", ""),
                "filesize_limit": _guild_upload_limit(guild),
            }
        )

        packets: dict[str, dict[str, PacketRef]] = {}
        entities: dict[str, EntityInfo] = {}
        messages_scanned = 0
        boundary_seen = False

        try:
            async for message in channel.history(limit=None, oldest_first=False):
                messages_scanned += 1
                texts = _message_texts(message)

                reset_found = None
                for text in texts:
                    notice = parse_reset_notice(text)
                    if notice is not None:
                        reset_found = notice
                        break
                if reset_found is not None:
                    if reset_found["key"] == keyname and reset_found["fp"] == fingerprint:
                        boundary_seen = True
                        break
                    continue

                caption = _packet_caption(message)
                if caption is None:
                    continue
                attachments = getattr(message, "attachments", None) or []
                for att in attachments:
                    filename = getattr(att, "filename", "") or ""
                    if not filename.lower().endswith(PACKET_EXT):
                        continue
                    parsed = parse_packet_message(filename, caption, keyname, fingerprint)
                    if parsed is None:
                        continue
                    pkt, meta = parsed
                    att_size = int(getattr(att, "size", 0) or 0)
                    if att_size and att_size != pkt.size:
                        continue
                    ref = PacketRef(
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
                        platform="discord",
                        message_id=message.id,
                        attachment_id=att.id,
                        url=att.url,
                        channel_id=str(channel.id),
                        owner_bot_id=int(worker.bot_id) if worker.bot_id.isdigit() else None,
                        owner_bot_username=worker.username,
                        order=int(message.id),
                    )
                    bucket = packets.setdefault(pkt.entity_id, {})
                    existing = bucket.get(ref.name)
                    if existing is None or ref.order > existing.order:
                        bucket[ref.name] = ref
                    if pkt.entity_id not in entities:
                        entities[pkt.entity_id] = EntityInfo(
                            entity_id=pkt.entity_id,
                            base=pkt.base,
                            ext=pkt.ext,
                            keyname=pkt.keyname,
                            display_name=str(meta["name"]),
                            kind=str(meta["kind"]),
                            total_parts=pkt.total,
                            original_size=int(meta["source_size"]),
                            part_size=pkt.size,
                            key_fingerprint=fingerprint,
                        )
        except Exception as exc:  # noqa: BLE001
            err = self._translate(exc)
            side.ok = False
            side.warning = f"Discord scan failed: {err}"
            side.detail = "Discord scan failed"
            side.messages_scanned = messages_scanned
            return side

        side.entities = entities
        side.packets = packets
        side.messages_scanned = messages_scanned
        side.manifest_loaded = True
        side.ok = True
        side.detail = (
            f"Discord #{channel_name}: {len(entities)} items, {side.packet_count()} packets "
            f"from {messages_scanned} messages."
        )
        if boundary_seen:
            side.detail += " Stopped at the current key reset notice."
        elif not entities:
            side.warning = "No OrbitVault packets for the current key were found in this Discord channel yet."
        return side

    # ------------------------------------------------------------------ upload
    def upload_packet(
        self,
        channel_id: str | int,
        bot_id: str,
        job: UploadJob,
        filename: str,
        caption: str,
        keyname: str,
        fingerprint: str,
    ) -> PacketRef:
        return self._runner.call(
            self._upload_packet_async(channel_id, bot_id, job, filename, caption, keyname, fingerprint),
            timeout=720.0,
        )

    async def _upload_packet_async(
        self,
        channel_id: str | int,
        bot_id: str,
        job: UploadJob,
        filename: str,
        caption: str,
        keyname: str,
        fingerprint: str,
    ) -> PacketRef:
        cid = _parse_channel_id(channel_id)
        worker = self._worker_by_id(bot_id)
        if worker is None:
            raise AuthError("Discord bot is not connected.")
        parsed = parse_packet_message(filename, caption, keyname, fingerprint)
        if parsed is None:
            raise UploadRejected("Refusing to upload: packet metadata does not match filename.")
        pkt, meta = parsed
        try:
            channel = await self._channel_for(worker, cid)
        except Exception as exc:  # noqa: BLE001
            raise self._translate(exc, upload=True)
        if not hasattr(channel, "send"):
            raise UploadRejected("The Discord channel is not a text channel.")
        try:
            file = discord.File(str(job.path), filename=filename, spoiler=False)
            embed = discord.Embed(title=EMBED_TITLE, description=caption, color=EMBED_COLOR)
            message = await channel.send(embed=embed, file=file)
        except Exception as exc:  # noqa: BLE001
            raise self._translate(exc, upload=True)
        attachments = getattr(message, "attachments", None) or []
        att = next((a for a in attachments if getattr(a, "filename", "") == filename), None)
        if att is None and attachments:
            att = attachments[0]
        if att is None:
            raise UploadRejected("Discord accepted the message but returned no attachment.")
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
            platform="discord",
            message_id=message.id,
            attachment_id=att.id,
            url=att.url,
            channel_id=str(channel.id),
            owner_bot_id=int(worker.bot_id) if worker.bot_id.isdigit() else None,
            owner_bot_username=worker.username,
            order=int(message.id),
        )

    # ------------------------------------------------------------------ download
    def download_packet(self, ref: PacketRef) -> bytes:
        return self._runner.call(self._download_packet_async(ref), timeout=720.0)

    async def _download_packet_async(self, ref: PacketRef) -> bytes:
        live = self._live()
        if not live:
            raise PlatformError("No working Discord bots are connected.", fatal=True)
        last_exc: Exception | None = None
        # Preferred: direct CDN URL from the freshly scanned attachment.
        if ref.url:
            for w in live:
                try:
                    data = await w.client.http.get_from_cdn(ref.url)
                    if data is not None:
                        return bytes(data)
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    continue
        # Fallback: re-fetch the message and read its attachment through the API.
        if ref.channel_id and ref.message_id is not None:
            try:
                channel = await self._channel_for(live[0], int(ref.channel_id))
                message = await channel.fetch_message(int(ref.message_id))
                att = None
                for candidate in getattr(message, "attachments", None) or []:
                    if ref.attachment_id is not None and candidate.id == ref.attachment_id:
                        att = candidate
                        break
                    if candidate.filename == ref.name:
                        att = candidate
                        break
                if att is not None:
                    data = await att.read()
                    return bytes(data)
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
        if last_exc is not None:
            err = self._translate(last_exc, upload=False)
            if isinstance(last_exc, (discord.NotFound, discord.Forbidden, discord.HTTPException)):
                raise PlatformError(f"Discord could not download packet {ref.name}: {err}", fatal=True)
            raise err
        raise PlatformError(f"Discord could not download packet {ref.name}.", fatal=True)

    # ------------------------------------------------------------------ notices
    def send_reset_notice(self, channel_id: str | int, text: str) -> dict[str, Any]:
        return self._runner.call(self._send_reset_async(channel_id, text), timeout=90.0)

    async def _send_reset_async(self, channel_id: str | int, text: str) -> dict[str, Any]:
        cid = _parse_channel_id(channel_id)
        worker, channel = await self._pick_channel(cid)
        try:
            message = await channel.send(content=text)
        except Exception as exc:  # noqa: BLE001
            raise self._translate(exc, upload=True)
        return {"message_id": message.id, "bot_id": worker.bot_id, "bot_username": worker.username}
