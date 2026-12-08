"""Hermetic tests for AI Motion Director (LLM storyboarding + API + pipeline)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import cancel as cancel_mod
from app import config, pipeline, storage
from app.adapters import registry
from app.errors import AnalyzerError
from app.media import motion_director, remotion_renderer, transcriber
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
    registry.reset()
    yield


def _sample_words() -> list[dict]:
    return [
        {"text": "Percaya", "start": 0.1, "end": 0.6},
        {"text": "diri", "start": 0.6, "end": 1.1},
        {"text": "muncul", "start": 1.1, "end": 1.7},
        {"text": "saat", "start": 2.0, "end": 2.4},
        {"text": "lu", "start": 2.4, "end": 2.7},
        {"text": "menepati", "start": 2.8, "end": 3.4},
        {"text": "janji", "start": 3.4, "end": 4.0},
        {"text": "bukan", "start": 4.5, "end": 5.0},
        {"text": "bohongin", "start": 5.1, "end": 5.8},
        {"text": "diri", "start": 5.9, "end": 6.4},
        {"text": "sendiri.", "start": 6.5, "end": 7.5},
    ]


def _sample_segments() -> list[Segment]:
    return [
        Segment(
            start=0.0,
            end=4.2,
            text="Percaya diri muncul saat lu menepati janji",
            words=[Word(w["start"], w["end"], w["text"]) for w in _sample_words()[:7]],
        ),
        Segment(
            start=4.4,
            end=8.5,
            text="bukan bohongin diri sendiri.",
            words=[Word(w["start"], w["end"], w["text"]) for w in _sample_words()[7:]],
        ),
    ]


class _FakeDirectorLLM:
    def __init__(self, response: str | Exception, model: str = "fake-director"):
        self._response = response
        self.model = model
        self.calls = 0

    def chat(self, messages, *, json_mode: bool = True) -> str:
        self.calls += 1
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


def test_motion_director_parses_llm_json_and_closes_gaps():
    fenced_payload = """```json
    {
      "scenes": [
        {
          "id": "s1",
          "type": "speaker_punch",
          "start_s": 0.3,
          "end_s": 2.6,
          "speaker_layout": "fullscreen_punch",
          "transition": "morph",
          "punch_word": "janji"
        },
        {
          "id": "s2",
          "type": "contrast_strike",
          "start_s": 3.1,
          "end_s": 6.0,
          "speaker_layout": "hidden",
          "transition": "morph",
          "strike_text": "TERUS BOHONGIN DIRI SENDIRI",
          "reveal_text": "MENEPATI JANJI KE DIRI SENDIRI",
          "highlight_word": "janji",
          "subline": "KEPERCAYAAN DIRI TUMBUH DARI BUKTI"
        },
        {
          "id": "s3",
          "type": "speaker_punch",
          "start_s": 6.2,
          "end_s": 8.0,
          "speaker_layout": "fullscreen_punch",
          "transition": "morph",
          "punch_word": "sendiri"
        }
      ]
    }
    ```"""
    fake_llm = _FakeDirectorLLM(fenced_payload)
    res = motion_director.generate_motion_plan(
        _sample_words(),
        duration=8.5,
        hook_text="Percaya diri muncul saat menepati janji",
        topic="Janji Diri",
        mode="hybrid",
        llm=fake_llm,
    )
    assert res.source == "llm"
    assert res.model == "fake-director"
    assert len(res.scenes) == 3
    # Enforces gapless [0.0, duration]
    assert res.scenes[0]["start_s"] == 0.0
    assert res.scenes[-1]["end_s"] == 8.5
    assert res.scenes[0]["end_s"] == res.scenes[1]["start_s"]
    assert res.scenes[1]["end_s"] == res.scenes[2]["start_s"]
    # Softens shouting ALL-CAPS into natural sentence case
    assert res.scenes[1]["type"] == "contrast_strike"
    assert res.scenes[1]["strike_text"] == "Terus bohongin diri sendiri"
    assert res.scenes[1]["reveal_text"] == "Menepati janji ke diri sendiri"
    assert res.scenes[1]["subline"] == "Kepercayaan diri tumbuh dari bukti"
    assert res.scenes[1]["highlight_word"] == "janji"
    assert motion_director._soften_shouting_caps("PAKAI AI UNTUK KPI HARIAN") == "Pakai AI untuk KPI harian"


def test_motion_director_falls_back_on_llm_error_or_invalid_json():
    broken_llm = _FakeDirectorLLM(AnalyzerError("proxy offline"))
    res_err = motion_director.generate_motion_plan(
        _sample_words(),
        duration=8.5,
        hook_text="Percaya diri",
        topic="Janji Diri",
        mode="hybrid",
        llm=broken_llm,
    )
    assert res_err.source == "fallback"
    assert res_err.model == "deterministic"
    assert "proxy offline" in res_err.warning
    assert len(res_err.scenes) >= 2
    assert res_err.scenes[0]["start_s"] == 0.0
    assert res_err.scenes[-1]["end_s"] == 8.5

    # Wrong JSON shape (like FakeLLM's `{"clips": [...]}`) also triggers clean fallback
    wrong_shape_llm = _FakeDirectorLLM(json.dumps({"clips": [{"start": 0, "end": 5}]}))
    res_bad = motion_director.generate_motion_plan(
        _sample_words(),
        duration=8.5,
        hook_text="Percaya diri",
        topic="Janji Diri",
        mode="hybrid",
        llm=wrong_shape_llm,
    )
    assert res_bad.source == "fallback"
    assert len(res_bad.scenes) >= 2
    assert res_bad.warning


def test_motion_director_respects_cancel_token():
    tok = cancel_mod.CancelToken("cancel-dir")
    tok.cancel()
    with pytest.raises(cancel_mod.JobCancelled):
        motion_director.generate_motion_plan(
            _sample_words(),
            duration=8.5,
            llm=_FakeDirectorLLM("{}"),
            token=tok,
        )

    # Cancel triggered inside LLM call is not swallowed into fallback
    tok2 = cancel_mod.CancelToken("cancel-dir-2")

    class _AbortLLM:
        def chat(self, messages, *, json_mode: bool = True) -> str:
            tok2.cancel()
            raise cancel_mod.JobCancelled("aborted mid-call")

    with pytest.raises(cancel_mod.JobCancelled):
        motion_director.generate_motion_plan(
            _sample_words(),
            duration=8.5,
            llm=_AbortLLM(),
            token=tok2,
        )


def test_motion_director_respects_faceless_mode():
    ai_json = json.dumps({
        "scenes": [
            {
                "id": "s1",
                "type": "speaker_punch",
                "start_s": 0.0,
                "end_s": 3.0,
                "speaker_layout": "fullscreen_punch",
                "lines": ["Percaya diri"],
            },
            {
                "id": "s2",
                "type": "kinetic_slam",
                "start_s": 3.0,
                "end_s": 8.5,
                "speaker_layout": "pip_tr",
                "lines": ["Tepati janji sendiri"],
                "highlight_word": "janji",
            },
        ]
    })
    res = motion_director.generate_motion_plan(
        _sample_words(),
        duration=8.5,
        mode="faceless",
        llm=_FakeDirectorLLM(ai_json),
    )
    assert res.source == "llm"
    assert all(s["speaker_layout"] == "hidden" for s in res.scenes)
    assert all(s["type"] != "speaker_punch" for s in res.scenes)


def test_pipeline_auto_directs_motion_scenes_and_persists(tmp_path, monkeypatch):
    src = tmp_path / "uploads" / "src.mp4"
    src.write_bytes(b"video")
    parent = storage.create_job(source_type="file", source_name="demo", source_path=str(src))
    clip = storage.Clip(
        id="clip-dir-pipe-1",
        job_id=parent.id,
        idx=0,
        start_s=0.0,
        end_s=8.5,
        viral_score=90,
        hook="Percaya diri muncul",
        topic="Janji Diri",
    )
    storage.replace_clips(parent.id, [clip])

    ai_json = json.dumps({
        "scenes": [
            {
                "id": "ai-1",
                "type": "speaker_punch",
                "start_s": 0.0,
                "end_s": 2.8,
                "speaker_layout": "fullscreen_punch",
            },
            {
                "id": "ai-2",
                "type": "contrast_strike",
                "start_s": 2.8,
                "end_s": 6.0,
                "speaker_layout": "hidden",
                "strike_text": "bohongin diri sendiri",
                "reveal_text": "menepati janji diri",
                "highlight_word": "janji",
            },
            {
                "id": "ai-3",
                "type": "speaker_punch",
                "start_s": 6.0,
                "end_s": 8.5,
                "speaker_layout": "fullscreen_punch",
            },
        ]
    })

    monkeypatch.setattr(
        pipeline.renderer,
        "probe_video",
        lambda p, **k: VideoInfo(duration=20.0, width=1920, height=1080, has_audio=True),
    )
    monkeypatch.setattr(
        registry,
        "get_transcriber",
        lambda: SimpleNamespace(
            transcribe=lambda vp, wd, **kw: Transcript(language="id", duration=20.0, segments=_sample_segments())
        ),
    )
    monkeypatch.setattr(registry, "get_llm", lambda: _FakeDirectorLLM(ai_json, model="test-llm"))

    captured = {}

    def fake_remotion(*args, **kwargs):
        captured["motion"] = kwargs.get("motion")
        out = kwargs["out_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"mp4-bytes")
        return out

    monkeypatch.setattr(remotion_renderer, "render_clip_remotion", fake_remotion)

    render_job = storage.create_job(
        source_type="clip_render",
        settings={
            "kind": "render_clip",
            "job_id": parent.id,
            "clip_id": clip.id,
            "style_overrides": {
                "render_engine": "remotion",
                "motion": {"mode": "hybrid", "theme": "claude_editorial"},
            },
        },
    )
    pipeline.render_clip_job(render_job)

    assert captured["motion"]["plan_source"] == "llm"
    assert len(captured["motion"]["scenes"]) == 3
    assert captured["motion"]["scenes"][1]["type"] == "contrast_strike"
    updated = storage.get_clip(clip.id)
    assert updated is not None
    assert updated.style_overrides["motion"]["plan_source"] == "llm"
    assert len(updated.style_overrides["motion"]["scenes"]) == 3


def test_api_post_clip_motion_plan_generates_and_saves(tmp_path, monkeypatch):
    from app.web import app

    src = tmp_path / "uploads" / "src.mp4"
    src.write_bytes(b"video")
    parent = storage.create_job(source_type="file", source_name="demo", source_path=str(src))
    clip = storage.Clip(
        id="clip-dir-api-1",
        job_id=parent.id,
        idx=0,
        start_s=0.0,
        end_s=8.5,
        viral_score=91,
        hook="Percaya diri muncul saat menepati janji",
        topic="Janji Diri",
    )
    storage.replace_clips(parent.id, [clip])

    ai_json = json.dumps({
        "scenes": [
            {"id": "a1", "type": "speaker_punch", "start_s": 0.0, "end_s": 3.0, "speaker_layout": "fullscreen_punch"},
            {"id": "a2", "type": "kinetic_slam", "start_s": 3.0, "end_s": 6.2, "speaker_layout": "hidden", "lines": ["Tepati janji diri"], "highlight_word": "janji"},
            {"id": "a3", "type": "speaker_punch", "start_s": 6.2, "end_s": 8.5, "speaker_layout": "fullscreen_punch"},
        ]
    })

    monkeypatch.setattr(
        transcriber,
        "transcribe",
        lambda vp, wd, **kw: Transcript(language="id", duration=20.0, segments=_sample_segments()),
    )
    monkeypatch.setattr(registry, "get_llm", lambda: _FakeDirectorLLM(ai_json, model="api-director"))

    client = TestClient(app)
    resp = client.post(
        f"/api/clips/{clip.id}/motion-plan",
        json={"mode": "hybrid", "theme": "claude_editorial", "save": True},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "llm"
    assert body["model"] == "api-director"
    assert body["saved"] is True
    assert len(body["scenes"]) == 3
    assert body["scenes"][1]["type"] == "kinetic_slam"

    saved_clip = storage.get_clip(clip.id)
    assert saved_clip is not None
    assert saved_clip.style_overrides["render_engine"] == "remotion"
    assert saved_clip.style_overrides["motion"]["plan_source"] == "llm"
    assert len(saved_clip.style_overrides["motion"]["scenes"]) == 3

    bad_mode = client.post(f"/api/clips/{clip.id}/motion-plan", json={"mode": "invalid_mode"})
    assert bad_mode.status_code == 400
    bad_theme = client.post(f"/api/clips/{clip.id}/motion-plan", json={"theme": "invalid_theme"})
    assert bad_theme.status_code == 400
