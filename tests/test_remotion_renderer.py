"""Hermetic tests for the Remotion (Claude Motion) renderer bridge & API."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import cancel as cancel_mod
from app import config, pipeline, storage
from app.media import remotion_renderer
from app.media.renderer import VideoInfo
from app.media.transcriber import Segment, Transcript, Word


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "APP_TOKEN", "")
    for d in (config.UPLOAD_DIR, config.OUTPUT_DIR, config.WORK_DIR, config.TRANSCRIPT_CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)
    storage.init_db()
    yield


def _sample_segments() -> list[Segment]:
    return [
        Segment(
            start=10.0,
            end=13.0,
            text="Banyak orang salah paham soal uang.",
            words=[
                Word(10.0, 10.4, "Banyak"),
                Word(10.5, 10.9, "orang"),
                Word(11.0, 11.4, "salah"),
                Word(11.5, 12.0, "paham"),
                Word(12.1, 12.4, "soal"),
                Word(12.5, 13.0, "uang."),
            ],
        ),
        Segment(
            start=13.5,
            end=17.2,
            text="Sekitar 90% keputusan finansial dipicu emosi bukan logika.",
            words=[
                Word(13.5, 14.0, "Sekitar"),
                Word(14.1, 14.6, "90%"),
                Word(14.7, 15.2, "keputusan"),
                Word(15.3, 15.8, "finansial"),
                Word(15.9, 16.3, "dipicu"),
                Word(16.4, 16.7, "emosi"),
                Word(16.8, 17.0, "bukan"),
                Word(17.0, 17.2, "logika."),
            ],
        ),
        Segment(
            start=18.0,
            end=21.5,
            text="Percaya diri muncul saat kamu menepati janji sendiri.",
            words=[],  # exercise even-split fallback
        ),
    ]


def test_extract_clip_words_rebases_and_applies_overrides():
    words = remotion_renderer.extract_clip_words(
        _sample_segments(),
        clip_start=10.0,
        clip_end=22.0,
        words_override=[
            {"i": 0, "text": "Mayoritas", "highlight": True},
            {"i": 1, "text": ""},  # delete word
            {"i": 5, "color": "#D97757"},
        ],
    )
    assert words[0]["text"] == "Mayoritas"
    assert words[0]["highlight"] is True
    assert words[0]["start"] == 0.0
    # Word index 1 ("orang") was deleted
    assert words[1]["text"] == "salah"
    # Fallback segment (empty .words) was evenly split
    assert any(w["text"] == "Percaya" for w in words)
    assert any(w.get("color") == "#D97757" for w in words)


def test_build_default_beats_detects_stat_and_callout_non_overlapping():
    words = remotion_renderer.extract_clip_words(_sample_segments(), 10.0, 22.0)
    beats = remotion_renderer.build_default_beats(
        words,
        duration=12.0,
        hook_text="Uang bukan nilai dirimu",
        topic="Mindset Finansial",
        mode="hybrid",
        hook_duration_s=3.0,
    )
    assert len(beats) >= 1
    stat_beats = [b for b in beats if b["type"] == "stat"]
    assert len(stat_beats) == 1
    assert stat_beats[0]["numeric_value"] == 90.0
    assert stat_beats[0]["value_suffix"] == "%"
    assert stat_beats[0]["layout"] == "cutaway"
    # All beats stay inside [0, duration] and after hook window
    for b in beats:
        assert 0.0 <= b["start_s"] < b["end_s"] <= 12.0


def test_render_clip_remotion_writes_props_and_atomic_output(tmp_path, monkeypatch):
    source = tmp_path / "src.mp4"
    source.write_bytes(b"fake")
    out_path = tmp_path / "output" / "clip_remotion.mp4"
    work_dir = tmp_path / "work" / "job1"

    monkeypatch.setattr(remotion_renderer, "resolve_remotion_cli", lambda *a, **k: ["node", "remotion-cli.js"])
    monkeypatch.setattr(
        remotion_renderer.renderer,
        "probe_video",
        lambda p, **k: VideoInfo(duration=30.0, width=1920, height=1080, has_audio=True),
    )

    def fake_prepare(src, *, public_dir, **kwargs):
        public_dir.mkdir(parents=True, exist_ok=True)
        (public_dir / "clip.mp4").write_bytes(b"mp4-cut")
        return "clip.mp4", 12.0, True

    monkeypatch.setattr(remotion_renderer, "prepare_clip_media", fake_prepare)
    monkeypatch.setattr(remotion_renderer.renderer, "_apply_faststart", lambda *a, **k: None)

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["cwd"] = kwargs.get("cwd")
        out_arg = Path(cmd[cmd.index("ClaudeMotionShort") + 1])
        out_arg.write_bytes(b"rendered-mp4-bytes")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    res = remotion_renderer.render_clip_remotion(
        source,
        _sample_segments(),
        start=10.0,
        end=22.0,
        out_path=out_path,
        work_dir=work_dir,
        hook_text="Uang bukan nilai dirimu",
        topic="Mindset",
        motion={"mode": "hybrid", "theme": "claude_editorial"},
    )
    assert res == out_path
    assert out_path.read_bytes() == b"rendered-mp4-bytes"
    assert not out_path.with_name(f"{out_path.stem}.part.mp4").exists()

    props = json.loads((work_dir / "props.json").read_text(encoding="utf-8"))
    assert props["mode"] == "hybrid"
    assert props["theme"] == "claude_editorial"
    assert props["mediaFile"] == "clip.mp4"
    assert props["width"] == 1080 and props["height"] == 1920
    assert len(props["words"]) > 0
    assert len(props["scenes"]) >= 3
    assert len(props["beats"]) >= 1
    assert "--public-dir" in captured["cmd"]
    assert "--props" in captured["cmd"]


def test_render_clip_remotion_respects_cancel_token(tmp_path, monkeypatch):
    source = tmp_path / "src.mp4"
    source.write_bytes(b"fake")
    tok = cancel_mod.CancelToken("job-cancel")
    tok.cancel()
    with pytest.raises(cancel_mod.JobCancelled):
        remotion_renderer.render_clip_remotion(
            source,
            [],
            start=0.0,
            end=5.0,
            out_path=tmp_path / "out.mp4",
            work_dir=tmp_path / "work",
            token=tok,
        )


def test_pipeline_dispatches_to_remotion_engine(tmp_path, monkeypatch):
    from app.adapters import registry

    src = tmp_path / "uploads" / "src.mp4"
    src.write_bytes(b"video")
    parent = storage.create_job(source_type="file", source_name="demo", source_path=str(src))
    clip = storage.Clip(
        id="clip-remotion-1",
        job_id=parent.id,
        idx=0,
        start_s=0.0,
        end_s=10.0,
        viral_score=90,
        hook="Hook uji",
        topic="Topik uji",
    )
    storage.replace_clips(parent.id, [clip])

    called = {}
    monkeypatch.setattr(
        pipeline.renderer,
        "probe_video",
        lambda p, **k: VideoInfo(duration=30.0, width=1920, height=1080, has_audio=True),
    )

    class _FakeTranscriber:
        def transcribe(self, video_path, work_dir, *, token=None):
            return Transcript(language="id", duration=30.0, segments=_sample_segments())

    monkeypatch.setattr(registry, "get_transcriber", lambda: _FakeTranscriber())

    def fake_remotion(*args, **kwargs):
        called["motion"] = kwargs.get("motion")
        called["topic"] = kwargs.get("topic")
        out = kwargs["out_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"remotion-mp4")
        return out

    monkeypatch.setattr(remotion_renderer, "render_clip_remotion", fake_remotion)
    monkeypatch.setattr(
        pipeline.renderer,
        "render_clip",
        lambda *a, **k: pytest.fail("FFmpeg renderer should not run when render_engine=remotion"),
    )

    render_job = storage.create_job(
        source_type="clip_render",
        settings={
            "kind": "render_clip",
            "job_id": parent.id,
            "clip_id": clip.id,
            "style_overrides": {
                "render_engine": "remotion",
                "motion": {"mode": "hybrid", "theme": "darkroom_tech", "auto_direct": False},
            },
        },
    )
    pipeline.render_clip_job(render_job)

    assert called["motion"] == {"mode": "hybrid", "theme": "darkroom_tech", "auto_direct": False}
    assert called["topic"] == "Topik uji"
    updated_clip = storage.get_clip(clip.id)
    assert updated_clip is not None and updated_clip.rendered is True


def test_api_motion_presets_and_validation():
    from app.web import _validate_style_overrides, app
    from fastapi import HTTPException

    _validate_style_overrides({
        "render_engine": "remotion",
        "motion": {
            "mode": "hybrid",
            "theme": "claude_editorial",
            "show_hook": True,
            "show_captions": True,
            "hook_duration_s": 3.0,
            "beats": [{"id": "b1", "type": "stat", "layout": "cutaway", "start_s": 3.5, "end_s": 6.5, "title": "Test"}],
        },
    })

    with pytest.raises(HTTPException) as exc1:
        _validate_style_overrides({"render_engine": "unknown"})
    assert exc1.value.status_code == 400

    with pytest.raises(HTTPException) as exc2:
        _validate_style_overrides({"render_engine": "remotion", "motion": {"theme": "invalid_theme"}})
    assert exc2.value.status_code == 400

    client = TestClient(app)
    resp = client.get("/api/motion/presets")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["presets"]) == 5
    assert any(p["id"] == "claude_editorial" for p in data["presets"])
    assert "hybrid" in data["modes"]
    assert "cursor_ui" in data["scene_types"]


def test_build_default_scenes_gapless_multi_archetype():
    words = remotion_renderer.extract_clip_words(_sample_segments(), 10.0, 22.0)
    scenes = remotion_renderer.build_default_scenes(
        words,
        duration=12.0,
        hook_text="Uang bukan nilai *dirimu*",
        topic="Mindset Finansial",
        mode="hybrid",
    )
    assert len(scenes) == 3
    assert scenes[0]["start_s"] == 0.0
    assert scenes[-1]["end_s"] == 12.0
    for idx in range(len(scenes) - 1):
        assert abs(scenes[idx]["end_s"] - scenes[idx + 1]["start_s"]) < 1e-3
    for s in scenes:
        assert (s["end_s"] - s["start_s"]) >= 2.0

    types = {s["type"] for s in scenes}
    assert "speaker_punch" in types
    assert "data_orbit" in types  # detected 90% in sample segments

    # Non-numeric clip with negative contrast phrase should pick contrast_strike cutaway
    contrast_words = [
        {"text": "Berhenti", "start": 0.2, "end": 0.8},
        {"text": "bohongin", "start": 0.9, "end": 1.6},
        {"text": "diri", "start": 1.7, "end": 2.2},
        {"text": "sendiri.", "start": 2.3, "end": 3.0},
    ]
    contrast_scenes = remotion_renderer.build_default_scenes(
        contrast_words,
        duration=9.0,
        hook_text="Percaya diri muncul saat menepati janji",
        topic="Janji Diri",
        mode="hybrid",
    )
    assert len(contrast_scenes) == 3
    assert contrast_scenes[1]["type"] == "contrast_strike"
    assert contrast_scenes[1]["speaker_layout"] == "hidden"

    # Faceless mode must force every scene speaker_layout to hidden & no speaker_punch
    faceless_scenes = remotion_renderer.build_default_scenes(
        words,
        duration=12.0,
        hook_text="Uang bukan nilai dirimu",
        topic="Mindset Finansial",
        mode="faceless",
    )
    assert all(s["speaker_layout"] == "hidden" for s in faceless_scenes)
    assert all(s["type"] != "speaker_punch" for s in faceless_scenes)


def test_api_validates_motion_scenes():
    from app.web import _validate_style_overrides
    from fastapi import HTTPException

    _validate_style_overrides({
        "render_engine": "remotion",
        "motion": {
            "mode": "hybrid",
            "theme": "claude_editorial",
            "auto_direct": True,
            "scenes": [
                {
                    "id": "s1",
                    "type": "cursor_ui",
                    "speaker_layout": "pip_tr",
                    "transition": "wipe",
                    "start_s": 0.0,
                    "end_s": 2.4,
                    "title": "Action Checklist",
                }
            ],
        },
    })

    with pytest.raises(HTTPException) as exc0:
        _validate_style_overrides({
            "render_engine": "remotion",
            "motion": {"auto_direct": "yes"},
        })
    assert exc0.value.status_code == 400

    with pytest.raises(HTTPException) as exc1:
        _validate_style_overrides({
            "render_engine": "remotion",
            "motion": {"scenes": [{"type": "invalid_scene", "start_s": 0, "end_s": 2}]},
        })
    assert exc1.value.status_code == 400

    with pytest.raises(HTTPException) as exc2:
        _validate_style_overrides({
            "render_engine": "remotion",
            "motion": {"scenes": [{"type": "kinetic_slam", "speaker_layout": "bad_layout"}]},
        })
    assert exc2.value.status_code == 400
