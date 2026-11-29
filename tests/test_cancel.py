"""Tests for cooperative cancellation (Phase: cancel) — hermetic, no long work."""

import subprocess
import sys
import time

import pytest

from app.cancel import CancelToken, JobCancelled, cancel_key, clear, get_token, new_token


def test_token_not_cancelled_initially():
    t = new_token("chat1")
    try:
        assert t.cancelled() is False
        t.check()  # no raise
    finally:
        clear("chat1")


def test_token_cancel_flag():
    t = new_token("chat2")
    try:
        t.cancel()
        assert t.cancelled() is True
        with pytest.raises(JobCancelled):
            t.check()
    finally:
        clear("chat2")


def test_registry_get_and_cancel():
    new_token("chat3")
    try:
        assert get_token("chat3") is not None
        assert cancel_key("chat3") is True
        assert get_token("chat3").cancelled() is True
    finally:
        clear("chat3")


def test_cancel_unknown_key_returns_false():
    assert cancel_key("nope-nonexistent") is False


def test_clear_removes_token():
    new_token("chat4")
    clear("chat4")
    assert get_token("chat4") is None


def test_run_kills_process_on_cancel():
    """Start a long subprocess, cancel it, assert it is terminated fast."""
    from app.cancel import run
    t = new_token("chat5")
    try:
        # A process that would run ~10s; we cancel after ~0.3s.
        import threading
        def canceller():
            time.sleep(0.4)
            t.cancel()
        threading.Thread(target=canceller, daemon=True).start()

        start = time.time()
        with pytest.raises((JobCancelled, subprocess.SubprocessError)):
            run([sys.executable, "-c", "import time; time.sleep(10)"],
                token=t, timeout=30)
        elapsed = time.time() - start
        assert elapsed < 5, f"proses tidak dihentikan cepat ({elapsed:.1f}s)"
    finally:
        clear("chat5")


def test_run_without_token_normal():
    from app.cancel import run
    start = time.time()
    proc = run([sys.executable, "-c", "print('hi')"], timeout=10)
    assert proc.returncode == 0
    assert "hi" in proc.stdout
    assert time.time() - start < 5


def test_process_job_cancel_path_marks_canceled(tmp_path, monkeypatch):
    """Regression: process_job referenced `cancel_mod` at function scope without
    binding it, so cancelling a running job raised NameError instead of being
    recorded as canceled."""
    import app.pipeline as pipeline
    from app import cancel, config, storage
    from app.db import migrate

    dbp = tmp_path / "cancel_pipeline.db"
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(migrate.config, "DB_PATH", dbp)
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    for modname in ("queue_sqlite", "events_memory"):
        m = __import__(f"app.adapters.{modname}", fromlist=["config"])
        monkeypatch.setattr(m.config, "DB_PATH", dbp)

    storage.init_db()
    job = storage.create_job(source_type="url", source_url="https://youtu.be/cancelme")

    token = cancel.new_token(job.id)
    token.cancel()
    try:
        with pytest.raises(cancel.JobCancelled):
            pipeline.process_job(job)
    finally:
        cancel.clear(job.id)

    assert storage.get_job(job.id).status == storage.JOB_CANCELED


def test_all_transcriber_adapters_accept_token():
    """Regression: every transcriber driver must accept a `token` kwarg.

    The bot calls transcribe(..., token=...) unconditionally; an adapter that
    forgets the kwarg crashes at runtime (this happened with the whisper
    adapter). Guard every implementation here.
    """
    import inspect
    from app.adapters.fakes import FakeTranscriber
    from app.adapters.transcriber_whisper import WhisperTranscriberAdapter
    from app.media import transcriber as impl

    for fn in (FakeTranscriber.transcribe, WhisperTranscriberAdapter.transcribe,
               impl.transcribe):
        params = inspect.signature(fn).parameters
        assert "token" in params, f"{fn.__qualname__} harus terima 'token'"


def test_fake_transcriber_error_on_cancelled_token():
    from app.adapters.fakes import FakeTranscriber
    from app.cancel import JobCancelled
    t = new_token("x")
    t.cancel()
    try:
        with pytest.raises(JobCancelled):
            FakeTranscriber().transcribe("v.mp4", "/tmp", token=t)
    finally:
        clear("x")


def test_cancel_job_api_and_button_visibility(tmp_path, monkeypatch):
    """Test cancelling queued job via API and verifying UI button display logic."""
    from fastapi.testclient import TestClient
    from app import config, storage
    from app.web import app

    dbp = tmp_path / "app_cancel_test.db"
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(storage.config, "DB_PATH", dbp)
    from app.db import migrate
    monkeypatch.setattr(migrate.config, "DB_PATH", dbp)
    for modname in ("queue_sqlite", "events_memory"):
        m = __import__(f"app.adapters.{modname}", fromlist=["config"])
        monkeypatch.setattr(m.config, "DB_PATH", dbp)

    storage.init_db()
    client = TestClient(app)

    # 1. Create a queued job
    job = storage.create_job(source_type="url", source_url="https://youtu.be/cancel_test")
    assert job.status == storage.JOB_QUEUED

    # 2. In queued state, 'Batalkan' must be visible and 'Hapus sesi' must be hidden
    resp_page = client.get(f"/jobs/{job.id}")
    assert resp_page.status_code == 200
    assert 'id="btn-cancel"' in resp_page.text
    assert 'style="display: inline-block;"' in resp_page.text
    assert 'id="btn-delete-job" class="btn btn-sm btn-danger" onclick="deleteSession()" style="display: none;"' in resp_page.text

    # 2b. In workspace card, 'btn-card-cancel' must be rendered for in-progress/queued jobs
    resp_studio = client.get("/studio")
    assert resp_studio.status_code == 200
    assert "btn-card-cancel" in resp_studio.text
    assert f"cancelSession('{job.id}'" in resp_studio.text

    # 3. Cancel the job via POST /api/jobs/{job_id}/cancel
    resp_cancel = client.post(f"/api/jobs/{job.id}/cancel")
    assert resp_cancel.status_code == 200
    assert resp_cancel.json()["ok"] is True

    # 4. Storage must reflect status 'canceled'
    refreshed = storage.get_job(job.id)
    assert refreshed.status == storage.JOB_CANCELED
    assert refreshed.stage == "canceled"

    # 5. In canceled state, 'Batalkan' must be hidden and 'Hapus sesi' must be visible
    resp_page2 = client.get(f"/jobs/{job.id}")
    assert resp_page2.status_code == 200
    assert 'id="btn-cancel" class="btn btn-sm btn-secondary" onclick="cancelJob()" style="display: none;"' in resp_page2.text
    assert 'id="btn-delete-job" class="btn btn-sm btn-danger" onclick="deleteSession()" style="display: inline-block;"' in resp_page2.text

    # 5b. In /api/jobs, status is canceled
    resp_api_jobs = client.get("/api/jobs")
    assert resp_api_jobs.status_code == 200
    canceled_job = next((j for j in resp_api_jobs.json() if j["id"] == job.id), None)
    assert canceled_job is not None
    assert canceled_job["status"] == "canceled"

    # 6. Delete session via POST /api/jobs/{job_id}/delete
    resp_del = client.post(f"/api/jobs/{job.id}/delete")
    assert resp_del.status_code == 200
    assert resp_del.json()["ok"] is True
    assert storage.get_job(job.id) is None


def test_render_clip_job_cancel_marks_canceled_and_restores_clip(tmp_path, monkeypatch):
    """Canceling a clip render job marks it canceled and restores clip status, not failed."""
    import app.pipeline as pipeline
    from app import cancel, config, storage
    from app.adapters import registry
    from app.db import migrate

    dbp = tmp_path / "cancel_render.db"
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(migrate.config, "DB_PATH", dbp)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    for modname in ("queue_sqlite", "events_memory"):
        m = __import__(f"app.adapters.{modname}", fromlist=["config"])
        monkeypatch.setattr(m.config, "DB_PATH", dbp)

    config.ensure_dirs()
    storage.init_db()
    src = config.UPLOAD_DIR / "src.mp4"
    src.write_bytes(b"video")

    parent = storage.create_job(source_type="file", source_name="src.mp4", source_path=str(src))
    clip = storage.Clip(id="clipcancel1", job_id=parent.id, idx=0, start_s=0.0, end_s=5.0, status="rendering")
    storage.replace_clips(parent.id, [clip])

    queue = registry.get_queue()
    render_job_id = queue.enqueue("render_clip", {
        "source_type": "clip_render",
        "clip_id": clip.id,
        "job_id": parent.id,
    })
    render_job = storage.get_job(render_job_id)
    assert render_job is not None

    token = cancel.new_token(render_job.id)
    token.cancel()
    try:
        with pytest.raises(cancel.JobCancelled):
            pipeline.render_clip_job(render_job)
    finally:
        cancel.clear(render_job.id)

    assert storage.get_job(render_job.id).status == storage.JOB_CANCELED
    assert storage.get_clip(clip.id).status == "candidate"

    # Also verify POST /api/jobs/{parent_id}/cancel cancels active child clip_render jobs
    from fastapi.testclient import TestClient
    from app.web import app

    clip2 = storage.Clip(id="clipcancel2", job_id=parent.id, idx=1, start_s=5.0, end_s=10.0, status="rendering")
    storage.replace_clips(parent.id, [clip, clip2])
    render_job_id2 = queue.enqueue("render_clip", {
        "source_type": "clip_render",
        "clip_id": clip2.id,
        "job_id": parent.id,
    })
    client = TestClient(app)
    resp = client.post(f"/api/jobs/{parent.id}/cancel")
    assert resp.status_code == 200
    assert storage.get_job(render_job_id2).status == storage.JOB_CANCELED
    assert storage.get_clip(clip2.id).status == "candidate"


def test_logging_redacting_formatter_covers_colon_equals_and_bearer():
    """Secrets formatted with '=', ':', or 'Bearer ' must all be redacted without leaking."""
    import logging
    from app.logging_setup import _RedactingFormatter

    fmt = _RedactingFormatter("%(message)s")
    cases = [
        ("token=abc123xyz", "token=***", "abc123xyz"),
        ("api_key: secret123", "api_key: ***", "secret123"),
        ("Bearer eyJhbGciOiJIUzI1NiJ9", "Bearer ***", "eyJhbGciOiJIUzI1NiJ9"),
        ("Authorization: Bearer eyJsecret999", "Authorization: Bearer ***", "eyJsecret999"),
    ]
    for raw, expected, secret in cases:
        rec = logging.LogRecord("test", logging.INFO, __file__, 1, raw, (), None)
        out = fmt.format(rec)
        assert out == expected
        assert secret not in out


