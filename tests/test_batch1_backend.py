"""Batch 1: status normalization, no auto-purge, ownership, raw preview,
cache-busting, cancel/heartbeat, auth hardening, cache cleanup, fonts, jobs API.
Hermetic — temp DB/paths, no ffmpeg/network required.
"""

import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import auth, config, storage

FONT_FILES = [
    "Montserrat-ExtraBold.ttf",
    "Poppins-Black.ttf",
    "Anton-Regular.ttf",
    "Bangers-Regular.ttf",
    "Inter-Bold.ttf",
    "PlusJakartaSans-ExtraBold.ttf",
]


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    dbp = tmp_path / "app.db"
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    # Deterministic no-token open mode unless a test opts into sessions.
    monkeypatch.setattr(config, "APP_TOKEN", "")
    monkeypatch.delenv("SPECTRE_PERSONAL", raising=False)
    monkeypatch.delenv("SPECTRE_ALLOW_REGISTER", raising=False)
    for d in (config.UPLOAD_DIR, config.OUTPUT_DIR, config.WORK_DIR):
        d.mkdir(parents=True, exist_ok=True)
    storage.init_db()
    yield


@pytest.fixture()
def client():
    from app.web import app
    c = TestClient(app)
    yield c
    c.cookies.clear()


# ---- 1. Status normalization ------------------------------------------------

def test_normalize_status_maps_queue_vocabulary():
    assert storage.normalize_status("succeeded") == "done"
    assert storage.normalize_status("leased") == "running"
    for already in ("queued", "running", "done", "failed", "canceled"):
        assert storage.normalize_status(already) == already


def test_job_endpoints_emit_canonical_status(client):
    job = storage.create_job(source_type="url", source_name="norm", source_url="https://x")
    storage.update_job(job.id, status="succeeded")
    assert client.get(f"/api/jobs/{job.id}").json()["status"] == "done"
    listed = client.get("/api/jobs").json()
    item = next(j for j in listed if j["id"] == job.id)
    assert item["status"] == "done"


# ---- 2. No automatic purge -------------------------------------------------

def test_history_does_not_delete_failed_job(client):
    failed = storage.create_job(source_type="url", source_name="broken", source_url="https://x")
    storage.update_job(failed.id, status=storage.JOB_FAILED, stage="failed", error="boom")

    assert client.get("/history").status_code == 200
    assert client.get("/api/history").status_code == 200

    # Still in the DB after the history read...
    assert storage.get_job(failed.id) is not None
    # ...but excluded from the listing.
    assert failed.id not in [s["id"] for s in client.get("/api/history").json()]

    # Explicit purge is the only deletion path.
    res = client.post("/api/jobs/purge-failed")
    assert res.status_code == 200
    assert res.json()["purged"] >= 1
    assert storage.get_job(failed.id) is None


# ---- 3. Ownership ----------------------------------------------------------

def test_cross_user_cannot_access_or_delete(client):
    user_a = auth.create_user("owner_a", "password1")
    user_b = auth.create_user("owner_b", "password1")
    job = storage.create_job(source_type="file", source_name="A secret", user_id=user_a.id)
    clip = storage.Clip(id="clipa", job_id=job.id, idx=0, start_s=0.0, end_s=10.0)
    storage.replace_clips(job.id, [clip])

    client.cookies.set("session", auth.create_session(user_b.id))
    assert client.get(f"/api/jobs/{job.id}").status_code == 404
    assert job.id not in [j["id"] for j in client.get("/api/jobs").json()]
    assert job.id not in [s["id"] for s in client.get("/api/history").json()]
    assert client.post(f"/api/jobs/{job.id}/delete").status_code == 404
    assert client.post(f"/api/jobs/{job.id}/cancel").status_code == 404
    assert client.post(f"/api/jobs/{job.id}/render-all").status_code == 404
    assert client.get(f"/api/clips/{clip.id}/preview").status_code == 404
    assert client.post(f"/api/clips/{clip.id}/render").status_code == 404
    assert client.post("/api/jobs/batch-delete", json={"job_ids": [job.id]}).status_code == 404
    assert client.post("/api/clips/batch-delete", json={"clip_ids": [clip.id]}).status_code == 404
    # Nothing was deleted by the rejected calls.
    assert storage.get_job(job.id) is not None

    # The owner still gets in.
    client.cookies.set("session", auth.create_session(user_a.id))
    assert client.get(f"/api/jobs/{job.id}").status_code == 200


# ---- 4. Raw preview --------------------------------------------------------

def test_preview_window_pads_and_clamps():
    from app.web import _preview_window
    assert _preview_window(10.0, 20.0, 100.0) == (5.0, 20.0)
    assert _preview_window(2.0, 99.0, 100.0) == (0.0, 100.0)
    # Unknown duration: no clamp, but still pads both sides.
    assert _preview_window(0.0, 1.0, 0.0) == (0.0, 6.0)


def test_preview_cuts_from_raw_source_not_render(client, monkeypatch):
    job = storage.create_job(source_type="file", source_name="src.mp4")
    source = config.UPLOAD_DIR / "src.mp4"
    source.write_bytes(b"raw source")
    storage.update_job(job.id, source_path=str(source))

    rendered = config.OUTPUT_DIR / "already_burned.mp4"
    rendered.write_bytes(b"burned output")
    clip = storage.Clip(
        id="prevclip", job_id=job.id, idx=0, start_s=10.0, end_s=20.0,
        output_path=str(rendered), rendered=True,
    )
    storage.replace_clips(job.id, [clip])

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        Path(cmd[-1]).write_bytes(b"preview")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    from app.media import renderer
    monkeypatch.setattr(renderer, "probe_video", lambda p, **k: SimpleNamespace(duration=100.0))

    res = client.get(f"/api/clips/{clip.id}/preview")
    assert res.status_code == 200

    cmd = captured["cmd"]
    assert str(source) in cmd            # raw source is the input...
    assert str(rendered) not in cmd      # ...never the burned render
    assert cmd[cmd.index("-ss") + 1] == "5.000"   # 10 - 5
    assert cmd[cmd.index("-t") + 1] == "20.000"   # (20 + 5) - (10 - 5)


# ---- 5. Cache-busting stream ----------------------------------------------

def test_stream_accepts_optional_version_param(client):
    job = storage.create_job(source_type="file", source_name="s.mp4")
    out = config.OUTPUT_DIR / "out.mp4"
    out.write_bytes(b"video")
    clip = storage.Clip(id="streamclip", job_id=job.id, idx=0, start_s=0.0, end_s=5.0,
                        output_path=str(out), rendered=True)
    storage.replace_clips(job.id, [clip])

    assert client.get(f"/api/clips/{clip.id}/stream").status_code == 200
    assert client.get(f"/api/clips/{clip.id}/stream?v=123456").status_code == 200


# ---- 6. Heartbeat ----------------------------------------------------------

def test_worker_heartbeat_fires_periodically():
    from app import worker

    calls = []

    class FakeQueue:
        def heartbeat(self, lease, lease_seconds):
            calls.append((lease, lease_seconds))
            return True

    lease = SimpleNamespace(job_id="job123")
    stop, thread = worker._start_heartbeat(
        FakeQueue(), lease, interval_s=0.05, lease_seconds=300
    )
    time.sleep(0.28)
    stop.set()
    thread.join(timeout=2)

    assert len(calls) >= 2
    assert all(seconds == 300 for _, seconds in calls)


# ---- 7. Auth hardening -----------------------------------------------------

def test_docs_disabled_unless_dev(client):
    import app.web as web
    if web._DEV:
        pytest.skip("SPECTRE_DEV aktif")
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_public_register_closed_after_first_user(client):
    auth.create_user("admin_first", "password1", is_admin=True)
    res = client.post("/register", data={
        "username": "intruder",
        "password": "password1",
        "confirm_password": "password1",
    }, follow_redirects=False)
    assert res.status_code == 403
    assert auth.authenticate("intruder", "password1") is None


def test_register_reopened_by_env(client, monkeypatch):
    auth.create_user("admin_env", "password1", is_admin=True)
    monkeypatch.setenv("SPECTRE_ALLOW_REGISTER", "1")
    res = client.post("/register", data={
        "username": "newmember",
        "password": "password1",
        "confirm_password": "password1",
    }, follow_redirects=False)
    assert res.status_code == 303
    assert auth.authenticate("newmember", "password1") is not None


def test_logged_in_admin_can_register_user(client):
    admin = auth.create_user("admin_ok", "password1", is_admin=True)
    client.cookies.set("session", auth.create_session(admin.id))
    res = client.post("/register", data={
        "username": "created_by_admin",
        "password": "password1",
        "confirm_password": "password1",
    }, follow_redirects=False)
    assert res.status_code == 303
    assert auth.authenticate("created_by_admin", "password1") is not None


def test_hookstudio_template_accepts_session(client):
    user = auth.create_user("studio_user", "password1")
    assert client.get("/api/template").status_code == 401
    client.cookies.set("session", auth.create_session(user.id))
    assert client.get("/api/template").status_code == 200


# ---- 8. Cache cleanup ------------------------------------------------------

def _write_caches(clip_id: str):
    prev = config.DATA_DIR / "previews" / f"{clip_id}.mp4"
    ft = config.DATA_DIR / "facetracks" / f"{clip_id}.json"
    prev.parent.mkdir(parents=True, exist_ok=True)
    ft.parent.mkdir(parents=True, exist_ok=True)
    prev.write_bytes(b"preview")
    ft.write_text("{}", encoding="utf-8")
    return prev, ft


def test_delete_job_purges_clip_caches():
    job = storage.create_job(source_type="file", source_name="cache.mp4")
    clip = storage.Clip(id="cachejob", job_id=job.id, idx=0, start_s=0.0, end_s=10.0)
    storage.replace_clips(job.id, [clip])
    prev, ft = _write_caches(clip.id)

    storage.delete_job_and_assets(job.id)
    assert not prev.is_file()
    assert not ft.is_file()


def test_delete_clip_purges_caches():
    job = storage.create_job(source_type="file", source_name="cache2.mp4")
    clip = storage.Clip(id="cacheclip", job_id=job.id, idx=0, start_s=0.0, end_s=10.0)
    storage.replace_clips(job.id, [clip])
    prev, ft = _write_caches(clip.id)

    storage.delete_clip_and_assets(clip.id)
    assert not prev.is_file()
    assert not ft.is_file()


# ---- 9/10. Bundled fonts + preset resolution ------------------------------

def test_bundled_fonts_present_and_valid():
    from app.media.renderer import _FONTS_DIR
    for name in FONT_FILES:
        path = _FONTS_DIR / name
        assert path.is_file(), f"font hilang: {name}"
        assert path.stat().st_size > 20_000, f"font terlalu kecil: {name}"
        magic = path.read_bytes()[:4]
        assert magic in (b"\x00\x01\x00\x00", b"true", b"OTTO", b"ttcf"), (name, magic)


def test_font_families_resolve_to_bundled_files():
    from app.media.renderer import _FONTS_DIR, _resolve_font_by_name
    expected = {
        "Montserrat": "Montserrat-ExtraBold.ttf",
        "Poppins": "Poppins-Black.ttf",
        "Anton": "Anton-Regular.ttf",
        "Bangers": "Bangers-Regular.ttf",
        "Inter": "Inter-Bold.ttf",
        "Plus Jakarta Sans": "PlusJakartaSans-ExtraBold.ttf",
    }
    for family, filename in expected.items():
        resolved = _resolve_font_by_name(family)
        assert resolved == str(_FONTS_DIR / filename), (family, resolved)


def test_presets_poppins_resolves_to_bundled_font():
    from app import presets
    from app.media.renderer import resolve_font_path
    for pid in ("super_simple", "simple_boxy", "subtitles", "spoken", "they_are_spoken"):
        font_name = presets.PRESETS[pid]["subtitle"]["font_name"]
        resolved = resolve_font_path(font_name=font_name)
        assert resolved is not None, pid
        assert Path(resolved).name == "Poppins-Black.ttf", (pid, resolved)


# ---- 11. Enriched /api/jobs ------------------------------------------------

def test_api_jobs_enriched_for_workspace(client):
    job = storage.create_job(
        source_type="url", source_name="Enriched Session", source_url="https://x"
    )
    storage.update_job(job.id, status="succeeded")
    rendered_file = config.OUTPUT_DIR / "rendered.mp4"
    rendered_file.write_bytes(b"video")
    rendered = storage.Clip(
        id="first_rendered", job_id=job.id, idx=0, start_s=0.0, end_s=5.0,
        output_path=str(rendered_file), rendered=True,
    )
    pending = storage.Clip(id="pending", job_id=job.id, idx=1, start_s=5.0, end_s=10.0)
    storage.replace_clips(job.id, [rendered, pending])

    item = next(j for j in client.get("/api/jobs").json() if j["id"] == job.id)
    assert item["status"] == "done"
    assert item["source_name"] == "Enriched Session"
    assert item["clip_count"] == 2
    assert item["rendered_count"] == 1
    assert item["first_clip_id"] == "first_rendered"
    assert "created_at" in item


def test_api_jobs_newest_first(client):
    older = storage.create_job(source_type="url", source_name="older", source_url="https://x")
    newer = storage.create_job(source_type="url", source_name="newer", source_url="https://y")
    storage.update_job(older.id, status=storage.JOB_DONE)
    storage.update_job(newer.id, status=storage.JOB_DONE)
    ids = [j["id"] for j in client.get("/api/jobs").json()]
    assert ids.index(newer.id) < ids.index(older.id)