"""Batch 7a backend: BGM library + ducking, and trim-silence.

Hermetic by default (temp DB/paths, ffmpeg subprocess mocked). One optional
end-to-end render test runs only when a real ffmpeg is on PATH.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.media import renderer

ffmpeg = shutil.which("ffmpeg")
requires_ffmpeg = pytest.mark.skipif(ffmpeg is None, reason="ffmpeg tidak tersedia")


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "BGM_DIR", tmp_path / "bgm")
    monkeypatch.setattr(config, "APP_TOKEN", "")
    for d in (config.UPLOAD_DIR, config.OUTPUT_DIR, config.WORK_DIR,
              config.TRANSCRIPT_CACHE_DIR, config.BGM_DIR):
        d.mkdir(parents=True, exist_ok=True)
    storage.init_db()
    yield


@pytest.fixture()
def client():
    from app.web import app
    c = TestClient(app)
    yield c
    c.cookies.clear()


def _make_clip(clip_id="c1", start=0.0, end=10.0):
    job = storage.create_job(source_type="file", source_name="x.mp4")
    clip = storage.Clip(id=clip_id, job_id=job.id, idx=0, start_s=start, end_s=end)
    storage.replace_clips(job.id, [clip])
    return job, storage.get_clip(clip_id)


# ---- BGM library endpoint --------------------------------------------------

def test_bgm_tracks_empty_folder(client):
    assert client.get("/api/bgm/tracks").json() == {"tracks": []}


def test_bgm_tracks_missing_folder_returns_empty(client, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "BGM_DIR", tmp_path / "does-not-exist")
    assert client.get("/api/bgm/tracks").json() == {"tracks": []}


def test_bgm_tracks_lists_sorted_with_metadata(client):
    (config.BGM_DIR / "zeta.mp3").write_bytes(b"x" * 10)
    (config.BGM_DIR / "Alpha.wav").write_bytes(b"y" * 5)
    (config.BGM_DIR / "note.txt").write_text("ignore me")  # unsupported ext
    (config.BGM_DIR / "sub").mkdir()  # directory, not a track
    tracks = client.get("/api/bgm/tracks").json()["tracks"]
    assert [t["id"] for t in tracks] == ["Alpha.wav", "zeta.mp3"]
    assert tracks[0] == {"id": "Alpha.wav", "name": "Alpha", "ext": "wav", "size": 5}
    assert tracks[1] == {"id": "zeta.mp3", "name": "zeta", "ext": "mp3", "size": 10}


def test_bgm_tracks_requires_auth(monkeypatch):
    monkeypatch.setattr(config, "APP_TOKEN", "secret")
    from app import auth
    from app.web import app
    if auth.count_users() == 0:
        auth.create_user("admin7a", "password")
    c = TestClient(app)
    assert c.get("/api/bgm/tracks").status_code == 401
    c.cookies.clear()


# ---- audio payload validation ---------------------------------------------

def test_audio_validation_rejects_bad_volume(client):
    _make_clip()
    for bad in (1.5, -0.1, "loud", True):
        res = client.patch("/api/clips/c1", json={"style_overrides": {"audio": {"bgm_volume": bad}}})
        assert res.status_code == 400, bad


def test_audio_validation_rejects_unknown_track(client):
    _make_clip()
    res = client.patch("/api/clips/c1", json={"style_overrides": {"audio": {"bgm_track": "ghost.mp3"}}})
    assert res.status_code == 400
    assert "tidak ditemukan" in res.json()["detail"]


def test_audio_validation_rejects_wrong_types(client):
    _make_clip()
    for bad in ({"audio": []}, {"audio": {"bgm_duck": "yes"}}, {"audio": {"bgm_track": 5}}):
        res = client.patch("/api/clips/c1", json={"style_overrides": bad})
        assert res.status_code == 400, bad


def test_audio_validation_accepts_valid_and_null(client):
    _make_clip()
    (config.BGM_DIR / "song.mp3").write_bytes(b"z")
    res = client.patch("/api/clips/c1", json={"style_overrides": {
        "audio": {"bgm_track": "song.mp3", "bgm_volume": 0.2, "bgm_duck": True},
    }})
    assert res.status_code == 200
    assert res.json()["style_overrides"]["audio"]["bgm_track"] == "song.mp3"

    res = client.patch("/api/clips/c1", json={"style_overrides": {
        "audio": {"bgm_track": None, "bgm_volume": 0, "bgm_duck": False},
    }})
    assert res.status_code == 200
    assert res.json()["style_overrides"]["audio"]["bgm_track"] is None


def test_render_payload_validation_returns_400(client):
    _make_clip()
    res = client.post("/api/clips/c1/render", json={"style_overrides": {"audio": {"bgm_volume": 9}}})
    assert res.status_code == 400


# ---- audio filter builder --------------------------------------------------

def test_build_audio_filter_duck_on():
    g = renderer.build_audio_filter(
        has_source_audio=True, bgm_index=1, bgm_volume=0.2, duck=True,
        loudnorm="loudnorm=I=-16:TP=-1.5:LRA=11",
    )
    assert "[1:a]volume=0.2[bg]" in g
    assert "sidechaincompress=threshold=0.05:ratio=8:attack=5:release=250" in g
    assert "amix=inputs=2:duration=first:dropout_transition=0" in g
    assert "loudnorm=I=-16" in g
    assert g.endswith("[aout]")


def test_build_audio_filter_duck_off():
    g = renderer.build_audio_filter(
        has_source_audio=True, bgm_index=2, bgm_volume=0.18, duck=False, loudnorm="",
    )
    assert "[2:a]volume=0.18[bg]" in g
    assert "sidechaincompress" not in g
    assert "amix=inputs=2:duration=first:dropout_transition=0" in g
    assert g.endswith("[aout]")


def test_build_audio_filter_without_source_audio():
    g = renderer.build_audio_filter(has_source_audio=False, bgm_index=1, bgm_volume=0.18, duck=True, loudnorm="")
    assert g == "[1:a]volume=0.18[aout]"


def test_build_audio_filter_clamps_volume():
    g = renderer.build_audio_filter(has_source_audio=False, bgm_index=1, bgm_volume=5, loudnorm="")
    assert g == "[1:a]volume=1[aout]"


def _render_capture(monkeypatch, tmp_path, audio):
    commands = []

    def fake_run(cmd, **kwargs):
        commands.append(cmd)
        Path(cmd[-1]).write_bytes(b"data")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(renderer.subprocess, "run", fake_run)
    info = renderer.VideoInfo(duration=10.0, width=320, height=180, has_audio=True)
    renderer.render_clip(
        Path("src.mp4"), [], start=0.0, end=5.0,
        out_path=tmp_path / "out.mp4", work_dir=tmp_path, info=info, audio=audio,
    )
    return commands


def test_render_clip_missing_bgm_falls_back(monkeypatch, tmp_path):
    cmds = _render_capture(monkeypatch, tmp_path,
                           {"bgm_track": "ghost.mp3", "bgm_volume": 0.2, "bgm_duck": True})
    ff = cmds[0]
    assert "-stream_loop" not in ff
    assert "[aout]" not in " ".join(ff)


def test_render_clip_with_valid_bgm_ducks(monkeypatch, tmp_path):
    (config.BGM_DIR / "song.mp3").write_bytes(b"z")
    cmds = _render_capture(monkeypatch, tmp_path,
                           {"bgm_track": "song.mp3", "bgm_volume": 0.2, "bgm_duck": True})
    ff = cmds[0]
    assert "-stream_loop" in ff
    assert "-shortest" in ff
    fc = ff[ff.index("-filter_complex") + 1]
    assert "sidechaincompress" in fc
    assert "[aout]" in " ".join(ff)


# ---- silence parsing + trim math -------------------------------------------

def test_parse_silence_spans_offsets_to_file_timeline():
    stderr = (
        "[silencedetect @ 0x1] silence_start: 0.5\n"
        "[silencedetect @ 0x1] silence_end: 2.0 | silence_duration: 1.5\n"
        "[silencedetect @ 0x1] silence_start: 4.0\n"
    )
    spans = renderer.parse_silence_spans(stderr, window_start=10.0, window_end=16.0)
    assert spans == [(10.5, 12.0), (14.0, 16.0)]  # trailing start closed at window end


def test_compute_silence_trim_both_ends():
    ns, ne, applied, reason = renderer.compute_silence_trim(
        0.0, 10.0, [(0.0, 2.0), (8.0, 10.0)], margin=0.05, min_duration=3.0)
    assert applied is True and reason == "ok"
    assert ns == pytest.approx(1.95)
    assert ne == pytest.approx(8.05)


def test_compute_silence_trim_middle_only_is_noop():
    assert renderer.compute_silence_trim(0.0, 10.0, [(4.0, 6.0)]) == (0.0, 10.0, False, "no_silence")


def test_compute_silence_trim_fully_silent():
    ns, ne, applied, reason = renderer.compute_silence_trim(0.0, 10.0, [(0.0, 10.0)])
    assert applied is False and reason == "no_silence"
    assert (ns, ne) == (0.0, 10.0)


def test_compute_silence_trim_respects_min_duration():
    ns, ne, applied, reason = renderer.compute_silence_trim(
        0.0, 10.0, [(0.0, 3.0), (4.5, 10.0)], min_duration=3.0)
    assert applied is False and reason == "duration_too_short"
    assert (ns, ne) == (0.0, 10.0)


# ---- trim-silence endpoint -------------------------------------------------

def _clip_with_source(clip_id="c1", start=30.0, end=40.0):
    job = storage.create_job(source_type="file", source_name="x.mp4")
    src = config.UPLOAD_DIR / "src.mp4"
    src.write_bytes(b"video")
    storage.update_job(job.id, source_path=str(src))
    clip = storage.Clip(id=clip_id, job_id=job.id, idx=0, start_s=start, end_s=end)
    storage.replace_clips(job.id, [clip])
    return clip_id


def test_trim_silence_applies_and_persists(client, monkeypatch):
    _clip_with_source("c1", start=30.0, end=40.0)
    monkeypatch.setattr(renderer, "detect_silence",
                        lambda *a, **k: [(30.0, 32.0), (38.0, 40.0)])
    res = client.post("/api/clips/c1/trim-silence")
    assert res.status_code == 200
    data = res.json()
    assert data["applied"] is True
    assert data["start_s"] == pytest.approx(31.95)
    assert data["end_s"] == pytest.approx(38.05)
    assert data["trimmed_s"] == pytest.approx(3.9)
    saved = storage.get_clip("c1")
    assert saved.start_s == pytest.approx(31.95)
    assert saved.end_s == pytest.approx(38.05)


def test_trim_silence_noop_returns_reason(client, monkeypatch):
    _clip_with_source("c1", start=30.0, end=40.0)
    monkeypatch.setattr(renderer, "detect_silence", lambda *a, **k: [])
    res = client.post("/api/clips/c1/trim-silence")
    assert res.status_code == 200
    data = res.json()
    assert data["applied"] is False
    assert data["reason"] == "no_silence"
    assert data["trimmed_s"] == 0


def test_trim_silence_source_missing(client):
    job = storage.create_job(source_type="file", source_name="x.mp4")
    clip = storage.Clip(id="c1", job_id=job.id, idx=0, start_s=0.0, end_s=10.0)
    storage.replace_clips(job.id, [clip])
    res = client.post("/api/clips/c1/trim-silence")
    assert res.status_code == 200
    assert res.json() == {"applied": False, "start_s": 0.0, "end_s": 10.0,
                          "trimmed_s": 0.0, "reason": "source_missing"}


def test_trim_silence_detect_failure(client, monkeypatch):
    _clip_with_source("c1", start=0.0, end=10.0)

    def boom(*a, **k):
        raise renderer.RenderError("nope")

    monkeypatch.setattr(renderer, "detect_silence", boom)
    res = client.post("/api/clips/c1/trim-silence")
    assert res.status_code == 200
    assert res.json()["reason"] == "detect_failed"


def test_trim_silence_unknown_clip_404(client):
    assert client.post("/api/clips/nope/trim-silence").status_code == 404


# ---- real ffmpeg proof (optional) ------------------------------------------

@requires_ffmpeg
def test_render_clip_with_real_bgm_has_audio(tmp_path, monkeypatch):
    """Real ffmpeg: a BGM mix must yield a playable video+aac output."""
    monkeypatch.setattr(config, "BGM_DIR", tmp_path / "bgm")
    config.BGM_DIR.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config, "TARGET_WIDTH", 320)
    monkeypatch.setattr(config, "TARGET_HEIGHT", 568)
    monkeypatch.setattr(config, "X264_PRESET", "ultrafast")
    monkeypatch.setattr(config, "X264_CRF", "32")

    src = tmp_path / "src.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc=size=320x180:rate=12:duration=6",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
         "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
         "-shortest", str(src)],
        check=True, timeout=120,
    )
    bgm = config.BGM_DIR / "tone.m4a"
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "sine=frequency=220:duration=2",
         "-c:a", "aac", str(bgm)],
        check=True, timeout=60,
    )

    out = renderer.render_clip(
        src, [], start=0.0, end=5.0, out_path=tmp_path / "out.mp4",
        work_dir=tmp_path / "work", audio={"bgm_track": "tone.m4a", "bgm_volume": 0.2, "bgm_duck": True},
    )
    assert out.is_file() and out.stat().st_size > 0
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
         "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True, timeout=30,
    )
    kinds = probe.stdout.split()
    assert "video" in kinds and "audio" in kinds
