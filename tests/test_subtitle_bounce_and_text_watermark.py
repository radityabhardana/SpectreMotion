"""Tests for subtitle bounce intensity and text watermark rendering/validation."""

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import config, storage
from app.media import renderer
from app.media.transcriber import Segment, Word


@pytest.fixture()
def isolated_api(tmp_path, monkeypatch):
    dbp = tmp_path / "app.db"
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "APP_TOKEN", "")
    monkeypatch.setenv("SPECTRE_PERSONAL", "1")
    config.ensure_dirs()
    storage.init_db()
    from app.web import app
    return TestClient(app)


def test_build_ass_bounce_intensity_scales_and_disables():
    seg = Segment(0.0, 2.0, "satu dua", [Word(0.0, 1.0, "satu"), Word(1.0, 2.0, "dua")])

    ass_default = renderer.build_ass([seg], clip_start=0.0, clip_end=2.0, mode="karaoke")
    assert r"\fscx114" in ass_default
    assert r"\fscx128" in ass_default

    ass_soft = renderer.build_ass(
        [seg], clip_start=0.0, clip_end=2.0, mode="karaoke",
        transition="word_bounce", bounce_intensity=0.5,
    )
    assert r"\fscx107" in ass_soft
    assert r"\fscx114" in ass_soft

    ass_zero = renderer.build_ass(
        [seg], clip_start=0.0, clip_end=2.0, mode="karaoke",
        transition="word_bounce", bounce_intensity=0.0,
    )
    assert r"\fscx" not in ass_zero
    assert r"\fscy" not in ass_zero

    ass_pop = renderer.build_ass(
        [seg], clip_start=0.0, clip_end=2.0, mode="karaoke",
        transition="word_pop", bounce_intensity=0.5,
    )
    assert r"\fscx116" in ass_pop


def test_prepare_text_watermark_creates_transparent_png(tmp_path):
    wm_path = renderer._prepare_watermark(
        {
            "enabled": True,
            "type": "text",
            "text": "@spectremotion",
            "font_name": "Montserrat",
            "font_size": 42,
            "color": "#00FF88",
        },
        tmp_path,
    )
    assert wm_path is not None and wm_path.is_file()
    with Image.open(wm_path) as img:
        assert img.mode == "RGBA"
        assert img.width > 40 and img.height > 20
        alpha_extrema = img.getchannel("A").getextrema()
        assert alpha_extrema[1] > 0

    assert renderer._prepare_watermark({"enabled": True, "type": "text", "text": "   "}, tmp_path) is None


def test_build_filter_chain_text_watermark_skips_scale():
    info = renderer.VideoInfo(width=1920, height=1080, duration=15.0, has_audio=True)
    chain = renderer.build_filter_chain(
        info,
        "'sub.ass'",
        watermark_index=1,
        watermark_cfg={"enabled": True, "type": "text", "text": "@demo", "position": "bl", "opacity": 0.75, "margin": 24},
    )
    assert "[1:v]format=rgba,colorchannelmixer=aa=0.75[wm]" in chain
    assert "[1:v]scale=" not in chain
    assert "overlay=24:H-h-24" in chain


def test_patch_clip_validates_bounce_and_text_watermark(isolated_api):
    job = storage.create_job(source_type="file", source_name="demo.mp4")
    clip = storage.Clip(id="wmtxt1", job_id=job.id, idx=0, start_s=0.0, end_s=10.0)
    storage.replace_clips(job.id, [clip])

    ok_res = isolated_api.patch(
        "/api/clips/wmtxt1",
        json={
            "style_overrides": {
                "subtitle": {"transition": "word_pop", "bounce_intensity": 0.4},
                "video": {
                    "watermark": {
                        "enabled": True,
                        "type": "text",
                        "text": "@kreator",
                        "font_name": "Poppins",
                        "font_size": 38,
                        "color": "#FFE600",
                        "position": "br",
                        "opacity": 0.9,
                    }
                },
            }
        },
    )
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["style_overrides"]["subtitle"]["bounce_intensity"] == 0.4
    assert body["style_overrides"]["video"]["watermark"]["type"] == "text"
    assert body["style_overrides"]["video"]["watermark"]["text"] == "@kreator"

    bad_bounce = isolated_api.patch(
        "/api/clips/wmtxt1",
        json={"style_overrides": {"subtitle": {"bounce_intensity": 5.0}}},
    )
    assert bad_bounce.status_code == 400

    bad_wm_type = isolated_api.patch(
        "/api/clips/wmtxt1",
        json={"style_overrides": {"video": {"watermark": {"type": "svg"}}}},
    )
    assert bad_wm_type.status_code == 400

    bad_wm_color = isolated_api.patch(
        "/api/clips/wmtxt1",
        json={"style_overrides": {"video": {"watermark": {"type": "text", "color": "red"}}}},
    )
    assert bad_wm_color.status_code == 400
