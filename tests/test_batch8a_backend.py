"""Batch 8a backend: manual subtitle placement (margin_l/margin_r/alignment)
and hook position validation. Hermetic — no ffmpeg/network required.
"""

from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import config, storage
from app.media import renderer
from app.media.transcriber import Segment, Word
from app.web import _validate_style_overrides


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


def _seg():
    return Segment(start=0.0, end=3.0, text="halo dunia",
                   words=[Word(0.0, 1.0, "halo"), Word(1.0, 2.0, "dunia")])


def _style_fields(ass: str) -> list[str]:
    line = next(l for l in ass.splitlines() if l.startswith("Style: Default"))
    return line.split(",")


# ---- build_ass: margins/alignment ------------------------------------------

def test_build_ass_uses_manual_margins_and_alignment():
    ass = renderer.build_ass([_seg()], clip_start=0.0, clip_end=3.0, mode="karaoke",
                             margin_l=200, margin_r=20, alignment=2)
    fields = _style_fields(ass)
    assert fields[18] == "2"      # Alignment
    assert fields[19] == "200"    # MarginL
    assert fields[20] == "20"     # MarginR
    assert fields[21] == "420"    # MarginV (default)
    assert ",2,200,20,420,1" in ass


def test_build_ass_clamps_out_of_range_margins():
    ass = renderer.build_ass([_seg()], clip_start=0.0, clip_end=3.0,
                             margin_l=9999, margin_r=-50, alignment=99)
    fields = _style_fields(ass)
    assert fields[18] == "9"      # alignment clamped to 1..9
    assert fields[19] == "1080"   # margin_l clamped to 0..1080
    assert fields[20] == "0"      # margin_r clamped to 0..1080


def test_render_clip_forwards_margins_from_subtitle_cfg(tmp_path, monkeypatch):
    captured = {}
    real_build = renderer.build_ass

    def fake_build(segments, **kw):
        captured.update(kw)
        return real_build(segments, **kw)

    monkeypatch.setattr(renderer, "build_ass", fake_build)

    class FakeProc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"x")  # materialize the .part output
        return FakeProc()

    monkeypatch.setattr(renderer.subprocess, "run", fake_run)
    monkeypatch.setattr(renderer, "_apply_faststart", lambda *a, **k: None)

    src = tmp_path / "in.mp4"
    src.write_bytes(b"x")
    work = config.WORK_DIR  # created by the isolation fixture
    info = renderer.VideoInfo(duration=3, width=1080, height=1920, has_audio=False)

    renderer.render_clip(
        src, [_seg()], start=0.0, end=3.0, out_path=tmp_path / "out.mp4",
        work_dir=work, info=info,
        template={"subtitle": {"margin_l": 200, "margin_r": 20, "alignment": 4}},
    )
    assert captured["margin_l"] == 200
    assert captured["margin_r"] == 20
    assert captured["alignment"] == 4


# ---- validation ------------------------------------------------------------

def _status(style_overrides) -> int:
    try:
        _validate_style_overrides(style_overrides)
    except HTTPException as exc:
        return exc.status_code
    return 200


@pytest.mark.parametrize("sub", [
    {"margin_l": -1},
    {"margin_l": 9999},
    {"margin_r": 1081},
    {"alignment": 0},
    {"alignment": 10},
    {"alignment": "2"},
    {"margin_v": 2000},
    {"margin_l": True},
])
def test_subtitle_position_validation_rejects_bad_values(sub):
    assert _status({"subtitle": sub}) == 400


@pytest.mark.parametrize("hook", [
    {"x": "__import__"},
    {"x": "os.system('x')"},
    {"y": "open"},
    {"x": "h + w + " + "a" * 61},
])
def test_hook_position_validation_rejects_bad_expressions(hook):
    assert _status({"hook": hook}) == 400


def test_hook_position_validation_accepts_numbers_and_expressions():
    assert _status({"hook": {"x": 300, "y": "h*0.3"}}) == 200
    assert _status({"hook": {"x": "(w-text_w)/2", "y": "h - text_h"}}) == 200
    assert _status({"subtitle": {"margin_l": 200, "margin_r": 20, "alignment": 2,
                                 "margin_v": 420}}) == 200
