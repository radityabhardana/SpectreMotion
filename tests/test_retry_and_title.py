import json
from unittest.mock import patch, MagicMock

import pytest

from app.ingest.urls import fetch_video_title
from app import storage


def test_fetch_video_title_youtube_success():
    fake_payload = json.dumps({"title": "Video Judul Asli Keren"}).encode("utf-8")
    mock_resp = MagicMock()
    mock_resp.read.return_value = fake_payload
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    with patch("urllib.request.urlopen", return_value=mock_resp):
        title = fetch_video_title("https://youtu.be/Kl-I7sUcAOY")
        assert title == "Video Judul Asli Keren"


def test_fetch_video_title_non_youtube():
    title = fetch_video_title("https://example.com/video.mp4")
    assert title is None


def test_fetch_video_title_network_error():
    with patch("urllib.request.urlopen", side_effect=Exception("Connection timed out")):
        title = fetch_video_title("https://www.youtube.com/watch?v=err123")
        assert title is None


def test_storage_retry_job(tmp_path, monkeypatch):
    from app import config
    from app.db import migrate

    dbp = tmp_path / "test_retry_storage.db"
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(storage.config, "DB_PATH", dbp)
    monkeypatch.setattr(migrate.config, "DB_PATH", dbp)

    storage.init_db()

    job = storage.create_job(source_type="url", source_url="https://youtu.be/test")
    storage.update_job(job.id, status=storage.JOB_FAILED, stage="download", progress=0.05, error="Network timeout")

    failed_job = storage.get_job(job.id)
    assert failed_job.status == storage.JOB_FAILED

    ok = storage.retry_job(job.id, source_name="Judul Hasil oEmbed")
    assert ok is True

    retried = storage.get_job(job.id)
    assert retried is not None
    assert retried.status == storage.JOB_QUEUED
    assert retried.stage == "queued"
    assert retried.progress == 0.0
    assert retried.error == ""
    assert retried.source_name == "Judul Hasil oEmbed"

    # Also verify raw database fields
    with storage._connect() as conn:
        row = conn.execute("SELECT attempt, lease_owner, finished_at FROM jobs WHERE id = ?", (job.id,)).fetchone()
        assert row["attempt"] == 0
        assert row["lease_owner"] is None
        assert row["finished_at"] is None


def test_api_retry_job_flow(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import config
    from app.db import migrate
    from app.web import app

    dbp = tmp_path / "test_retry_api.db"
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(storage.config, "DB_PATH", dbp)
    monkeypatch.setattr(migrate.config, "DB_PATH", dbp)
    for modname in ("queue_sqlite", "events_memory"):
        m = __import__(f"app.adapters.{modname}", fromlist=["config"])
        monkeypatch.setattr(m.config, "DB_PATH", dbp)

    storage.init_db()
    client = TestClient(app)

    # 1. Job that is running or done cannot be retried
    job_running = storage.create_job(source_type="url", source_url="https://youtu.be/running")
    storage.update_job(job_running.id, status=storage.JOB_RUNNING)

    resp_running = client.post(f"/api/jobs/{job_running.id}/retry")
    assert resp_running.status_code == 400
    assert "gagal atau dibatalkan" in resp_running.json()["detail"].lower()

    # 2. Job that is failed can be retried
    job_failed = storage.create_job(source_type="url", source_url="https://youtu.be/failed1")
    storage.update_job(job_failed.id, status=storage.JOB_FAILED, error="Download failed")

    with patch("app.ingest.urls.fetch_video_title", return_value="Video Berhasil Dicoba Lagi"):
        resp_retry = client.post(f"/api/jobs/{job_failed.id}/retry")
        assert resp_retry.status_code == 200
        data = resp_retry.json()
        assert data["ok"] is True
        assert data["status"] == "queued"
        assert data["source_name"] == "Video Berhasil Dicoba Lagi"

    retried_job = storage.get_job(job_failed.id)
    assert retried_job.status == storage.JOB_QUEUED
    assert retried_job.source_name == "Video Berhasil Dicoba Lagi"
