from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from orbitvault.config import AppConfig, load_state, reset_state, save_state, temp_dir
from orbitvault.constants import ENCRYPTION_METHOD, PACKET_CAPTION_HEADER
from orbitvault.crypto import (
    CryptoError,
    DecryptionError,
    VaultCrypto,
    normalize_key_name,
    protect_secret,
    unprotect_secret,
)
from orbitvault.gallery import build_gallery, plan_resync
from orbitvault.models import EntityInfo, PacketRef, PlatformSide
from orbitvault.platforms.discord import _guild_upload_limit
from orbitvault.packets import (
    build_caption,
    build_reset_notice,
    make_packet_name,
    parse_caption,
    parse_packet_message,
    parse_packet_name,
    parse_reset_notice,
    safe_fs_component,
    sanitize_base,
)
from orbitvault.scheduler import AcquireCancelled, AdaptiveScheduler, SchedulerExhausted
from orbitvault.tempguard import TempLease, cleanup_stale_temp, is_temp_dir_active


def test_key_normalization_and_crypto_roundtrip():
    assert normalize_key_name(" My Vault_1 ") == "My-Vault-1"
    with pytest.raises(ValueError):
        normalize_key_name("___")
    c1 = VaultCrypto.create("My Vault", "correct horse battery")
    c2 = VaultCrypto.create("My_Vault", "correct horse battery")
    assert c1.key_name == c2.key_name
    assert c1.fingerprint == c2.fingerprint
    blob = c1.encrypt_bytes(b"hello orbit")
    assert c1.decrypt_bytes(blob) == b"hello orbit"
    with pytest.raises(DecryptionError):
        c2.decrypt_bytes(b"x" + blob[1:])
    other = VaultCrypto.create("My Vault", "different passphrase")
    with pytest.raises(DecryptionError):
        other.decrypt_bytes(blob)
    empty = c1.encrypt_bytes(b"")
    assert c1.decrypt_bytes(empty) == b""
    assert len(empty) == 28


def test_dpapi_secret_roundtrip():
    protected = protect_secret("super-secret-token")
    assert protected and "super-secret-token" not in protected
    assert unprotect_secret(protected) == "super-secret-token"


def test_packet_name_roundtrip_and_rejects():
    name = make_packet_name("my_photo", "png", 3, 12, "my-key", 9_500_028, ENCRYPTION_METHOD)
    assert name == "my_photo_003_of_012_my-key_png_aes-256-gcm_9500028.ovp"
    parsed = parse_packet_name(name)
    assert parsed is not None
    assert (parsed.base, parsed.part, parsed.total, parsed.keyname, parsed.ext, parsed.size) == (
        "my_photo", 3, 12, "my-key", "png", 9_500_028
    )
    assert parsed.entity_id == "my_photo.png"
    for bad in [
        "",
        name[:-4] + ".txt",
        "nodigits_of_3_key_png_aes-256-gcm_100.ovp",
        "a_0_of_3_key_png_aes-256-gcm_100.ovp",
        "a_4_of_3_key_png_aes-256-gcm_100.ovp",
        "a_1_of_3_ke_y_png_aes-256-gcm_100.ovp",
    ]:
        assert parse_packet_name(bad) is None


def test_caption_and_reset_notice_roundtrip():
    c = VaultCrypto.create("vaultkey", "long-enough-pass")
    name = make_packet_name("budget", "pdf", 2, 3, "vaultkey", 5000, ENCRYPTION_METHOD)
    pkt = parse_packet_name(name)
    caption = build_caption(
        base=pkt.base, ext=pkt.ext, keyname=pkt.keyname, part=pkt.part, total=pkt.total,
        method=pkt.method, size=pkt.size, display_name="Q3 Budget.pdf", kind="file",
        source_size=12000, fingerprint=c.fingerprint,
    )
    assert caption.startswith(PACKET_CAPTION_HEADER)
    parsed = parse_packet_message(name, caption, "vaultkey", c.fingerprint)
    assert parsed is not None
    assert parsed[1]["name"] == "Q3 Budget.pdf"
    assert parse_packet_message(name, caption, "vaultkey", "wrongfingerprint") is None
    assert parse_caption("random text") is None

    notice = build_reset_notice("newkey", "abcdef123456")
    assert "ORBITVAULT_KEY_RESET" in notice
    assert parse_reset_notice(notice) == {"key": "newkey", "fp": "abcdef123456"}
    assert parse_reset_notice("hello ORBITVAULT_KEY_RESET") is None


def test_filesystem_name_safety():
    assert safe_fs_component("CON") == "_CON"
    assert safe_fs_component('a/b:c*?.txt') == "a_b_c_.txt"
    assert sanitize_base("  My  Folder/name... ") == "My_Folder_name"


def test_config_persists_protected_and_merges_public(tmp_path):
    cfg = AppConfig(data_dir=tmp_path)
    cfg.telegram_chat_id = "-100123"
    cfg.discord_channel_id = "456"
    cfg.telegram_bots = [cfg.telegram_bots[0]] if False else []
    from orbitvault.config import BotConfig
    cfg.telegram_bots = [BotConfig(username="mybot", token="tg-token-123", label="TG")]
    cfg.discord_bots = [BotConfig(username="dcbot", token="dc-token-456", label="DC")]
    cfg.set_key("My Key", "passphrase-123")
    cfg.save()
    raw = (tmp_path / "config.json").read_text(encoding="utf-8")
    assert "tg-token-123" not in raw and "dc-token-456" not in raw and "passphrase-123" not in raw
    loaded = AppConfig.load(tmp_path)
    assert loaded.telegram_bots[0].token == "tg-token-123"
    assert loaded.discord_bots[0].token == "dc-token-456"
    assert loaded.key_passphrase == "passphrase-123"
    assert loaded.crypto() is not None
    public = loaded.public()
    assert "token" not in str(public).lower().replace("tokens", "")
    assert public["key_name"] == "My-Key"

    public["telegram_bots"] = [{"username": "mybot", "label": "TG", "token": ""}]
    public["discord_bots"] = [{"username": "dcbot", "label": "DC", "token": ""}]
    public["telegram_chat_id"] = "-100999"
    loaded.apply_public(public)
    assert loaded.telegram_bots[0].token == "tg-token-123"
    assert loaded.discord_bots[0].token == "dc-token-456"
    assert loaded.telegram_chat_id == "-100999"
    assert loaded.crypto().fingerprint == cfg.crypto().fingerprint


def test_state_reset_clears_temp(tmp_path):
    state = load_state(tmp_path)
    state["revision"] = 7
    save_state(tmp_path, state)
    work = temp_dir(tmp_path) / "junk"
    work.mkdir(parents=True)
    (work / "x.bin").write_bytes(b"x")
    assert load_state(tmp_path)["revision"] == 7
    fresh = reset_state(tmp_path)
    assert fresh["revision"] == 0
    assert not work.exists()


def test_cleanup_stale_temp_skips_active_workdir(tmp_path):
    active = temp_dir(tmp_path) / "backup-active"
    stale = temp_dir(tmp_path) / "backup-stale"
    lease = TempLease(active)
    with lease:
        (active / "packet.ovp").write_bytes(b"active")
        stale.mkdir(parents=True)
        (stale / "packet.ovp").write_bytes(b"stale")
        assert is_temp_dir_active(active) is True
        cleanup_stale_temp(tmp_path)
        assert (active / "packet.ovp").exists()
        assert not stale.exists()
    assert is_temp_dir_active(active) is False
    cleanup_stale_temp(tmp_path)
    assert not active.exists()


def _side(platform, entities, packets):
    side = PlatformSide(platform=platform)
    for info in entities:
        side.entities[info.entity_id] = info
    for ref in packets:
        side.packets.setdefault(ref.entity_id, {})[ref.name] = ref
    return side


def _fake_ref(eid="doc.txt", part=1, total=2, platform="telegram", order=1):
    base, ext = eid.rsplit(".", 1)
    name = make_packet_name(base, ext, part, total, "key", 1000, ENCRYPTION_METHOD)
    return PacketRef(
        name=name, entity_id=eid, base=base, ext=ext, keyname="key", part=part, total=total,
        method=ENCRYPTION_METHOD, size=1000, display_name="doc.txt", kind="file",
        source_size=5000, fingerprint="fp", platform=platform,
        message_id=order, file_id="f" if platform == "telegram" else None,
        attachment_id=order if platform == "discord" else None,
        url="u" if platform == "discord" else None, channel_id="c", order=order,
    )


def test_gallery_and_resync_plan():
    info = EntityInfo("doc.txt", "doc", "txt", "key", "doc.txt", "file", 2, 5000, 1000, "fp")
    tg = _side("telegram", [info], [_fake_ref(part=1, platform="telegram", order=1)])
    dc = _side("discord", [info], [_fake_ref(part=2, platform="discord", order=2)])
    gallery, report = build_gallery(tg, dc)
    assert len(gallery) == 1
    g = gallery[0]
    assert (g.tg_parts, g.dc_parts, g.union_parts, g.tg_complete, g.dc_complete, g.can_load) == (1, 1, 2, False, False, True)
    assert report["has_differences"] is True
    assert report["packets_missing_on_telegram"] == 1 and report["packets_missing_on_discord"] == 1
    assert report["resync_allowed"] is True
    to_tg, to_dc = plan_resync(tg, dc)
    assert len(to_tg) == 1 and len(to_dc) == 1
    both = _side("telegram", [info], [_fake_ref(part=1), _fake_ref(part=2)])
    dc_full = _side("discord", [info], [_fake_ref(part=1, platform="discord"), _fake_ref(part=2, platform="discord")])
    _, clean = build_gallery(both, dc_full)
    assert clean["has_differences"] is False
    assert clean["total_entities"] == 1
    assert plan_resync(both, dc_full) == ([], [])
    tg.available = False
    _, disabled = build_gallery(tg, dc)
    assert disabled["resync_allowed"] is False


def test_discord_guild_upload_limit_uses_current_default():
    twenty_mib = 20 * 1024 * 1024
    assert _guild_upload_limit(SimpleNamespace(filesize_limit=10 * 1024 * 1024, premium_tier=0)) == twenty_mib
    assert _guild_upload_limit(SimpleNamespace(filesize_limit=10 * 1024 * 1024, premium_tier=1)) == twenty_mib
    assert _guild_upload_limit(SimpleNamespace(filesize_limit=50 * 1024 * 1024, premium_tier=2)) == 50 * 1024 * 1024
    assert _guild_upload_limit(SimpleNamespace(filesize_limit=100 * 1024 * 1024, premium_tier=3)) == 100 * 1024 * 1024
    assert _guild_upload_limit(None) == twenty_mib


def test_scheduler_parallel_dispatch_cooldown_and_exhaustion():
    clock = lambda: 100.0
    sch = AdaptiveScheduler(
        "telegram",
        [{"bot_id": "1", "name": "alpha"}, {"bot_id": "2", "name": "beta"}],
        window_seconds=60, max_messages=10, min_interval=0.0, clock=clock,
    )
    first, _ = sch.acquire()
    second, _ = sch.acquire()
    assert {first, second} == {"1", "2"}
    snapshot = {item["bot_id"]: item for item in sch.snapshot()}
    assert all(item["busy"] and not item["available"] for item in snapshot.values())
    assert snapshot["1"]["role"] == "parallel" and snapshot["2"]["role"] == "parallel"
    sch.record_success(first, 0.5)
    sch.record_success(second, 0.4)
    state = sch.platform_status()
    assert state["role"] == "parallel" and state["healthy"] == 2 and state["active"] == 0
    assert state["capacity"] == 20 and state["recent_messages"] == 2

    sch.record_failure("1", "limited", cooldown=30)
    during, _ = sch.acquire()
    assert during == "2"
    assert sch.platform_status()["active"] == 1
    sch.record_success("2", 0.3)
    state = sch.platform_status()
    assert state["healthy"] == 1 and state["active"] == 0

    sch.record_failure("1", "dead", hard=True)
    sch.record_failure("2", "dead", hard=True)
    with pytest.raises(SchedulerExhausted):
        sch.acquire()
    assert sch.platform_status()["role"] == "offline"
    sch.close()


def test_scheduler_per_bot_windows_and_shared_channel_limit():
    clock = lambda: 100.0
    per_bot = AdaptiveScheduler(
        "telegram",
        [{"bot_id": "1", "name": "alpha"}, {"bot_id": "2", "name": "beta"}],
        window_seconds=60, max_messages=1, min_interval=0.0, clock=clock,
    )
    one, _ = per_bot.acquire()
    per_bot.record_success(one, 0.1)
    two, _ = per_bot.acquire()
    assert {one, two} == {"1", "2"}
    per_bot.record_success(two, 0.1)
    state = per_bot.platform_status()
    assert state["capacity"] == 2 and state["recent_messages"] == 2
    per_bot.close()

    now = [100.0]
    shared = AdaptiveScheduler(
        "discord",
        [{"bot_id": "1", "name": "alpha"}, {"bot_id": "2", "name": "beta"}],
        window_seconds=5, max_messages=1, min_interval=0.0, shared_limits=True,
        clock=lambda: now[0],
    )
    first, _ = shared.acquire()
    shared.record_success(first, 0.1)
    result: dict[str, str] = {}

    def waiter() -> None:
        result["bot"], _ = shared.acquire()

    thread = threading.Thread(target=waiter, daemon=True)
    thread.start()
    time.sleep(0.15)
    assert thread.is_alive()
    now[0] += 6.0
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    assert result["bot"] in {"1", "2"}
    shared.close()
