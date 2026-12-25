from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from orbitvault.config import AppConfig, load_state, temp_dir
from orbitvault.crypto import VaultCrypto
from orbitvault.engine import EngineError, OperationCancelled, VaultEngine
from orbitvault.packets import make_packet_name
from orbitvault.platforms.common import UploadRejected
from orbitvault.scheduler import AdaptiveScheduler
from orbitvault.tempguard import cleanup_stale_temp


def _attach_fakes(engine: VaultEngine, cfg: AppConfig, tg, dc) -> None:
    engine.tg = tg
    engine.dc = dc
    engine._built = True
    engine._enabled = {"telegram": True, "discord": dc is not None}
    engine._connect_errors = {"telegram": None, "discord": None}
    engine.tg_sched = AdaptiveScheduler(
        "telegram", [{"bot_id": "1", "name": "@fake_tg"}], window_seconds=60, max_messages=500, min_interval=0.0
    )
    engine.dc_sched = (
        AdaptiveScheduler("discord", [{"bot_id": "2", "name": "fake_dc"}], window_seconds=5, max_messages=500, min_interval=0.0)
        if dc is not None
        else None
    )


def _make_input(tmp_path: Path, size: int = 250_000) -> Path:
    path = tmp_path / "doc.txt"
    path.write_bytes(os.urandom(size))
    return path


def test_backup_scan_load_file_and_fresh_install(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path, 250_000)
    result = engine.backup([src], "file")
    assert result["packet_count"] == 3
    assert result["packet_size_limit"] == 100_000
    assert any("below 20 MB" in w for w in result["warnings"])
    assert counter_names(tg) >= 3 and len(dc.messages) == 3

    scanned = engine.scan()
    assert len(scanned["gallery"]) == 1
    item = scanned["gallery"][0]
    assert item["display_name"] == "doc.txt"
    assert item["tg_parts"] == 3 and item["dc_parts"] == 3
    assert item["tg_complete"] and item["dc_complete"] and item["can_load"]
    report = scanned["report"]
    assert report["has_differences"] is False
    assert report["resync_allowed"] is True
    assert report["tg_manifest_loaded"] is True

    loaded = engine.load_entity("doc.txt")
    assert Path(loaded["path"]).read_bytes() == src.read_bytes()
    assert loaded["sources"]["telegram"] + loaded["sources"]["discord"] == 3
    assert Path(loaded["session_dir"]).exists()
    engine.clear_loaded()
    assert not Path(loaded["session_dir"]).exists()

    # A fresh engine + fresh config object with the same data dir sees the vault from both platforms.
    cfg2 = AppConfig.load(cfg.data_dir)
    fresh = VaultEngine(cfg2, [].append if False else (lambda e: None))
    _attach_fakes(fresh, cfg2, tg, dc)
    fresh_scanned = fresh.scan()
    assert [g["display_name"] for g in fresh_scanned["gallery"]] == ["doc.txt"]
    assert fresh_scanned["gallery"][0]["tg_complete"] and fresh_scanned["gallery"][0]["dc_complete"]
    fresh_loaded = fresh.load_entity("doc.txt")
    assert Path(fresh_loaded["path"]).read_bytes() == src.read_bytes()
    fresh.shutdown()


def test_backup_folder_zip_and_load(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    folder = tmp_path / "Project Alpha"
    (folder / "nested" / "empty").mkdir(parents=True)
    (folder / "readme.txt").write_text("hello folder", encoding="utf-8")
    payload = os.urandom(250_000)
    (folder / "nested" / "data.bin").write_bytes(payload)
    result = engine.backup([folder], "folder")
    assert result["packet_count"] >= 2
    scanned = engine.scan()
    item = scanned["gallery"][0]
    assert item["display_name"] == "Project Alpha.zip"
    assert item["kind"] == "folder" and item["ext"] == "zip"
    loaded = engine.load_entity(item["entity_id"])
    out_dir = Path(loaded["path"])
    assert out_dir.is_dir()
    assert (out_dir / "readme.txt").read_text(encoding="utf-8") == "hello folder"
    assert (out_dir / "nested" / "data.bin").read_bytes() == payload
    assert (out_dir / "nested" / "empty").is_dir()
    engine.clear_loaded()


def test_scan_progress_and_fallback_load(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path)
    engine.backup([src], "file")
    # Remove one Discord packet -> gallery still loadable through Telegram, report shows difference.
    target = make_packet_name("doc", "txt", 2, 3, "vaultkey", 100_000 if False else 100_000, "aes-256-gcm")
    victim_idx = 1
    dc.messages.pop(victim_idx)
    scanned = engine.scan()
    item = scanned["gallery"][0]
    assert item["tg_parts"] == 3 and item["dc_parts"] == 2 and item["can_load"]
    assert scanned["report"]["packets_missing_on_discord"] == 1
    loaded = engine.load_entity("doc.txt")
    assert Path(loaded["path"]).read_bytes() == src.read_bytes()
    assert loaded["sources"]["telegram"] >= 1
    events = [e for e in engine.events if e.get("type") == "progress" and e.get("stage") == "load"]
    assert any(e["mode"] == "determinate" and e["done"] == e["total"] == 3 for e in events)
    engine.clear_loaded()


def test_resync_both_directions(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path)
    engine.backup([src], "file")
    assert engine.resync()["copied"] == 0

    # 1) Lose one Discord copy -> resync copies it from Telegram.
    removed = dc.messages.pop(1)
    scanned = engine.scan()
    assert scanned["report"]["packets_missing_on_discord"] == 1
    assert scanned["report"]["packets_missing_on_telegram"] == 0
    copied = engine.resync()
    assert copied["copied"] == 1 and copied["to_discord"] == 1 and copied["to_telegram"] == 0
    clean = engine.scan()
    assert clean["report"]["has_differences"] is False
    assert clean["gallery"][0]["dc_complete"] and clean["gallery"][0]["tg_complete"]

    # 2) Lose one Telegram manifest entry -> resync copies it from Discord and updates the index.
    manifest_packets = tg.manifest["packets"]
    victim = next(p for p in manifest_packets if p["name"].startswith("doc_002_of_003"))
    tg.packets.pop(victim["file_id"], None)
    tg.manifest["packets"] = [p for p in manifest_packets if p["name"] != victim["name"]]
    before_rev = tg.manifest["revision"]
    scanned2 = engine.scan()
    assert scanned2["report"]["packets_missing_on_telegram"] == 1
    assert scanned2["report"]["packets_missing_on_discord"] == 0
    copied2 = engine.resync()
    assert copied2["copied"] == 1 and copied2["to_telegram"] == 1 and copied2["to_discord"] == 0
    assert tg.manifest["revision"] == before_rev + 1
    final = engine.scan()
    assert final["report"]["has_differences"] is False
    loaded = engine.load_entity("doc.txt")
    assert Path(loaded["path"]).read_bytes() == src.read_bytes()
    engine.clear_loaded()


def test_backup_retries_after_rate_limit(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path, 150_000)
    dc.fail_next = 1
    result = engine.backup([src], "file")
    assert result["packet_count"] == 2
    assert len(dc.messages) == 2
    scan = engine.scan()
    assert scan["report"]["has_differences"] is False


def test_backup_only_telegram(tmp_path):
    from tests.conftest import make_engine
    engine, cfg, tg, dc = make_engine(tmp_path, with_discord=False)
    src = _make_input(tmp_path, 160_000)
    result = engine.backup([src], "file")
    assert result["packet_size_limit"] == 20_000_000
    assert result["platforms"] == {"telegram": True, "discord": False}
    scanned = engine.scan()
    assert scanned["report"]["resync_allowed"] is False
    assert scanned["gallery"][0]["tg_complete"] and not scanned["gallery"][0]["dc_complete"]
    loaded = engine.load_entity("doc.txt")
    assert Path(loaded["path"]).read_bytes() == src.read_bytes()
    engine.shutdown()


def test_backup_uses_20mb_packets_with_discord_default_limit(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    dc.filesize_limit = 20 * 1024 * 1024
    src = _make_input(tmp_path, 150_000)
    result = engine.backup([src], "file")
    assert result["packet_size_limit"] == 20_000_000
    assert not result["warnings"]
    assert len(dc.messages) == 1 and len(tg.packets) == 1


def test_active_backup_temp_survives_stale_cleanup(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path, 250_000)
    started = threading.Event()
    release = threading.Event()
    original = tg.upload_packet

    def blocked_upload(*args, **kwargs):
        started.set()
        assert release.wait(5.0)
        return original(*args, **kwargs)

    tg.upload_packet = blocked_upload
    outcome: dict[str, object] = {}
    errors: list[BaseException] = []

    def run() -> None:
        try:
            outcome["result"] = engine.backup([src], "file")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    assert started.wait(5.0)
    resume_root = cfg.data_dir / "resume"
    workdirs = [p for p in resume_root.iterdir() if p.is_dir() and p.name.startswith("backup-")]
    assert len(workdirs) == 1
    assert (workdirs[0] / ".orbitvault-active.lock").exists()
    cleanup_stale_temp(cfg.data_dir)
    assert workdirs[0].exists()
    assert any(workdirs[0].rglob("*.ovp"))
    release.set()
    thread.join(10.0)
    assert not thread.is_alive()
    assert not errors
    assert outcome["result"]["packet_count"] == 3  # type: ignore[index]
    assert engine.get_resume_info() is None
    assert not resume_root.exists()


def test_engine_construction_leaves_temp_files_alone(tmp_path):
    cfg = AppConfig(data_dir=tmp_path / "data")
    stale = temp_dir(cfg.data_dir) / "backup-stale"
    stale.mkdir(parents=True)
    marker = stale / "packet.ovp"
    marker.write_bytes(b"x")
    engine = VaultEngine(cfg)
    assert marker.exists()
    engine.shutdown()


def test_telegram_rejection_does_not_stop_discord_uploads(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path, 250_000)

    def reject(*args, **kwargs):
        raise UploadRejected("Could not read packet missing.ovp: [Errno 2] No such file or directory")

    tg.upload_packet = reject
    original_dc = dc.upload_packet

    def slow_dc(*args, **kwargs):
        time.sleep(0.05)
        return original_dc(*args, **kwargs)

    dc.upload_packet = slow_dc
    with pytest.raises(EngineError, match="Telegram rejected an upload"):
        engine.backup([src], "file")
    assert len(dc.messages) == 3
    assert tg.manifest is None
    assert load_state(cfg.data_dir)["revision"] == 0


def test_cancel_stops_uploads_on_both_platforms(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path, 250_000)
    entered = threading.Event()
    release = threading.Event()
    count = 0
    lock = threading.Lock()
    original_tg = tg.upload_packet
    original_dc = dc.upload_packet

    def blocker(original):
        def wrapped(*args, **kwargs):
            nonlocal count
            with lock:
                count += 1
                if count >= 2:
                    entered.set()
            assert release.wait(5.0)
            return original(*args, **kwargs)

        return wrapped

    tg.upload_packet = blocker(original_tg)
    dc.upload_packet = blocker(original_dc)
    outcome: list[BaseException] = []

    def run() -> None:
        try:
            engine.backup([src], "file")
        except BaseException as exc:  # noqa: BLE001
            outcome.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    assert entered.wait(5.0)
    engine.cancel()
    release.set()
    thread.join(10.0)
    assert not thread.is_alive()
    assert len(outcome) == 1 and isinstance(outcome[0], OperationCancelled)
    assert len(dc.messages) <= 1 and len(tg.packets) <= 1
    assert tg.manifest is None


def test_key_reset_forgets_old_backups_and_sets_new_key(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src1 = _make_input(tmp_path)
    engine.backup([src1], "file")
    old_key = engine.config.key_name
    old_fp = engine.config.key_fingerprint

    with pytest.raises(EngineError):
        engine.reset_key(cfg.key_name, cfg.key_passphrase, cfg.key_passphrase)

    reset = engine.reset_key("fresh key", "brand-new-passphrase", "brand-new-passphrase")
    assert reset["key_name"] == "fresh-key" and reset["fingerprint"] != old_fp
    assert cfg.key_name == "fresh-key" and cfg.key_fingerprint == reset["fingerprint"]
    assert tg.notices and dc.notices
    assert "ORBITVAULT_KEY_RESET" in tg.notices[-1] and "fresh-key" in tg.notices[-1]
    assert "brand-new-passphrase" not in tg.notices[-1] and "brand-new-passphrase" not in dc.notices[-1]
    state = load_state(cfg.data_dir)
    assert state["tg"]["manifest"] is None and state["revision"] == 0

    empty = engine.scan()
    assert empty["gallery"] == []
    assert empty["report"]["total_entities"] == 0

    src2 = tmp_path / "new.txt"
    src2.write_bytes(b"new content after reset")
    engine.backup([src2], "file")
    scanned = engine.scan()
    assert [g["entity_id"] for g in scanned["gallery"]] == ["new.txt"]
    assert scanned["gallery"][0]["tg_complete"] and scanned["gallery"][0]["dc_complete"]
    loaded = engine.load_entity("new.txt")
    assert Path(loaded["path"]).read_bytes() == b"new content after reset"
    with pytest.raises(EngineError):
        engine.load_entity("doc.txt")
    engine.shutdown()


def test_resync_refuses_packets_larger_than_discord_limit(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    dc.filesize_limit = 20_000_000  # both use 20 MB packets
    src = _make_input(tmp_path, 150_000)
    engine.backup([src], "file")
    dc.filesize_limit = 100_000  # Discord now reports a small limit and one copy is missing
    dc.messages.pop(0)
    with pytest.raises(EngineError) as info:
        engine.resync()
    assert "larger than Discord's" in str(info.value)


def test_upload_uses_all_bots_in_parallel(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    engine.tg_sched = AdaptiveScheduler(
        "telegram",
        [{"bot_id": "1", "name": "bot-one"}, {"bot_id": "2", "name": "bot-two"}, {"bot_id": "3", "name": "bot-three"}],
        window_seconds=60, max_messages=100, min_interval=0.0,
    )
    barrier = threading.Barrier(3)
    broken = threading.Event()
    upload_lock = threading.Lock()
    seen_bots: set[str] = set()
    seen_lock = threading.Lock()
    original = tg.upload_packet

    def parallel_upload(chat_id, bot_id, job, filename, caption, keyname, fp):
        with seen_lock:
            seen_bots.add(str(bot_id))
        try:
            barrier.wait(timeout=5.0)
        except threading.BrokenBarrierError:
            broken.set()
        with upload_lock:
            return original(chat_id, bot_id, job, filename, caption, keyname, fp)

    tg.upload_packet = parallel_upload
    src = _make_input(tmp_path, 250_000)
    result = engine.backup([src], "file")
    assert result["packet_count"] == 3
    assert not broken.is_set()
    assert seen_bots == {"1", "2", "3"}
    assert {ref.owner_bot_id for ref, _blob in tg.packets.values()} == {1, 2, 3}
    assert engine.tg_sched.platform_status()["role"] == "parallel"


def test_encryption_runs_parallel_and_keeps_packet_order(tmp_path, engine_env, monkeypatch):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path, 150_000)
    original = VaultCrypto.encrypt_bytes
    barrier = threading.Barrier(2)
    broken = threading.Event()
    seen_lock = threading.Lock()
    thread_names: set[str] = set()

    def parallel_encrypt(self, plaintext):
        with seen_lock:
            thread_names.add(threading.current_thread().name)
        try:
            barrier.wait(timeout=5.0)
        except threading.BrokenBarrierError:
            broken.set()
        return original(self, plaintext)

    monkeypatch.setattr(VaultEngine, "_encrypt_worker_count", staticmethod(lambda: 2))
    monkeypatch.setattr(VaultCrypto, "encrypt_bytes", parallel_encrypt)
    result = engine.backup([src], "file")
    assert result["packet_count"] == 2
    assert not broken.is_set()
    assert len(thread_names) == 2
    assert all(name.startswith("orbitvault-encrypt") for name in thread_names)
    loaded = engine.load_entity("doc.txt")
    assert Path(loaded["path"]).read_bytes() == src.read_bytes()
    engine.clear_loaded()


def test_backup_progress_reports_exact_phase_percentages(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    folder = tmp_path / "Quarterly Docs"
    folder.mkdir()
    (folder / "note.txt").write_text("progress check", encoding="utf-8")
    (folder / "payload.bin").write_bytes(os.urandom(250_000))
    result = engine.backup([folder], "folder")
    packets = int(result["packet_count"])
    assert packets >= 3
    events = [
        e for e in engine.events
        if e.get("type") == "progress" and e.get("stage") == "backup"
    ]
    for event in events:
        if event.get("mode") == "determinate" and int(event.get("total") or 0) > 0:
            expected = max(0, min(100, int(event["done"]) * 100 // int(event["total"])))
            assert event.get("percent") == expected

    def phase(platform: str, name: str) -> list[dict]:
        return [
            e for e in events
            if e.get("platform") == platform and e.get("phase") == name and e.get("mode") == "determinate"
        ]

    for platform in ("telegram", "discord"):
        packing = phase(platform, "packing")
        assert packing and packing[0]["done"] == 0 and packing[-1]["percent"] == 100
        assert [e["done"] for e in packing] == sorted(e["done"] for e in packing)
        encrypt = phase(platform, "encrypt")
        assert encrypt and encrypt[0]["done"] == 0 and encrypt[0]["percent"] == 0
        assert encrypt[-1]["done"] == encrypt[-1]["total"] and encrypt[-1]["percent"] == 100
        assert all(e["unit"] == "bytes" for e in encrypt)
        assert [e["done"] for e in encrypt] == sorted(e["done"] for e in encrypt)
        upload = phase(platform, "upload")
        assert upload[0]["done"] == 0 and upload[0]["total"] == packets
        assert upload[-1]["done"] == packets and upload[-1]["percent"] == 100
        assert all(e["unit"] == "packets" for e in upload)
        assert [e["done"] for e in upload] == sorted(e["done"] for e in upload)

    index = phase("telegram", "index")
    assert [e["done"] for e in index] == [0, 1, 2, 3]
    assert all(e["total"] == 3 and e["unit"] == "steps" for e in index)
    assert [e["percent"] for e in index] == [0, 33, 66, 100]
    assert not phase("discord", "index")


def _fail_telegram_after_first(tg) -> None:
    original = tg.upload_packet
    calls = 0

    def wrapped(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls > 1:
            raise UploadRejected("simulated Telegram outage")
        return original(*args, **kwargs)

    tg.upload_packet = wrapped
    tg._original_upload_packet = original  # type: ignore[attr-defined]


def test_failed_backup_resumes_missing_packets_without_duplicates(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path, 250_000)
    _fail_telegram_after_first(tg)
    original_dc = dc.upload_packet

    def slow_dc(*args, **kwargs):
        time.sleep(0.05)
        return original_dc(*args, **kwargs)

    dc.upload_packet = slow_dc

    with pytest.raises(EngineError, match="Telegram rejected an upload") as info:
        engine.backup([src], "file")

    details = info.value.details
    assert details is not None and details["resumable"] is True
    assert details["done"] == {"telegram": 1, "discord": 3}
    assert details["total"] == 3
    assert "simulated Telegram outage" in details["errors"]["telegram"]
    resume = engine.get_resume_info()
    assert resume is not None and resume["done"] == {"telegram": 1, "discord": 3}
    assert tg.manifest is None
    assert load_state(cfg.data_dir)["revision"] == 0
    assert len(tg.packets) == 1 and len(dc.messages) == 3

    tg.upload_packet = tg._original_upload_packet  # type: ignore[attr-defined]
    result = engine.resume_backup()
    assert result["ok"] is True and result["resumed"] is True
    assert result["packet_count"] == 3
    assert len(tg.packets) == 3
    assert len(dc.messages) == 3
    assert engine.get_resume_info() is None
    assert not (cfg.data_dir / "resume").exists()
    assert load_state(cfg.data_dir)["revision"] == 1

    scanned = engine.scan()
    item = scanned["gallery"][0]
    assert item["tg_complete"] and item["dc_complete"] and item["can_load"]
    assert scanned["report"]["has_differences"] is False
    loaded = engine.load_entity("doc.txt")
    assert Path(loaded["path"]).read_bytes() == src.read_bytes()
    engine.clear_loaded()


def test_resume_survives_engine_restart(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path, 250_000)
    _fail_telegram_after_first(tg)
    with pytest.raises(EngineError) as info:
        engine.backup([src], "file")
    assert info.value.details is not None
    engine.shutdown()

    tg.upload_packet = tg._original_upload_packet  # type: ignore[attr-defined]
    tg.connected = True
    dc.connected = True
    cfg2 = AppConfig.load(cfg.data_dir)
    events: list[dict] = []
    fresh = VaultEngine(cfg2, events.append)
    _attach_fakes(fresh, cfg2, tg, dc)
    resume = fresh.get_resume_info()
    assert resume is not None and resume["done"]["telegram"] == 1
    assert resume["done"]["discord"] == 3

    result = fresh.resume_backup()
    assert result["ok"] is True and result["resumed"] is True
    assert len(tg.packets) == 3 and len(dc.messages) == 3
    assert fresh.get_resume_info() is None
    assert not (cfg.data_dir / "resume").exists()
    loaded = fresh.load_entity("doc.txt")
    assert Path(loaded["path"]).read_bytes() == src.read_bytes()
    fresh.clear_loaded()
    fresh.shutdown()


def test_resume_keeps_saved_progress_when_platform_is_unavailable(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path, 250_000)
    _fail_telegram_after_first(tg)
    with pytest.raises(EngineError):
        engine.backup([src], "file")

    tg.upload_packet = tg._original_upload_packet  # type: ignore[attr-defined]
    tg.connected = False
    with pytest.raises(EngineError, match="Cannot resume yet") as info:
        engine.resume_backup()
    assert info.value.details is not None and info.value.details["resumable"] is True
    assert engine.get_resume_info()["done"] == {"telegram": 1, "discord": 3}
    assert len(tg.packets) == 1 and len(dc.messages) == 3

    tg.connected = True
    result = engine.resume_backup()
    assert result["resumed"] is True
    assert len(tg.packets) == 3 and len(dc.messages) == 3
    assert engine.get_resume_info() is None


def test_cancelling_resume_keeps_progress_for_next_resume(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path, 250_000)
    _fail_telegram_after_first(tg)
    with pytest.raises(EngineError):
        engine.backup([src], "file")

    original = tg._original_upload_packet  # type: ignore[attr-defined]

    def upload_then_cancel(*args, **kwargs):
        ref = original(*args, **kwargs)
        engine.cancel()
        return ref

    tg.upload_packet = upload_then_cancel
    with pytest.raises(OperationCancelled) as info:
        engine.resume_backup()
    assert info.value.details is not None and info.value.details["resumable"] is True
    assert engine.get_resume_info()["done"] == {"telegram": 2, "discord": 3}
    assert len(tg.packets) == 2 and len(dc.messages) == 3
    assert tg.manifest is None

    tg.upload_packet = original
    result = engine.resume_backup()
    assert result["resumed"] is True
    assert len(tg.packets) == 3 and len(dc.messages) == 3
    assert engine.get_resume_info() is None


def test_new_backup_discards_pending_resume(tmp_path, engine_env):
    engine, cfg, tg, dc = engine_env
    src = _make_input(tmp_path, 250_000)
    _fail_telegram_after_first(tg)
    with pytest.raises(EngineError):
        engine.backup([src], "file")
    assert engine.get_resume_info() is not None

    tg.upload_packet = tg._original_upload_packet  # type: ignore[attr-defined]
    result = engine.backup([src], "file")
    assert result["ok"] is True
    assert engine.get_resume_info() is None
    assert not (cfg.data_dir / "resume").exists()


def counter_names(tg) -> int:
    return len(tg.packets)
