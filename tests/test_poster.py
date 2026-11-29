"""Poster (thumbnail) endpoint: cached JPEG frame per job.

Hermetic — temp DB/paths. The frame extraction test needs ffmpeg; it is
generated locally with lavfi/testsrc, no network.
"""

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, storage

ffmpeg = shutil.which("ffmpeg")
requires_ffmpeg = pytest.mark.skipif(ffmpeg is None, reason="ffmpeg tidak tersedia")


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    dbp = tmp_path / "app.db"
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "APP_TOKEN", "")
    monkeypatch.delenv("SPECTRE_PERSONAL", raising=False)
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


def _make_video(path: Path) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc=size=320x180:rate=12:duration=3",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         str(path)],
        check=True, timeout=120,
    )


@requires_ffmpeg
def test_poster_returns_jpeg_bytes(client):
    src = config.UPLOAD_DIR / "poster_src.mp4"
    _make_video(src)
    job = storage.create_job(source_type="file", source_name="poster_src.mp4",
                             source_path=str(src))

    res = client.get(f"/api/jobs/{job.id}/poster")
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/jpeg"
    assert res.content[:2] == b"\xff\xd8"
    assert (config.DATA_DIR / "posters" / f"{job.id}.jpg").is_file()


def test_poster_404_without_source(client):
    job = storage.create_job(source_type="url", source_name="no source",
                             source_url="https://example.com/x")
    assert client.get(f"/api/jobs/{job.id}/poster").status_code == 404


def test_poster_404_for_unknown_job(client):
    assert client.get("/api/jobs/does-not-exist/poster").status_code == 404


@requires_ffmpeg
def test_poster_cache_hit_skips_ffmpeg(client, monkeypatch):
    src = config.UPLOAD_DIR / "cache_src.mp4"
    _make_video(src)
    job = storage.create_job(source_type="file", source_name="cache_src.mp4",
                             source_path=str(src))

    assert client.get(f"/api/jobs/{job.id}/poster").status_code == 200
    cache = config.DATA_DIR / "posters" / f"{job.id}.jpg"
    assert cache.is_file()
    assert cache.read_bytes()[:2] == b"\xff\xd8"

    import app.web as web

    def _boom(*args, **kwargs):
        raise AssertionError("ffmpeg dipanggil padahal cache sudah ada")

    monkeypatch.setattr(web.subprocess, "run", _boom)
    second = client.get(f"/api/jobs/{job.id}/poster")
    assert second.status_code == 200
    assert second.content[:2] == b"\xff\xd8"


def test_poster_source_falls_back_to_rendered_clip():
    from app.web import _poster_source

    job = storage.create_job(source_type="file", source_name="fallback.mp4")
    out = config.OUTPUT_DIR / "rendered.mp4"
    out.write_bytes(b"video")
    clip = storage.Clip(id="posterclip", job_id=job.id, idx=0, start_s=0.0,
                        end_s=5.0, output_path=str(out), rendered=True)
    storage.replace_clips(job.id, [clip])

    assert _poster_source(job) == out


def test_api_jobs_exposes_poster_url(client):
    src = config.UPLOAD_DIR / "url_src.mp4"
    src.write_bytes(b"video")
    job = storage.create_job(source_type="file", source_name="url_src.mp4",
                             source_path=str(src))

    item = next(j for j in client.get("/api/jobs").json() if j["id"] == job.id)
    assert item["poster_url"] == f"/api/jobs/{job.id}/poster"
    assert client.get(f"/api/jobs/{job.id}").json()["poster_url"] == \
        f"/api/jobs/{job.id}/poster"


def test_api_jobs_poster_url_null_without_source(client):
    job = storage.create_job(source_type="url", source_name="nothing",
                             source_url="https://example.com/y")
    item = next(j for j in client.get("/api/jobs").json() if j["id"] == job.id)
    assert item["poster_url"] is None
    assert client.get(f"/api/jobs/{job.id}").json()["poster_url"] is None


def test_delete_job_purges_poster():
    job = storage.create_job(source_type="file", source_name="purge.mp4")
    poster = config.DATA_DIR / "posters" / f"{job.id}.jpg"
    poster.parent.mkdir(parents=True, exist_ok=True)
    poster.write_bytes(b"\xff\xd8junk")

    storage.delete_job_and_assets(job.id)
    assert not poster.is_file()


def test_ensure_dirs_creates_posters_dir():
    config.ensure_dirs()
    assert (config.DATA_DIR / "posters").is_dir()


@requires_ffmpeg
def test_poster_custom_timestamp_does_not_overwrite_default_cache(client):
    src = config.UPLOAD_DIR / "custom_ts.mp4"
    _make_video(src)
    job = storage.create_job(source_type="file", source_name="custom_ts.mp4",
                             source_path=str(src))

    default_resp = client.get(f"/api/jobs/{job.id}/poster")
    assert default_resp.status_code == 200
    default_cache = config.DATA_DIR / "posters" / f"{job.id}.jpg"
    assert default_cache.is_file()
    default_bytes = default_cache.read_bytes()

    custom_resp = client.get(f"/api/jobs/{job.id}/poster?t=2.5")
    assert custom_resp.status_code == 200
    assert custom_resp.content[:2] == b"\xff\xd8"
    custom_cache = config.DATA_DIR / "posters" / f"{job.id}_t2.500.jpg"
    assert custom_cache.is_file()
    assert default_cache.read_bytes() == default_bytes
