"""Batch 3a backend: per-clip editor state, PATCH, batch render, export.zip,
video thumb, preview pad, and renderer split/pan/words_override.
Hermetic — temp DB/paths, no ffmpeg/network required.
"""

import io
import sqlite3
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.media import renderer
from app.media.transcriber import Segment, Word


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


def _job_with_source(name="src.mp4"):
    job = storage.create_job(source_type="file", source_name=name)
    src = config.UPLOAD_DIR / name
    src.write_bytes(b"raw source bytes")
    storage.update_job(job.id, source_path=str(src))
    return job, src


# ---- GET /api/clips/{id} ---------------------------------------------------

def test_get_clip_returns_full_editor_state(client):
    job, _ = _job_with_source()
    clip = storage.Clip(
        id="getclip", job_id=job.id, idx=0, start_s=1.0, end_s=9.0, hook="H", caption="C",
        style_overrides={"video": {"layout_mode": "split"}},
        words_override=[{"i": 0, "text": "yo"}],
    )
    storage.replace_clips(job.id, [clip])

    res = client.get("/api/clips/getclip")
    assert res.status_code == 200
    data = res.json()
    assert data["id"] == "getclip"
    assert data["job_id"] == job.id
    assert data["idx"] == 0
    assert data["start_s"] == 1.0 and data["end_s"] == 9.0
    assert data["hook"] == "H" and data["caption"] == "C"
    assert data["style_overrides"] == {"video": {"layout_mode": "split"}}
    assert data["words_override"] == [{"i": 0, "text": "yo"}]
    assert data["thumb_url"] == "/api/clips/getclip/thumb"
    assert data["output_path"] is None
    assert data["rendered"] is False
    assert data["status"] == "idle"


def test_get_clip_404_and_owner_check(client):
    from app import auth
    assert client.get("/api/clips/nope").status_code == 404
    user_a = auth.create_user("a_owner", "password1")
    user_b = auth.create_user("b_owner", "password1")
    job = storage.create_job(source_type="file", source_name="secret.mp4", user_id=user_a.id)
    clip = storage.Clip(id="owned", job_id=job.id, idx=0, start_s=0.0, end_s=5.0)
    storage.replace_clips(job.id, [clip])
    client.cookies.set("session", auth.create_session(user_b.id))
    assert client.get("/api/clips/owned").status_code == 404
    client.cookies.set("session", auth.create_session(user_a.id))
    assert client.get("/api/clips/owned").status_code == 200


def test_corrupt_style_json_reads_as_null(client):
    job, _ = _job_with_source()
    clip = storage.Clip(id="corrupt", job_id=job.id, idx=0, start_s=0.0, end_s=5.0)
    storage.replace_clips(job.id, [clip])
    with sqlite3.connect(config.DB_PATH) as conn:
        conn.execute("UPDATE clips SET style_overrides_json='{broken', words_override_json='!!' "
                     "WHERE id='corrupt'")
        conn.commit()
    got = storage.get_clip("corrupt")
    assert got.style_overrides is None and got.words_override is None


# ---- PATCH /api/clips/{id} -------------------------------------------------

def test_patch_clip_validates_and_invalidates_render(client, monkeypatch):
    job, _ = _job_with_source()
    rendered = config.OUTPUT_DIR / "old.mp4"
    rendered.write_bytes(b"stale")
    clip = storage.Clip(id="patchclip", job_id=job.id, idx=0, start_s=10.0, end_s=20.0,
                        output_path=str(rendered), rendered=True)
    storage.replace_clips(job.id, [clip])
    monkeypatch.setattr(renderer, "probe_video", lambda p, **k: SimpleNamespace(duration=100.0))

    res = client.patch("/api/clips/patchclip", json={"start_s": 0.0, "end_s": 15.0, "caption": "Baru"})
    assert res.status_code == 200
    data = res.json()
    assert data["start_s"] == 0.0 and data["end_s"] == 15.0
    assert data["caption"] == "Baru"
    assert data["rendered"] is False
    assert data["output_path"] is None
    stored = storage.get_clip("patchclip")
    assert stored.start_s == 0.0 and stored.end_s == 15.0
    assert stored.rendered is False and stored.output_path == ""

    # start >= end rejected
    assert client.patch("/api/clips/patchclip", json={"start_s": 9.0, "end_s": 5.0}).status_code == 400
    # beyond source duration rejected
    assert client.patch("/api/clips/patchclip", json={"end_s": 200.0}).status_code == 400
    # negative start rejected
    assert client.patch("/api/clips/patchclip", json={"start_s": -1.0}).status_code == 400


def test_patch_clip_skips_duration_check_when_probe_fails(client, monkeypatch):
    job, _ = _job_with_source()
    clip = storage.Clip(id="nodur", job_id=job.id, idx=0, start_s=1.0, end_s=2.0)
    storage.replace_clips(job.id, [clip])

    def boom(p, **k):
        raise RuntimeError("ffprobe down")

    monkeypatch.setattr(renderer, "probe_video", boom)
    res = client.patch("/api/clips/nodur", json={"start_s": 0.0, "end_s": 999.0})
    assert res.status_code == 200
    assert client.patch("/api/clips/nodur", json={"start_s": 5.0, "end_s": 5.0}).status_code == 400


def test_patch_clip_style_and_words(client):
    job, _ = _job_with_source()
    clip = storage.Clip(id="styleclip", job_id=job.id, idx=0, start_s=0.0, end_s=5.0)
    storage.replace_clips(job.id, [clip])

    res = client.patch("/api/clips/styleclip", json={
        "style_overrides": {"video": {"layout_mode": "split", "pan_x": 0.4}},
        "words_override": [{"i": 0, "text": "Halo"}, {"i": 2, "text": "Dunia"}],
    })
    assert res.status_code == 200
    data = res.json()
    assert data["style_overrides"]["video"]["layout_mode"] == "split"
    assert data["words_override"] == [{"i": 0, "text": "Halo"}, {"i": 2, "text": "Dunia"}]

    # invalid payloads
    assert client.patch("/api/clips/styleclip", json={"words_override": [{"i": "x", "text": "y"}]}).status_code == 400
    assert client.patch("/api/clips/styleclip", json={"words_override": [{"i": 0}]}).status_code == 400
    bad_layout = client.patch("/api/clips/styleclip", json={"style_overrides": {"video": {"layout_mode": "nope"}}})
    assert bad_layout.status_code == 400


# ---- POST /api/clips/batch-render -----------------------------------------

def test_batch_render_queues_and_skips(client):
    job, _ = _job_with_source()
    rendered = config.OUTPUT_DIR / "done.mp4"
    rendered.write_bytes(b"done")
    c1 = storage.Clip(id="br1", job_id=job.id, idx=0, start_s=0.0, end_s=5.0)
    c2 = storage.Clip(id="br2", job_id=job.id, idx=1, start_s=5.0, end_s=10.0,
                      output_path=str(rendered), rendered=True)
    storage.replace_clips(job.id, [c1, c2])

    res = client.post("/api/clips/batch-render", json={
        "clip_ids": ["br1", "br2", "missing"],
        "style_overrides": {"video": {"layout_mode": "split"}},
    })
    assert res.status_code == 200
    data = res.json()
    assert data["queued"] == ["br1"]
    assert set(data["skipped"]) == {"br2", "missing"}

    got = storage.get_clip("br1")
    assert got.status == "rendering"
    assert got.style_overrides == {"video": {"layout_mode": "split"}}
    # skipped clip untouched
    assert storage.get_clip("br2").style_overrides is None


def test_batch_render_empty_payload_rejected(client):
    assert client.post("/api/clips/batch-render", json={}).status_code == 400
    assert client.post("/api/clips/batch-render", json={"clip_ids": []}).status_code == 400


# ---- GET /api/jobs/{job_id}/export.zip ------------------------------------

def test_export_zip_bundles_clips_and_captions(client):
    job, _ = _job_with_source()
    f1 = config.OUTPUT_DIR / "a.mp4"
    f2 = config.OUTPUT_DIR / "b.mp4"
    f1.write_bytes(b"vid-one")
    f2.write_bytes(b"vid-two")
    c1 = storage.Clip(id="z1", job_id=job.id, idx=0, start_s=0.0, end_s=5.0,
                      hook="Hook A", caption="Caption A", output_path=str(f1), rendered=True)
    c2 = storage.Clip(id="z2", job_id=job.id, idx=1, start_s=5.0, end_s=10.0,
                      hook="Hook B", caption="Caption B", output_path=str(f2), rendered=True)
    storage.replace_clips(job.id, [c1, c2])

    res = client.get(f"/api/jobs/{job.id}/export.zip")
    assert res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        names = set(zf.namelist())
        assert {"clip1.mp4", "clip2.mp4", "captions.txt"} == names
        assert zf.read("clip1.mp4") == b"vid-one"
        text = zf.read("captions.txt").decode("utf-8")
        assert "Hook A" in text and "Caption A" in text
        assert "Hook B" in text and "Caption B" in text


def test_export_zip_404_without_rendered_clips(client):
    job, _ = _job_with_source()
    clip = storage.Clip(id="nr", job_id=job.id, idx=0, start_s=0.0, end_s=5.0)
    storage.replace_clips(job.id, [clip])
    assert client.get(f"/api/jobs/{job.id}/export.zip").status_code == 404


# ---- GET /api/clips/{id}/thumb --------------------------------------------

def test_thumb_404_when_source_missing(client):
    job = storage.create_job(source_type="file", source_name="no-src.mp4")
    clip = storage.Clip(id="thumbx", job_id=job.id, idx=0, start_s=0.0, end_s=5.0)
    storage.replace_clips(job.id, [clip])
    assert client.get("/api/clips/thumbx/thumb").status_code == 404


def test_thumb_generates_and_cleans_cache(client, monkeypatch):
    job, _ = _job_with_source()
    clip = storage.Clip(id="thumbok", job_id=job.id, idx=0, start_s=10.0, end_s=20.0)
    storage.replace_clips(job.id, [clip])

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"jpegbytes")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = client.get("/api/clips/thumbok/thumb")
    assert res.status_code == 200
    cache = config.DATA_DIR / "thumbs" / "thumbok.jpg"
    assert cache.is_file()
    storage.delete_clip_and_assets("thumbok")
    assert not cache.is_file()


# ---- preview ?pad= ---------------------------------------------------------

def test_preview_pad_param(client, monkeypatch):
    job, _ = _job_with_source()
    clip = storage.Clip(id="padclip", job_id=job.id, idx=0, start_s=10.0, end_s=20.0)
    storage.replace_clips(job.id, [clip])
    monkeypatch.setattr(renderer, "probe_video", lambda p, **k: SimpleNamespace(duration=100.0))

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        Path(cmd[-1]).write_bytes(b"preview")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert client.get("/api/clips/padclip/preview?pad=0").status_code == 200
    assert captured["cmd"][captured["cmd"].index("-ss") + 1] == "10.000"
    assert captured["cmd"][captured["cmd"].index("-t") + 1] == "10.000"


# ---- Renderer: split / pan_x / words_override -----------------------------

def test_split_filter_chain_vertical_source():
    info = renderer.VideoInfo(duration=5, width=1920, height=1080, has_audio=True)
    chain = renderer.build_filter_chain(info, "'x.ass'", layout_mode="split")
    assert "vstack=inputs=2" in chain
    assert "crop=iw/2:ih" in chain
    assert "[top][bot]" in chain
    assert "1080:960" in chain


def test_split_filter_chain_portrait_falls_back():
    info = renderer.VideoInfo(duration=5, width=1080, height=1920, has_audio=True)
    chain = renderer.build_filter_chain(info, "'x.ass'", layout_mode="split")
    assert "vstack" not in chain
    assert "crop=1080:1920" in chain


def test_pan_x_clamped_and_used_for_portrait_crop():
    assert renderer._clamp_pan_x(5) == 1.0
    assert renderer._clamp_pan_x(-9) == -1.0
    assert renderer._clamp_pan_x(None) is None
    assert renderer._clamp_pan_x("bad") is None

    info = renderer.VideoInfo(duration=5, width=1920, height=1080, has_audio=True)
    chain = renderer.build_filter_chain(info, "'x.ass'", pan_x=0.5)
    assert "0.7500*(iw-1080)" in chain

    # Face tracking owns the window; pan must be ignored for the crop expression.
    face = renderer.build_filter_chain(info, "'x.ass'", face_center_expr="0.30", pan_x=0.5)
    assert "0.30" in face
    assert "0.7500*(iw-1080)" not in face

    # Vertical source has no horizontal room; pan ignored.
    vertical = renderer.VideoInfo(duration=5, width=1080, height=1920, has_audio=True)
    chain_v = renderer.build_filter_chain(vertical, "'x.ass'", pan_x=0.5)
    assert "iw-1080" not in chain_v


def test_words_override_replaces_text_without_changing_timing():
    seg = Segment(start=0.0, end=3.0, text="hello world",
                  words=[Word(0.0, 1.0, "hello"), Word(1.0, 2.0, "world")])
    ass = renderer.build_ass([seg], clip_start=0.0, clip_end=3.0, mode="karaoke",
                             words_override=[{"i": 1, "text": "VIRAL"}])
    assert "VIRAL" in ass
    assert "WORLD" not in ass      # overridden text replaced uppercase original
    assert "HELLO" in ass          # other word untouched
    assert "0:00:01.00" in ass     # original timing preserved


# ---- Migration 0007 --------------------------------------------------------

def test_migration_0007_adds_editor_columns(tmp_path, monkeypatch):
    from app.db import migrate
    db = tmp_path / "mig.db"
    monkeypatch.setattr(migrate.config, "DB_PATH", db)
    migrate.apply()
    with sqlite3.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(clips)").fetchall()}
    assert {"style_overrides_json", "words_override_json"} <= cols
    # Re-running applies nothing (idempotent at the runner level).
    assert migrate.apply() == []
