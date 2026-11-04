"""Batch 9c backend: render-queue API and per-clip render progress.

Hermetic — no ffmpeg/network; render jobs are injected straight through the
queue adapter and their status/progress flipped via storage.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.adapters import registry

ITEM_KEYS = {"job_id", "clip_id", "idx", "label", "status", "status_raw",
             "stage", "progress", "started_at", "parent_id"}


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "APP_TOKEN", "")
    monkeypatch.delenv("SPECTRE_PERSONAL", raising=False)
    for d in (config.UPLOAD_DIR, config.OUTPUT_DIR, config.WORK_DIR):
        d.mkdir(parents=True, exist_ok=True)
    storage.init_db()
    registry.reset()
    yield


@pytest.fixture()
def client():
    from app.web import app
    c = TestClient(app)
    yield c
    c.cookies.clear()


def _job_with_clip(clip_id="c1", hook="Hook singkat klip", idx=3, user_id=None):
    job = storage.create_job(source_type="file", source_name="x.mp4", user_id=user_id)
    clip = storage.Clip(id=clip_id, job_id=job.id, idx=idx, start_s=0.0, end_s=10.0,
                        hook=hook)
    storage.replace_clips(job.id, [clip])
    return job, clip


def _enqueue_render(clip, *, status="queued", progress=0.0, stage="queued", key=None):
    jid = registry.get_queue().enqueue("render_clip", {
        "source_type": "clip_render", "clip_id": clip.id, "job_id": clip.job_id,
    }, dedupe_key=key or f"render:{clip.id}")
    storage.update_job(jid, status=status, progress=progress, stage=stage)
    return jid


# ---- GET /api/queue --------------------------------------------------------

def test_queue_shape_and_active_only(client):
    job, clip = _job_with_clip(hook="Hook singkat klip")
    running_id = _enqueue_render(clip, status="running", progress=0.42,
                                 stage="render", key="r-running")
    queued_id = _enqueue_render(clip, status="queued", key="r-queued")
    done_id = _enqueue_render(clip, status="done", key="r-done")
    failed_id = _enqueue_render(clip, status="failed", key="r-failed")

    body = client.get("/api/queue").json()
    assert set(body.keys()) == {"items", "counts"}
    assert body["counts"] == {"running": 1, "queued": 1}

    ids = [i["job_id"] for i in body["items"]]
    assert running_id in ids and queued_id in ids
    assert done_id not in ids and failed_id not in ids

    # Running sorts before queued.
    assert ids[0] == running_id

    item = body["items"][0]
    assert set(item.keys()) == ITEM_KEYS
    assert item["clip_id"] == clip.id
    assert item["idx"] == clip.idx
    assert item["label"] == "Hook singkat klip"
    assert item["status"] == "Proses"
    assert item["status_raw"] == "running"
    assert item["stage"] == "render"
    assert item["progress"] == 42
    assert isinstance(item["started_at"], str)
    assert item["parent_id"] == job.id

    queued = body["items"][1]
    assert queued["status"] == "Antre"
    assert queued["status_raw"] == "queued"
    assert queued["started_at"] is None
    assert queued["progress"] == 0


def test_queue_label_fallback_and_progress_clamp(client):
    _, clip = _job_with_clip(clip_id="blank", hook="   ", idx=7)
    _enqueue_render(clip, status="running", progress=1.5, stage="render", key="hi")
    by_clip = {i["clip_id"]: i for i in client.get("/api/queue").json()["items"]}
    assert by_clip["blank"]["label"] == "Klip #7"
    assert by_clip["blank"]["progress"] == 100  # clamped down from 1.5

    _, clip2 = _job_with_clip(clip_id="neg", hook="x" * 70, idx=1)
    _enqueue_render(clip2, status="running", progress=-0.2, key="neg")
    by_clip = {i["clip_id"]: i for i in client.get("/api/queue").json()["items"]}
    assert by_clip["neg"]["progress"] == 0  # clamped up from -0.2
    assert by_clip["neg"]["label"] == "x" * 60  # truncated to ~60 chars


def test_queue_owner_check_newest_and_legacy_visible(client):
    from app import auth
    user_a = auth.create_user("a9c", "password1")
    user_b = auth.create_user("b9c", "password1")
    job_a, clip_a = _job_with_clip(clip_id="a-clip", hook="A", user_id=user_a.id)
    _enqueue_render(clip_a, status="running", key="a-render")
    _, clip_legacy = _job_with_clip(clip_id="legacy", hook="L", user_id=None)
    _enqueue_render(clip_legacy, status="queued", key="l-render")

    client.cookies.set("session", auth.create_session(user_b.id))
    items = client.get("/api/queue").json()["items"]
    assert [i["clip_id"] for i in items] == ["legacy"]  # A's job hidden, legacy shown

    client.cookies.set("session", auth.create_session(user_a.id))
    items = client.get("/api/queue").json()["items"]
    assert {i["clip_id"] for i in items} == {"a-clip", "legacy"}


# ---- per-clip render progress ---------------------------------------------

def test_clip_view_render_fields(client):
    _, clip = _job_with_clip(clip_id="cv", hook="H")
    # No in-flight render -> both null.
    body = client.get("/api/clips/cv").json()
    assert body["render_progress"] is None
    assert body["render_stage"] is None

    _enqueue_render(clip, status="running", progress=0.5, stage="render", key="cv-r")
    body = client.get("/api/clips/cv").json()
    assert body["render_progress"] == 50
    assert body["render_stage"] == "render"


def test_job_payload_carries_per_clip_render_fields(client):
    job, clip = _job_with_clip(clip_id="jp", hook="H")
    _enqueue_render(clip, status="running", progress=0.25, stage="render", key="jp-r")
    c = client.get(f"/api/jobs/{job.id}").json()["clips"][0]
    assert c["render_progress"] == 25
    assert c["render_stage"] == "render"


# ---- /api/jobs keeps hiding child renders ---------------------------------

def test_jobs_list_excludes_clip_render(client):
    job, clip = _job_with_clip(clip_id="proj", hook="H")
    _enqueue_render(clip, status="running", key="proj-r")
    ids = [j["id"] for j in client.get("/api/jobs").json()]
    assert ids == [job.id]
