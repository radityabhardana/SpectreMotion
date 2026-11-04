"""Batch 11a backend: per-word highlight/colour in `words_override`.

Hermetic — temp DB/paths, no ffmpeg/network required.
"""

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.media import renderer
from app.media.transcriber import Segment, Word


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


def _seg(words):
    return Segment(
        start=0.0, end=float(len(words)), text=" ".join(words),
        words=[Word(float(i), float(i + 1), w) for i, w in enumerate(words)],
    )


def _clip():
    job = storage.create_job(source_type="file", source_name="src.mp4")
    clip = storage.Clip(id="hlclip", job_id=job.id, idx=0, start_s=0.0, end_s=5.0)
    storage.replace_clips(job.id, [clip])
    return clip


# ---- build_ass: highlight / colour ----------------------------------------

def test_highlight_colours_only_target_word():
    seg = _seg(["alpha", "beta", "gamma"])
    ass = renderer.build_ass([seg], clip_start=0.0, clip_end=3.0, mode="karaoke",
                             words_override=[{"i": 2, "highlight": True}],
                             highlight_color="#00FF66")
    # Target word wrapped in the accent colour, then restored to the default.
    assert "{\\c&H66FF00&}GAMMA{\\c&H00FFFFFF}" in ass
    # Other words untouched.
    assert "{\\c&H66FF00&}ALPHA" not in ass
    assert "{\\c&H66FF00&}BETA" not in ass


def test_explicit_color_beats_highlight():
    seg = _seg(["alpha"])
    ass = renderer.build_ass([seg], clip_start=0.0, clip_end=1.0, mode="karaoke",
                             words_override=[{"i": 0, "highlight": True, "color": "#112233"}],
                             highlight_color="#00FF66")
    assert "{\\c&H332211&}ALPHA" in ass
    assert "{\\c&H66FF00&}ALPHA" not in ass


def test_karaoke_machinery_intact_with_highlight():
    words = ["alpha", "beta", "gamma"]
    seg = _seg(words)
    ass = renderer.build_ass([seg], clip_start=0.0, clip_end=3.0, mode="karaoke",
                             words_override=[{"i": 1, "highlight": True}],
                             highlight_color="#00FF66")
    # This renderer drives karaoke with one Dialogue per word + \c colour tags
    # (there are no \k/\kf tags); a highlight must not disturb that structure.
    dialogs = [l for l in ass.splitlines() if l.startswith("Dialogue:")]
    assert len(dialogs) == len(words)
    assert "{\\c&H66FF00&}BETA" in ass
    assert "{\\c&H66FF00&}ALPHA" not in ass


def test_line_mode_applies_highlight():
    seg = _seg(["alpha", "beta"])
    ass = renderer.build_ass([seg], clip_start=0.0, clip_end=2.0, mode="line",
                             words_override=[{"i": 1, "highlight": True}],
                             highlight_color="#00FF66")
    assert "{\\c&H66FF00&}BETA" in ass
    assert "{\\c&H66FF00&}ALPHA" not in ass


# ---- API validation --------------------------------------------------------

def test_patch_words_override_validation(client):
    _clip()
    bad_highlight = client.patch("/api/clips/hlclip",
                                 json={"words_override": [{"i": 0, "highlight": "yes"}]})
    assert bad_highlight.status_code == 400
    bad_color = client.patch("/api/clips/hlclip",
                             json={"words_override": [{"i": 0, "color": "green"}]})
    assert bad_color.status_code == 400
    bad_index = client.patch("/api/clips/hlclip",
                             json={"words_override": [{"i": -1, "text": "x"}]})
    assert bad_index.status_code == 400
    # Valid: lowercase hex is fine, and text is optional when highlighting.
    ok = client.patch("/api/clips/hlclip",
                      json={"words_override": [{"i": 0, "color": "#00ff66"}]})
    assert ok.status_code == 200
    ok_no_text = client.patch("/api/clips/hlclip",
                              json={"words_override": [{"i": 1, "highlight": True}]})
    assert ok_no_text.status_code == 200


def test_patch_words_override_roundtrip(client):
    _clip()
    payload = [{"i": 2, "highlight": True}, {"i": 4, "color": "#FF8800"}]
    res = client.patch("/api/clips/hlclip", json={"words_override": payload})
    assert res.status_code == 200
    assert res.json()["words_override"] == payload

    got = client.get("/api/clips/hlclip").json()
    assert got["words_override"] == payload
    assert storage.get_clip("hlclip").words_override == payload
