"""Preset application: session preset must actually reach the renderer.

Covers the shared `presets.merge_into_template` helper, the clip-render path
(parent preset + payload override) and the auto-render path in process_job.
Hermetic: temp DB/paths, faked transcriber/LLM/renderer.
"""

import copy
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import config, presets, storage


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "APP_TOKEN", "")
    for d in (config.UPLOAD_DIR, config.OUTPUT_DIR, config.WORK_DIR,
              config.TRANSCRIPT_CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)
    storage.init_db()
    yield


@pytest.fixture()
def client():
    from app.web import app
    c = TestClient(app)
    yield c
    c.cookies.clear()


def _template_file(tmp_path, *, hook_font_size=64, subtitle_highlight="#111111"):
    path = tmp_path / "tpl.json"
    path.write_text(json.dumps({
        "hook": {"font_size": hook_font_size, "highlight_color": "#FFFFFF"},
        "subtitle": {"font_size": 74, "highlight_color": subtitle_highlight,
                     "mode": "karaoke"},
        "video": {"face_tracking": True},
    }), encoding="utf-8")
    return str(path)


# ---- merge_into_template ---------------------------------------------------

def test_merge_unknown_preset_returns_identical_copy():
    tpl = {"hook": {"font_size": 64}, "subtitle": {"highlight_color": "#111111"}}
    out = presets.merge_into_template(tpl, "does_not_exist")
    assert out == tpl
    out = presets.merge_into_template(tpl, None)
    assert out == tpl
    out = presets.merge_into_template(tpl, "default")
    assert out == tpl


def test_merge_capcut_changes_subtitle_highlight():
    tpl = {"subtitle": {"highlight_color": "#111111"}, "hook": {"font_size": 64}}
    out = presets.merge_into_template(tpl, "capcut")
    assert out["subtitle"]["highlight_color"] == "#00FF66"
    assert out["hook"]["box_radius"] == 24  # capcut hook applied


def test_merge_preset_without_hook_keeps_template_hook():
    tpl = {"hook": {"font_size": 64, "highlight_color": "#FFFFFF"}}
    out = presets.merge_into_template(tpl, "super_simple")
    assert out["hook"] == {"font_size": 64, "highlight_color": "#FFFFFF"}
    assert out["subtitle"]["highlight_color"] == "#FFFFFF"  # preset applied


def test_merge_does_not_mutate_input():
    tpl = {"hook": {"font_size": 64}, "subtitle": {"highlight_color": "#111111"}}
    snapshot = copy.deepcopy(tpl)
    presets.merge_into_template(tpl, "hormozi")
    assert tpl == snapshot


# ---- render_clip_job: session preset ---------------------------------------

def _run_render(monkeypatch, parent, clip, **settings):
    import app.pipeline as pipeline
    from app.adapters import registry

    captured = {}

    monkeypatch.setattr(pipeline.renderer, "probe_video",
                        lambda p, **k: SimpleNamespace(duration=60.0))

    def fake_render(source, segments, **kwargs):
        captured["template"] = kwargs.get("template")
        out = kwargs.get("out_path")
        if out:
            from pathlib import Path
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_bytes(b"mp4")

    monkeypatch.setattr(pipeline.renderer, "render_clip", fake_render)
    monkeypatch.setattr(registry, "get_transcriber",
                        lambda: _FakeTranscriber())

    render_job = storage.create_job(
        source_type="file",
        settings={"job_id": parent.id, "clip_id": clip.id, **settings},
    )
    pipeline.render_clip_job(render_job)
    return captured


class _FakeTranscriber:
    def transcribe(self, video_path, work_dir, *, token=None):
        from app.media.transcriber import Transcript
        return Transcript(language="id", duration=60.0, segments=[])


def test_render_clip_job_applies_parent_preset(tmp_path, monkeypatch):
    src = tmp_path / "src.mp4"
    src.write_bytes(b"video")
    parent = storage.create_job(
        source_type="file", source_path=str(src),
        template_path=_template_file(tmp_path),
    )
    storage.update_job(parent.id, settings={"preset_id": "hormozi"})
    clip = storage.Clip(id="clip_h", job_id=parent.id, idx=0,
                        start_s=5.0, end_s=15.0)
    storage.replace_clips(parent.id, [clip])

    captured = _run_render(monkeypatch, parent, clip)

    template = captured["template"]
    assert template["hook"]["font_size"] == 84  # hormozi
    assert template["subtitle"]["highlight_color"] == "#FFE600"


def test_render_clip_job_payload_style_overrides_win(tmp_path, monkeypatch):
    src = tmp_path / "src.mp4"
    src.write_bytes(b"video")
    parent = storage.create_job(
        source_type="file", source_path=str(src),
        template_path=_template_file(tmp_path),
    )
    storage.update_job(parent.id, settings={"preset_id": "hormozi"})
    clip = storage.Clip(id="clip_o", job_id=parent.id, idx=0,
                        start_s=5.0, end_s=15.0)
    storage.replace_clips(parent.id, [clip])

    captured = _run_render(
        monkeypatch, parent, clip,
        style_overrides={"preset_id": "capcut", "hook": {"font_size": 50}},
    )

    template = captured["template"]
    assert template["hook"]["font_size"] == 50  # explicit payload override wins
    assert template["subtitle"]["highlight_color"] == "#00FF66"  # capcut


# ---- process_job: auto-render path -----------------------------------------

def test_process_job_auto_render_applies_preset(tmp_path, monkeypatch):
    import app.pipeline as pipeline
    from app.adapters import registry

    monkeypatch.setattr(config, "LLM_DRIVER", "fake")
    monkeypatch.setattr(config, "TRANSCRIBER_DRIVER", "fake")
    registry.reset()

    src = tmp_path / "src.mp4"
    src.write_bytes(b"video")
    captured = {}

    monkeypatch.setattr(pipeline.renderer, "probe_video",
                        lambda p, **k: SimpleNamespace(duration=14.0, width=1080,
                                                       height=1920, has_audio=True))

    def fake_render(source, segments, **kwargs):
        captured["template"] = kwargs.get("template")

    monkeypatch.setattr(pipeline.renderer, "render_clip", fake_render)

    job = storage.create_job(
        source_type="file", source_path=str(src),
        template_path=_template_file(tmp_path),
        settings={"auto_render": True, "preset_id": "capcut"},
    )
    pipeline.process_job(job)

    done = storage.get_job(job.id)
    assert done is not None and done.status == storage.JOB_DONE
    template = captured["template"]
    assert template["subtitle"]["highlight_color"] == "#00FF66"  # capcut
    assert template["hook"]["box_radius"] == 24


# ---- additive job payload --------------------------------------------------

def test_job_payload_exposes_preset_id(client):
    parent = storage.create_job(source_type="file", source_name="p.mp4")
    storage.update_job(parent.id, settings={"preset_id": "capcut"})

    data = client.get(f"/api/jobs/{parent.id}").json()
    assert data["preset_id"] == "capcut"

    summary = next(j for j in client.get("/api/jobs").json() if j["id"] == parent.id)
    assert summary["preset_id"] == "capcut"
