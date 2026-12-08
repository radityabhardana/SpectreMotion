"""Hermetic UI & integration tests for Tahap 3: Claude Motion Studio UI."""

from __future__ import annotations

import json
import re
import subprocess
import shutil
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import config, pipeline, storage
from app.adapters import registry
from app.media import remotion_renderer
from app.media.renderer import VideoInfo
from app.media.transcriber import Segment, Transcript, Word


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    tmpl = tmp_path / "template.json"
    tmpl.write_text(json.dumps({"hook": {"font_size": 64, "highlight_color": "#00FF66"}}), encoding="utf-8")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "TEMPLATE_PATH", tmpl)
    monkeypatch.setattr(config, "APP_TOKEN", "")
    monkeypatch.delenv("SPECTRE_PERSONAL", raising=False)
    for d in (config.UPLOAD_DIR, config.OUTPUT_DIR, config.WORK_DIR, config.TRANSCRIPT_CACHE_DIR):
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


def _extract_inline_scripts(html: str) -> list[str]:
    return [
        m.group(1)
        for m in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.IGNORECASE | re.DOTALL)
        if m.group(1).strip()
    ]


def test_studio_and_history_render_motion_presets(client):
    for path in ("/studio", "/history"):
        res = client.get(path)
        assert res.status_code == 200
        html = res.text
        assert "motion-preset-gallery" in html
        assert "MOTION_PRESET_ITEMS" in html
        assert "claude_editorial" in html
        assert 'value="motion:claude_editorial"' in html
        assert "Claude Editorial" in html
        assert "Riwayat sesi" in html
        assert "Gaya visual" in html
        assert "preset-mini-specimen" in html
        assert "/static/style.css?v=studio71" in html
        # Classic FFmpeg subtitle preset UI & server telemetry bar removed; 100% Living Desk + Anti-slop invariants
        assert "Gaya Subtitle Klasik" not in html
        assert "Pilih Tema Claude Motion" not in html
        assert "preset-popover-desc" not in html
        assert "preset-section-label" not in html
        assert 'id="active-queue-strip"' not in html
        assert "Refresh tiap 5s" not in html
        assert 'id="preset-gallery"' not in html
        assert 'id="sys-health"' not in html
        assert "DEFAULT_PRESET_ITEMS" not in html
        assert "Alex Hormozi" not in html
        assert "CapCut Modern" not in html
        assert "workspace-shell" in html
        assert "ws-composer" in html
        assert "ws-live-stage" in html
        assert "ws-style-strip" not in html
        assert "btn-open-yt-drawer" in html
        assert "yt-explorer-drawer" in html
        assert "yt-video-search-input" in html
        assert "btn-open-history-drawer" in html
        assert "history-drawer" in html
        assert "ws-recent-microbar" in html
        assert "ws-channels-rail" not in html
        assert "channels-sidebar-aside" not in html
        assert "checklist-grid" not in html
        assert "&#9889;" not in html

    # Also verify landing/login share bumped cache-buster
    assert "/static/style.css?v=studio71" in client.get("/login").text
    assert "/static/style.css?v=studio71" in client.get("/").text


def test_create_job_with_motion_preset_sets_remotion_settings(client):
    res_ok = client.post(
        "/api/jobs",
        data={
            "source_type": "url",
            "url": "https://youtu.be/motion_demo",
            "preset_id": "motion:darkroom_tech",
            "auto_render": "false",
        },
    )
    assert res_ok.status_code == 200
    job = storage.get_job(res_ok.json()["job_id"])
    assert job is not None
    assert job.settings["preset_id"] == "motion:darkroom_tech"
    assert job.settings["render_engine"] == "remotion"
    assert job.settings["motion"] == {
        "theme": "darkroom_tech",
        "mode": "hybrid",
        "auto_direct": True,
    }

    job_api = client.get(f"/api/jobs/{job.id}").json()
    assert job_api["render_engine"] == "remotion"
    assert job_api["motion"]["theme"] == "darkroom_tech"

    res_bad = client.post(
        "/api/jobs",
        data={
            "source_type": "url",
            "url": "https://youtu.be/motion_bad",
            "preset_id": "motion:nonexistent",
            "auto_render": "false",
        },
    )
    assert res_bad.status_code == 200
    bad_job = storage.get_job(res_bad.json()["job_id"])
    assert bad_job is not None
    assert "render_engine" not in (bad_job.settings or {})


def test_job_page_renders_motion_studio_tab_and_preserves_invariants(client):
    job = storage.create_job(
        source_type="url",
        source_name="Studio Motion Demo",
        source_url="https://youtu.be/demo",
        settings={
            "preset_id": "motion:claude_editorial",
            "render_engine": "remotion",
            "motion": {"theme": "claude_editorial", "mode": "hybrid", "auto_direct": True},
        },
    )
    clip = storage.Clip(
        id="clip-ui-1",
        job_id=job.id,
        idx=0,
        start_s=0.0,
        end_s=9.0,
        viral_score=92,
        hook="Tes hook motion",
        topic="Editorial",
    )
    storage.replace_clips(job.id, [clip])

    res = client.get(f"/jobs/{job.id}")
    assert res.status_code == 200
    html = res.text

    # Tahap 3 Studio controls & live preview containers (pure Claude Motion UI)
    for token in (
        "ed-tab-motion",
        "ed-panel-motion",
        "ed-motion-theme-grid",
        "btn-motion-generate-ai",
        "ed-motion-scenes-list",
        "live-motion-stage",
        "capcut-motion-scenes-track",
        "MOTION_PRESETS",
        "curation-motion-badge",
        "/static/style.css?v=studio71",
    ):
        assert token in html

    # Classic FFmpeg UI controls are completely removed
    for classic_token in (
        'id="engine-ffmpeg"',
        "FFmpeg Klasik",
        'id="ed-tab-text"',
        'id="ed-panel-text"',
        'id="hk-preset-capcut"',
        'id="brandkit-gallery"',
    ):
        assert classic_token not in html

    # Hard test-locked invariants intact
    assert '<video id="ed-video" playsinline loop' in html
    assert '<video id="ed-video" playsinline muted loop' not in html
    assert 'id="ed-facetrack-btn"' in html
    assert 'id="btn-cancel"' in html
    assert 'id="btn-delete-job"' in html


def test_inline_scripts_have_valid_js_syntax(client, tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable for syntax check")
    job = storage.create_job(source_type="url", source_name="Syntax Check", source_url="https://youtu.be/syntax")
    clip = storage.Clip(
        id="clip-syntax-1",
        job_id=job.id,
        idx=0,
        start_s=0.0,
        end_s=8.0,
        viral_score=85,
        hook="Hook *kata* uji",
        topic="Topik",
    )
    storage.replace_clips(job.id, [clip])

    for idx, url in enumerate(("/studio", f"/jobs/{job.id}")):
        html = client.get(url).text
        for s_idx, script_src in enumerate(_extract_inline_scripts(html)):
            js_file = tmp_path / f"check_{idx}_{s_idx}.js"
            js_file.write_text(script_src, encoding="utf-8")
            proc = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
            assert proc.returncode == 0, f"JS syntax error on {url} script #{s_idx}: {proc.stderr}"


def test_quick_render_honors_saved_clip_motion_overrides(client, tmp_path, monkeypatch):
    src = tmp_path / "uploads" / "src.mp4"
    src.write_bytes(b"video")
    parent = storage.create_job(source_type="file", source_name="demo", source_path=str(src))
    clip = storage.Clip(
        id="clip-quick-motion",
        job_id=parent.id,
        idx=0,
        start_s=0.0,
        end_s=8.5,
        viral_score=88,
        hook="Quick render hook",
        topic="Motion",
    )
    storage.replace_clips(parent.id, [clip])

    saved_scenes = [
        {"id": "s1", "type": "speaker_punch", "start_s": 0.0, "end_s": 3.0, "speaker_layout": "fullscreen_punch"},
        {"id": "s2", "type": "kinetic_slam", "start_s": 3.0, "end_s": 8.5, "speaker_layout": "hidden", "lines": ["Pesan utama"]},
    ]
    patch_res = client.patch(
        f"/api/clips/{clip.id}",
        json={
            "style_overrides": {
                "render_engine": "remotion",
                "motion": {
                    "mode": "hybrid",
                    "theme": "midnight_gold",
                    "auto_direct": False,
                    "scenes": saved_scenes,
                },
            }
        },
    )
    assert patch_res.status_code == 200

    monkeypatch.setattr(
        pipeline.renderer,
        "probe_video",
        lambda p, **k: VideoInfo(duration=20.0, width=1920, height=1080, has_audio=True),
    )
    monkeypatch.setattr(
        registry,
        "get_transcriber",
        lambda: SimpleNamespace(
            transcribe=lambda vp, wd, **kw: Transcript(
                language="id",
                duration=20.0,
                segments=[Segment(start=0.0, end=8.5, text="Tes cepat", words=[Word(0.1, 0.5, "Tes"), Word(0.6, 1.0, "cepat")])],
            )
        ),
    )

    called = {}

    def fake_remotion(*args, **kwargs):
        called["motion"] = kwargs.get("motion")
        out = kwargs["out_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"mp4")
        return out

    monkeypatch.setattr(remotion_renderer, "render_clip_remotion", fake_remotion)
    monkeypatch.setattr(
        pipeline.renderer,
        "render_clip",
        lambda *a, **k: pytest.fail("FFmpeg renderer should not run when saved clip override sets remotion"),
    )

    # Emulate Quick Render / Render All: render_clip job with NO style_overrides in payload
    render_job = storage.create_job(
        source_type="clip_render",
        settings={
            "kind": "render_clip",
            "job_id": parent.id,
            "clip_id": clip.id,
        },
    )
    pipeline.render_clip_job(render_job)

    assert called["motion"]["theme"] == "midnight_gold"
    assert len(called["motion"]["scenes"]) == 2
    assert storage.get_clip(clip.id).rendered is True


def test_brand_kit_supports_claude_motion_overrides(client):
    res = client.post(
        "/api/brand-kits",
        json={
            "name": "Editorial Motion Kit",
            "style_overrides": {
                "render_engine": "remotion",
                "motion": {
                    "mode": "hybrid",
                    "theme": "claude_editorial",
                    "auto_direct": True,
                    "show_captions": True,
                },
            },
        },
    )
    assert res.status_code == 200
    kits = client.get("/api/brand-kits").json()["kits"]
    assert len(kits) == 1
    assert kits[0]["name"] == "Editorial Motion Kit"
    assert kits[0]["style_overrides"]["render_engine"] == "remotion"
    assert kits[0]["style_overrides"]["motion"]["theme"] == "claude_editorial"
