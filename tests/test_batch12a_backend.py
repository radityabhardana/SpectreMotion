"""Batch 12a backend: aspect ratio (9:16, 4:5, 1:1) for clip rendering.

Hermetic except for one real-ffmpeg render proof. Temp DB/paths.
"""

import io
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.media import renderer
from app.media.overlay import render_overlay

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe tidak tersedia",
)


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


def _clip():
    job = storage.create_job(source_type="file", source_name="src.mp4")
    clip = storage.Clip(id="aspectclip", job_id=job.id, idx=0, start_s=0.0, end_s=5.0)
    storage.replace_clips(job.id, [clip])
    return clip


# ---- resolve_canvas --------------------------------------------------------

def test_resolve_canvas_three_ratios():
    assert renderer.resolve_canvas("9:16") == (1080, 1920)
    assert renderer.resolve_canvas("4:5") == (1080, 1350)
    assert renderer.resolve_canvas("1:1") == (1080, 1080)


def test_resolve_canvas_default_is_9x16():
    assert renderer.resolve_canvas(None) == renderer.resolve_canvas("9:16")


def test_resolve_canvas_invalid_raises():
    with pytest.raises(ValueError):
        renderer.resolve_canvas("4:3")


# ---- build_filter_chain per layout -----------------------------------------

def _horizontal():
    return renderer.VideoInfo(duration=5, width=1920, height=1080, has_audio=True)


def test_portrait_uses_target_canvas_4x5_and_1x1():
    chain = renderer.build_filter_chain(_horizontal(), "'x.ass'", aspect="4:5")
    assert "scale=1080:1350:force_original_aspect_ratio=increase" in chain
    assert "crop=1080:1350" in chain
    assert "1920" not in chain

    chain = renderer.build_filter_chain(_horizontal(), "'x.ass'", aspect="1:1")
    assert "crop=1080:1080" in chain
    assert "1920" not in chain


def test_landscape_letterboxes_to_target_canvas():
    chain = renderer.build_filter_chain(_horizontal(), "'x.ass'", layout_mode="landscape",
                                        aspect="4:5")
    assert "pad=1080:1350" in chain
    assert "force_original_aspect_ratio=decrease" in chain
    assert "1920" not in chain

    chain = renderer.build_filter_chain(_horizontal(), "'x.ass'", layout_mode="landscape",
                                        aspect="1:1")
    assert "pad=1080:1080" in chain


def test_background_fills_target_canvas():
    chain = renderer.build_filter_chain(_horizontal(), "'x.ass'", layout_mode="background",
                                        aspect="4:5")
    assert "scale=1080:1350:force_original_aspect_ratio=increase" in chain
    assert "crop=1080:1350" in chain
    assert "scale=1080:1350:force_original_aspect_ratio=decrease" in chain
    assert "1920" not in chain

    chain = renderer.build_filter_chain(_horizontal(), "'x.ass'", layout_mode="background",
                                        aspect="1:1")
    assert "crop=1080:1080" in chain


def test_split_stacks_half_height_panels():
    chain = renderer.build_filter_chain(_horizontal(), "'x.ass'", layout_mode="split",
                                        aspect="4:5")
    assert "scale=1080:675" in chain      # 1350 / 2
    assert "vstack=inputs=2" in chain
    assert "1920" not in chain

    chain = renderer.build_filter_chain(_horizontal(), "'x.ass'", layout_mode="split",
                                        aspect="1:1")
    assert "scale=1080:540" in chain      # 1080 / 2
    assert "vstack=inputs=2" in chain


def test_face_track_crop_uses_target_width():
    chain = renderer.build_filter_chain(_horizontal(), "'x.ass'",
                                        face_center_expr="0.30", aspect="1:1")
    assert "scale=-2:1080" in chain
    assert "crop=1080:1080" in chain
    assert "iw-1080" in chain


# ---- build_ass PlayRes -----------------------------------------------------

@pytest.mark.parametrize("aspect,res_y", [
    ("9:16", "1920"),
    ("4:5", "1350"),
    ("1:1", "1080"),
])
def test_build_ass_play_res_follows_aspect(aspect, res_y):
    ass = renderer.build_ass([], clip_start=0.0, clip_end=1.0, aspect=aspect)
    assert "PlayResX: 1080" in ass
    assert f"PlayResY: {res_y}" in ass


def test_build_ass_clamps_margin_v_to_canvas_height():
    ass = renderer.build_ass([], clip_start=0.0, clip_end=1.0,
                             aspect="1:1", margin_v=1400)
    style = next(line for line in ass.splitlines() if line.startswith("Style: Default"))
    assert style.split(",")[21] == "1080"


# ---- overlay canvas --------------------------------------------------------

def test_overlay_png_is_target_sized():
    from PIL import Image
    png = render_overlay({"text": "HOOK"}, canvas=(1080, 1350))
    assert Image.open(io.BytesIO(png)).size == (1080, 1350)


def test_render_clip_passes_target_canvas_to_overlay(tmp_path, monkeypatch):
    captured = {}
    real_overlay = renderer.render_overlay

    def fake_overlay(cfg, **kw):
        captured["canvas"] = kw.get("canvas")
        return real_overlay(cfg, **kw)

    monkeypatch.setattr(renderer, "render_overlay", fake_overlay)

    class FakeProc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        from pathlib import Path
        Path(cmd[-1]).write_bytes(b"x")
        return FakeProc()

    monkeypatch.setattr(renderer.subprocess, "run", fake_run)
    monkeypatch.setattr(renderer, "_apply_faststart", lambda *a, **k: None)

    src = tmp_path / "in.mp4"
    src.write_bytes(b"x")
    info = renderer.VideoInfo(duration=3, width=1920, height=1080, has_audio=False)
    renderer.render_clip(
        src, [], start=0.0, end=3.0, out_path=tmp_path / "out.mp4",
        work_dir=config.WORK_DIR, info=info, hook_text="HOOK",
        template={"video": {"aspect": "4:5"}},
    )
    assert captured["canvas"] == (1080, 1350)


# ---- API validation --------------------------------------------------------

def test_patch_aspect_invalid_is_400(client):
    _clip()
    r = client.patch("/api/clips/aspectclip",
                     json={"style_overrides": {"video": {"aspect": "4:3"}}})
    assert r.status_code == 400


def test_patch_aspect_1x1_is_200_and_saved(client):
    _clip()
    r = client.patch("/api/clips/aspectclip",
                     json={"style_overrides": {"video": {"aspect": "1:1"}}})
    assert r.status_code == 200
    assert r.json()["style_overrides"]["video"]["aspect"] == "1:1"
    stored = storage.get_clip("aspectclip")
    assert stored is not None
    assert (stored.style_overrides or {})["video"]["aspect"] == "1:1"


def test_render_aspect_invalid_is_400(client):
    _clip()
    r = client.post("/api/clips/aspectclip/render",
                    json={"style_overrides": {"video": {"aspect": "16:9"}}})
    assert r.status_code == 400


# ---- real ffmpeg proof -----------------------------------------------------

@requires_ffmpeg
def test_render_square_aspect_real_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "X264_PRESET", "ultrafast")
    monkeypatch.setattr(config, "X264_CRF", "32")
    src = tmp_path / "src.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc=size=320x180:rate=12:duration=2",
         "-c:v", "libx264", "-preset", "ultrafast", str(src)],
        check=True, timeout=120,
    )
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    out = renderer.render_clip(
        src, [], start=0.0, end=2.0, out_path=tmp_path / "out.mp4",
        work_dir=work, template={"video": {"aspect": "1:1"}},
    )
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True, timeout=30,
    )
    assert probe.stdout.strip() == "1080,1080"


# ---- watermark & editor extensions -----------------------------------------

def test_watermark_filter_chain():
    chain = renderer.build_filter_chain(
        _horizontal(), "'x.ass'",
        watermark_index=1,
        watermark_cfg={"enabled": True, "position": "tr", "width": 140, "opacity": 0.8, "margin": 32}
    )
    assert "[1:v]scale=140:-1" in chain
    assert "colorchannelmixer=aa=0.80" in chain
    assert "overlay=W-w-32:32" in chain


def test_watermark_validation_invalid_pos(client):
    _clip()
    r = client.patch("/api/clips/aspectclip",
                     json={"style_overrides": {"video": {"watermark": {"position": "invalid"}}}})
    assert r.status_code == 400


def test_watermark_validation_valid(client):
    _clip()
    r = client.patch("/api/clips/aspectclip",
                     json={"style_overrides": {"video": {"watermark": {"enabled": True, "position": "tl"}}}})
    assert r.status_code == 200
    assert r.json()["style_overrides"]["video"]["watermark"]["position"] == "tl"


def test_watermark_rejects_arbitrary_path(client):
    _clip()
    r = client.patch(
        "/api/clips/aspectclip",
        json={"style_overrides": {"video": {"watermark": {"enabled": True, "image_path": "C:/Windows/win.ini"}}}},
    )
    assert r.status_code == 400


def test_batch_delete_rejects_wildcard_id(client):
    r = client.post("/api/jobs/batch-delete", json={"job_ids": ["*"]})
    assert r.status_code == 400


def test_patch_clip_times_invalidates_preview_cache(client):
    _clip()
    previews_dir = config.DATA_DIR / "previews"
    segments_dir = config.DATA_DIR / "segments"
    previews_dir.mkdir(parents=True, exist_ok=True)
    segments_dir.mkdir(parents=True, exist_ok=True)
    prev_file = previews_dir / "aspectclip_p5.mp4"
    seg_file = segments_dir / "aspectclip.mp4"
    prev_file.write_bytes(b"preview")
    seg_file.write_bytes(b"segment")

    r = client.patch("/api/clips/aspectclip", json={"start_s": 0.5, "end_s": 4.5})
    assert r.status_code == 200
    assert not prev_file.exists()
    assert seg_file.exists()


# ---- kinetic motion, hook animation, and progress bar ----------------------

def test_motion_presets_filter_chain():
    for preset in ("punch_in", "ken_burns", "pulse", "drift"):
        chain = renderer.build_filter_chain(
            _horizontal(), "'x.ass'", duration=10.0,
            motion_preset=preset, motion_intensity=1.2,
        )
        assert "fps=30,zoompan=" in chain
        assert "[vz]subtitles=" in chain

    chain_none = renderer.build_filter_chain(
        _horizontal(), "'x.ass'", duration=10.0,
        dynamic_zoom=True, motion_preset="none",
    )
    assert "zoompan=" not in chain_none


def test_hook_animation_and_progress_bar_filter_chain():
    chain = renderer.build_filter_chain(
        _horizontal(), "'x.ass'", overlay_index=1, duration=10.0,
        display_seconds=3.0, hook_animation="slide_up",
        progress_bar="bottom", progress_bar_color="#FF0055",
    )
    assert "fade=t=in:st=0:d=0.30:alpha=1" in chain
    assert "fade=t=out:st=2.65:d=0.35:alpha=1" in chain
    assert "70*pow(1-t/0.35,2)" in chain
    assert "drawbox=x=0:y=1910:w=1080:h=10:color=black@0.35:t=fill" in chain
    assert "color=c=0xFF0055:s=1080x10:r=30:d=10.000" in chain


def test_motion_validation_invalid_values(client):
    _clip()
    for bad_payload in (
        {"video": {"motion_preset": "shake"}},
        {"video": {"motion_intensity": 9.0}},
        {"video": {"progress_bar": "left"}},
        {"video": {"progress_bar_color": "red"}},
        {"hook": {"animation": "spin"}},
    ):
        r = client.patch("/api/clips/aspectclip", json={"style_overrides": bad_payload})
        assert r.status_code == 400

    good_payload = {
        "hook": {"animation": "slide_up"},
        "video": {
            "motion_preset": "ken_burns",
            "motion_intensity": 1.3,
            "progress_bar": "top",
            "progress_bar_color": "#00FF66",
        },
    }
    r = client.patch("/api/clips/aspectclip", json={"style_overrides": good_payload})
    assert r.status_code == 200
    saved = r.json()["style_overrides"]
    assert saved["hook"]["animation"] == "slide_up"
    assert saved["video"]["motion_preset"] == "ken_burns"
    assert saved["video"]["progress_bar"] == "top"


@requires_ffmpeg
def test_render_motion_and_progress_bar_real_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "X264_PRESET", "ultrafast")
    monkeypatch.setattr(config, "X264_CRF", "32")
    src = tmp_path / "src.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc=size=320x180:rate=12:duration=2",
         "-c:v", "libx264", "-preset", "ultrafast", str(src)],
        check=True, timeout=120,
    )
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    out = renderer.render_clip(
        src, [], start=0.0, end=2.0, out_path=tmp_path / "out_motion.mp4",
        work_dir=work, hook_text="TEST",
        template={
            "hook": {"animation": "slide_up", "display_seconds": 1.5},
            "video": {
                "aspect": "1:1",
                "motion_preset": "punch_in",
                "motion_intensity": 1.2,
                "progress_bar": "top",
                "progress_bar_color": "#FFE600",
            },
        },
    )
    assert out.exists() and out.stat().st_size > 0
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True, timeout=30,
    )
    assert probe.stdout.strip() == "1080,1080"

