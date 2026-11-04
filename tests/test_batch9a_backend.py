"""Batch 9a backend: saved Brand Kits (JSON file, no DB migration) and
batch-apply-style / batch-render-by-kit. Hermetic — no ffmpeg/network.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import config, storage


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
    yield


@pytest.fixture()
def client():
    from app.web import app
    c = TestClient(app)
    yield c
    c.cookies.clear()


def _make_clip(clip_id="c1", style=None):
    job = storage.create_job(source_type="file", source_name="x.mp4")
    clip = storage.Clip(id=clip_id, job_id=job.id, idx=0, start_s=0.0, end_s=10.0)
    storage.replace_clips(job.id, [clip])
    if style is not None:
        storage.update_clip(clip_id, style_overrides=style)
    return job, storage.get_clip(clip_id)


def _kits_file():
    return config.DATA_DIR / "brand_kits.json"


# ---- Brand kit CRUD --------------------------------------------------------

def test_create_list_and_file_shape(client):
    res = client.post("/api/brand-kits", json={
        "name": "Neon Bold",
        "style_overrides": {"hook": {"x": 300}, "video": {"layout_mode": "background"}},
    })
    assert res.status_code == 200, res.text
    kit = res.json()
    assert kit["id"]
    assert kit["name"] == "Neon Bold"
    assert kit["created_at"] == kit["updated_at"]
    assert kit["style_overrides"] == {"hook": {"x": 300},
                                      "video": {"layout_mode": "background"}}

    kits = client.get("/api/brand-kits").json()["kits"]
    assert [k["id"] for k in kits] == [kit["id"]]

    # File is real, valid JSON, atomically replaced (no .tmp left behind).
    assert _kits_file().is_file()
    on_disk = json.loads(_kits_file().read_text(encoding="utf-8"))
    assert on_disk["kits"][0]["id"] == kit["id"]
    assert not (_kits_file().with_name("brand_kits.json.tmp")).exists()


def test_upsert_updates_in_place_and_keeps_created_at(client):
    first = client.post("/api/brand-kits", json={
        "name": "Neon", "style_overrides": {"hook": {"x": 1}},
    }).json()
    second = client.post("/api/brand-kits", json={
        "id": first["id"], "name": "Neon v2",
        "style_overrides": {"hook": {"x": 2}, "subtitle": {"margin_l": 120}},
    }).json()
    assert second["id"] == first["id"]
    assert second["name"] == "Neon v2"
    assert second["created_at"] == first["created_at"]
    assert second["updated_at"] >= first["updated_at"]
    assert second["style_overrides"]["subtitle"]["margin_l"] == 120

    kits = client.get("/api/brand-kits").json()["kits"]
    assert len(kits) == 1  # upsert, not a second row


def test_list_is_newest_first(client):
    a = client.post("/api/brand-kits", json={
        "name": "A", "style_overrides": {"hook": {"x": 1}}}).json()
    b = client.post("/api/brand-kits", json={
        "name": "B", "style_overrides": {"hook": {"x": 2}}}).json()
    # Touch A again so it becomes the most recently updated.
    client.post("/api/brand-kits", json={
        "id": a["id"], "name": "A2", "style_overrides": {"hook": {"x": 3}}})
    ids = [k["id"] for k in client.get("/api/brand-kits").json()["kits"]]
    assert ids == [a["id"], b["id"]]


def test_empty_style_keys_are_stripped_before_save(client):
    kit = client.post("/api/brand-kits", json={
        "name": "Lean",
        "style_overrides": {"hook": {"x": 10, "y": None, "text": ""},
                            "subtitle": {}, "video": {"pan_x": 0.5}},
    }).json()
    assert kit["style_overrides"] == {"hook": {"x": 10}, "video": {"pan_x": 0.5}}


def test_delete_returns_deleted_flag(client):
    kit = client.post("/api/brand-kits", json={
        "name": "Temp", "style_overrides": {"hook": {"x": 1}}}).json()
    assert client.delete(f"/api/brand-kits/{kit['id']}").json() == {"deleted": True}
    assert client.get("/api/brand-kits").json()["kits"] == []
    assert client.delete(f"/api/brand-kits/{kit['id']}").json() == {"deleted": False}


@pytest.mark.parametrize("name", ["", "   ", "x" * 61])
def test_create_rejects_bad_name(client, name):
    res = client.post("/api/brand-kits", json={
        "name": name, "style_overrides": {"hook": {"x": 1}}})
    assert res.status_code == 400


def test_create_rejects_invalid_style(client):
    res = client.post("/api/brand-kits", json={
        "name": "Bad", "style_overrides": {"video": {"layout_mode": "nope"}}})
    assert res.status_code == 400
    assert "layout_mode" in res.json()["detail"]

    res = client.post("/api/brand-kits", json={"name": "NoStyle"})
    assert res.status_code == 400


# ---- batch-apply-style -----------------------------------------------------

def test_batch_apply_style_merges_and_preserves_old_keys(client):
    _make_clip("c1", style={"hook": {"x": 10, "y": 20},
                            "video": {"layout_mode": "background"}})
    res = client.post("/api/clips/batch-apply-style", json={
        "clip_ids": ["c1"],
        "style_overrides": {"hook": {"x": 99}, "subtitle": {"margin_l": 100}},
    })
    assert res.status_code == 200, res.text
    assert res.json() == {"updated": ["c1"], "skipped": []}
    saved = storage.get_clip("c1").style_overrides
    assert saved["hook"] == {"x": 99, "y": 20}       # old y kept, x overridden
    assert saved["video"] == {"layout_mode": "background"}  # untouched section
    assert saved["subtitle"]["margin_l"] == 100


def test_batch_apply_style_skips_unknown_clip(client):
    _make_clip("c1")
    res = client.post("/api/clips/batch-apply-style", json={
        "clip_ids": ["c1", "ghost"], "style_overrides": {"hook": {"x": 1}}})
    assert res.json() == {"updated": ["c1"], "skipped": ["ghost"]}


def test_batch_apply_style_rejects_invalid_style(client):
    _make_clip("c1")
    res = client.post("/api/clips/batch-apply-style", json={
        "clip_ids": ["c1"], "style_overrides": {"subtitle": {"margin_l": 9999}}})
    assert res.status_code == 400
    # Nothing written on a rejected payload.
    assert storage.get_clip("c1").style_overrides is None


def test_batch_apply_style_owner_check(client):
    from app import auth
    user_a = auth.create_user("a9owner", "password1")
    user_b = auth.create_user("b9owner", "password1")
    job = storage.create_job(source_type="file", source_name="secret.mp4",
                             user_id=user_a.id)
    storage.replace_clips(job.id, [storage.Clip(id="own", job_id=job.id, idx=0,
                                                start_s=0.0, end_s=5.0)])
    client.cookies.set("session", auth.create_session(user_b.id))
    res = client.post("/api/clips/batch-apply-style", json={
        "clip_ids": ["own"], "style_overrides": {"hook": {"x": 1}}})
    assert res.status_code == 404
    assert storage.get_clip("own").style_overrides is None


# ---- batch-render with brand_kit_id ----------------------------------------

def test_batch_render_uses_brand_kit_style(client):
    kit = client.post("/api/brand-kits", json={
        "name": "Kit", "style_overrides": {"hook": {"x": 100},
                                           "video": {"layout_mode": "background"}},
    }).json()
    _make_clip("c1")
    res = client.post("/api/clips/batch-render",
                      json={"clip_ids": ["c1"], "brand_kit_id": kit["id"]})
    assert res.status_code == 200, res.text
    assert res.json()["queued"] == ["c1"]
    saved = storage.get_clip("c1").style_overrides
    assert saved == {"hook": {"x": 100}, "video": {"layout_mode": "background"}}


def test_batch_render_explicit_style_wins_per_section(client):
    kit = client.post("/api/brand-kits", json={
        "name": "Kit", "style_overrides": {"hook": {"x": 100, "y": 50},
                                           "video": {"layout_mode": "background"}},
    }).json()
    _make_clip("c1")
    res = client.post("/api/clips/batch-render", json={
        "clip_ids": ["c1"], "brand_kit_id": kit["id"],
        "style_overrides": {"hook": {"x": 7}},
    })
    assert res.status_code == 200
    saved = storage.get_clip("c1").style_overrides
    assert saved["hook"] == {"x": 7, "y": 50}  # explicit x wins, kit y kept
    assert saved["video"]["layout_mode"] == "background"


def test_batch_render_unknown_brand_kit_404(client):
    _make_clip("c1")
    res = client.post("/api/clips/batch-render",
                      json={"clip_ids": ["c1"], "brand_kit_id": "ghost"})
    assert res.status_code == 404
