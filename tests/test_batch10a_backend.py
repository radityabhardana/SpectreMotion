"""Batch 10a backend: multi-segment clips (cut & join several ranges).

Hermetic by default (temp DB/paths, ffmpeg subprocess mocked). One optional
end-to-end render test runs only when a real ffmpeg is on PATH.
"""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.media import renderer
from app.media.transcriber import Segment, Word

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


def _job_with_source(name="src.mp4"):
    job = storage.create_job(source_type="file", source_name=name)
    src = config.UPLOAD_DIR / name
    src.write_bytes(b"raw source bytes")
    storage.update_job(job.id, source_path=str(src))
    return job, src


# ---- migration + storage ---------------------------------------------------

def test_migration_0008_adds_segments_column(tmp_path, monkeypatch):
    from app.db import migrate
    db = tmp_path / "mig.db"
    monkeypatch.setattr(migrate.config, "DB_PATH", db)
    migrate.apply()
    with sqlite3.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(clips)").fetchall()}
    assert "segments_json" in cols
    assert migrate.apply() == []  # idempotent runner


def test_storage_roundtrip_segments():
    job, _ = _job_with_source()
    segs = [{"start_s": 12.5, "end_s": 20.0}, {"start_s": 95.0, "end_s": 103.2}]
    clip = storage.Clip(id="segrt", job_id=job.id, idx=0, start_s=12.5, end_s=103.2,
                        segments=segs)
    storage.replace_clips(job.id, [clip])
    got = storage.get_clip("segrt")
    assert got.segments == segs
    assert got.duration == pytest.approx(7.5 + 8.2)  # sum of ranges, not the span

    storage.update_clip("segrt", segments=None)
    assert storage.get_clip("segrt").segments is None

    storage.update_clip("segrt", segments=[{"start_s": 1.0, "end_s": 2.0}])
    assert storage.get_clip("segrt").segments == [{"start_s": 1.0, "end_s": 2.0}]


def test_corrupt_segments_json_reads_as_null():
    job, _ = _job_with_source()
    clip = storage.Clip(id="segcorrupt", job_id=job.id, idx=0, start_s=0.0, end_s=5.0)
    storage.replace_clips(job.id, [clip])
    with sqlite3.connect(config.DB_PATH) as conn:
        conn.execute("UPDATE clips SET segments_json='{broken' WHERE id='segcorrupt'")
        conn.commit()
    assert storage.get_clip("segcorrupt").segments is None


# ---- GET / PATCH -----------------------------------------------------------

def test_get_clip_returns_segments(client):
    job, _ = _job_with_source()
    segs = [{"start_s": 1.0, "end_s": 3.0}, {"start_s": 8.0, "end_s": 11.0}]
    clip = storage.Clip(id="getseg", job_id=job.id, idx=0, start_s=1.0, end_s=11.0,
                        segments=segs)
    storage.replace_clips(job.id, [clip])
    data = client.get("/api/clips/getseg").json()
    assert data["segments"] == segs


def test_patch_segments_derives_bounds_and_invalidates(client, monkeypatch):
    job, _ = _job_with_source()
    rendered = config.OUTPUT_DIR / "old.mp4"
    rendered.write_bytes(b"stale")
    clip = storage.Clip(id="pseg", job_id=job.id, idx=0, start_s=0.0, end_s=5.0,
                        output_path=str(rendered), rendered=True)
    storage.replace_clips(job.id, [clip])
    monkeypatch.setattr(renderer, "probe_video", lambda p, **k: SimpleNamespace(duration=200.0))

    segs = [{"start_s": 10.0, "end_s": 20.0}, {"start_s": 95.0, "end_s": 103.2}]
    res = client.patch("/api/clips/pseg", json={"segments": segs})
    assert res.status_code == 200
    data = res.json()
    assert data["segments"] == segs
    assert data["start_s"] == 10.0 and data["end_s"] == 103.2
    assert data["rendered"] is False and data["output_path"] is None
    stored = storage.get_clip("pseg")
    assert stored.segments == segs
    assert stored.start_s == 10.0 and stored.end_s == 103.2
    assert stored.rendered is False and stored.output_path == ""


def test_patch_segments_null_clears(client):
    job, _ = _job_with_source()
    clip = storage.Clip(id="pseg2", job_id=job.id, idx=0, start_s=1.0, end_s=11.0,
                        segments=[{"start_s": 1.0, "end_s": 3.0},
                                  {"start_s": 8.0, "end_s": 11.0}])
    storage.replace_clips(job.id, [clip])
    res = client.patch("/api/clips/pseg2", json={"segments": None})
    assert res.status_code == 200
    data = res.json()
    assert data["segments"] is None
    # Single span [start_s, end_s] retained.
    assert data["start_s"] == 1.0 and data["end_s"] == 11.0


@pytest.mark.parametrize("bad", [
    "nope",
    [{"start_s": 0.0}],
    [{"start_s": 0.0, "end_s": "x"}],
    [{"start_s": -1.0, "end_s": 2.0}],
    [{"start_s": 0.0, "end_s": 0.5}],
    [{"start_s": 0.0, "end_s": 2.0}, {"start_s": 1.0, "end_s": 4.0}],  # overlap
    [{"start_s": 5.0, "end_s": 7.0}, {"start_s": 0.0, "end_s": 3.0}],  # unordered
    [{"start_s": float(i), "end_s": float(i) + 1.5} for i in range(7)],  # >6
])
def test_patch_segments_validation_rejects(client, bad):
    job, _ = _job_with_source()
    clip = storage.Clip(id="pbad", job_id=job.id, idx=0, start_s=0.0, end_s=5.0)
    storage.replace_clips(job.id, [clip])
    res = client.patch("/api/clips/pbad", json={"segments": bad})
    assert res.status_code == 400, bad


def test_patch_segments_out_of_range_rejected(client, monkeypatch):
    job, _ = _job_with_source()
    clip = storage.Clip(id="poob", job_id=job.id, idx=0, start_s=0.0, end_s=5.0)
    storage.replace_clips(job.id, [clip])
    monkeypatch.setattr(renderer, "probe_video", lambda p, **k: SimpleNamespace(duration=100.0))
    res = client.patch("/api/clips/poob", json={
        "segments": [{"start_s": 0.0, "end_s": 50.0}, {"start_s": 90.0, "end_s": 150.0}]})
    assert res.status_code == 400


# ---- renderer helpers ------------------------------------------------------

def test_clamp_segment_ranges_clamps_and_drops():
    out = renderer.clamp_segment_ranges(
        [{"start_s": -1.0, "end_s": 3.0}, {"start_s": 4.0, "end_s": 999.0},
         {"start_s": 500.0, "end_s": 999.0}], duration=10.0)
    assert out == [{"start_s": 0.0, "end_s": 3.0}, {"start_s": 4.0, "end_s": 10.0}]


def test_rebase_segments_offsets_words_to_joined_timeline():
    tr = [Segment(start=0.0, end=4.0, text="a b",
                  words=[Word(0.0, 1.0, "a"), Word(1.0, 2.0, "b")]),
          Segment(start=40.0, end=42.0, text="c",
                  words=[Word(40.0, 41.0, "c")])]
    out = renderer.rebase_segments(tr, [{"start_s": 0.0, "end_s": 2.0},
                                        {"start_s": 40.0, "end_s": 42.0}])
    words = [(round(w.start, 3), w.text) for seg in out for w in seg.words]
    assert words == [(0.0, "a"), (1.0, "b"), (2.0, "c")]  # "c" shifted after 2s window


def test_render_clip_with_segments_preconcats(monkeypatch, tmp_path):
    cmds = []

    def fake_run(cmd, **kwargs):
        cmds.append(cmd)
        Path(cmd[-1]).write_bytes(b"data")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(renderer.subprocess, "run", fake_run)
    monkeypatch.setattr(renderer, "_apply_faststart", lambda *a, **k: None)
    monkeypatch.setattr(renderer, "probe_video",
                        lambda p, **k: renderer.VideoInfo(duration=8.0, width=320,
                                                          height=180, has_audio=True))
    src = tmp_path / "src.mp4"
    src.write_bytes(b"x")
    renderer.render_clip(
        src, [], start=1.0, end=7.0, out_path=tmp_path / "out.mp4", work_dir=tmp_path,
        clip_segments=[{"start_s": 1.0, "end_s": 3.0}, {"start_s": 5.0, "end_s": 7.0}],
    )
    concat_cmd = cmds[0]
    fc = concat_cmd[concat_cmd.index("-filter_complex") + 1]
    assert "concat=n=2" in fc
    # Final render runs on the joined file: full duration from 0.
    last = cmds[-1]
    assert last[last.index("-ss") + 1] == "0.000"
    assert last[last.index("-t") + 1] == "4.000"


def test_render_clip_without_segments_unchanged(monkeypatch, tmp_path):
    cmds = []

    def fake_run(cmd, **kwargs):
        cmds.append(cmd)
        Path(cmd[-1]).write_bytes(b"data")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(renderer.subprocess, "run", fake_run)
    monkeypatch.setattr(renderer, "_apply_faststart", lambda *a, **k: None)
    info = renderer.VideoInfo(duration=10.0, width=320, height=180, has_audio=False)
    renderer.render_clip(Path("src.mp4"), [], start=2.0, end=6.0,
                         out_path=tmp_path / "o.mp4", work_dir=tmp_path, info=info)
    assert len(cmds) == 1  # no concat pass
    assert cmds[0][cmds[0].index("-ss") + 1] == "2.000"
    assert cmds[0][cmds[0].index("-t") + 1] == "4.000"


# ---- derived endpoints -----------------------------------------------------

def test_thumb_uses_middle_segment(client, monkeypatch):
    job, _ = _job_with_source()
    clip = storage.Clip(id="thseg", job_id=job.id, idx=0, start_s=10.0, end_s=36.0,
                        segments=[{"start_s": 10.0, "end_s": 14.0},
                                  {"start_s": 30.0, "end_s": 36.0}])
    storage.replace_clips(job.id, [clip])
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        Path(cmd[-1]).write_bytes(b"jpeg")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert client.get("/api/clips/thseg/thumb").status_code == 200
    assert captured["cmd"][captured["cmd"].index("-ss") + 1] == "33.000"


def test_facetrack_disabled_for_multi_segment(client):
    job, _ = _job_with_source()
    clip = storage.Clip(id="ftseg", job_id=job.id, idx=0, start_s=1.0, end_s=11.0,
                        segments=[{"start_s": 1.0, "end_s": 3.0},
                                  {"start_s": 8.0, "end_s": 11.0}])
    storage.replace_clips(job.id, [clip])
    assert client.get("/api/clips/ftseg/facetrack").json() == {"found": False, "keyframes": []}


def test_transcript_rebases_multi_segment(client, monkeypatch):
    job, _ = _job_with_source()
    clip = storage.Clip(id="trseg", job_id=job.id, idx=0, start_s=0.0, end_s=42.0,
                        segments=[{"start_s": 0.0, "end_s": 2.0},
                                  {"start_s": 40.0, "end_s": 42.0}])
    storage.replace_clips(job.id, [clip])

    fake = SimpleNamespace(
        language="en",
        segments=[
            Segment(0.0, 2.0, "a b", words=[Word(0.0, 1.0, "a"), Word(1.0, 2.0, "b")]),
            Segment(40.0, 42.0, "c", words=[Word(40.0, 41.0, "c")]),
        ],
    )
    import app.media.transcriber as transcriber
    monkeypatch.setattr(transcriber, "transcribe", lambda *a, **k: fake)

    data = client.get("/api/clips/trseg/transcript").json()
    assert data["reason"] == "ok"
    assert [(w["start"], w["text"]) for w in data["words"]] == [(0.0, "a"), (1.0, "b"), (2.0, "c")]
    assert data["duration"] == 4.0


def test_preview_multi_segment_concats(client, monkeypatch):
    job, _ = _job_with_source()
    clip = storage.Clip(id="pvseg", job_id=job.id, idx=0, start_s=1.0, end_s=11.0,
                        segments=[{"start_s": 1.0, "end_s": 3.0},
                                  {"start_s": 8.0, "end_s": 11.0}])
    storage.replace_clips(job.id, [clip])
    monkeypatch.setattr(renderer, "probe_video", lambda p, **k: SimpleNamespace(duration=100.0))
    cmds = []

    def fake_run(cmd, **kwargs):
        cmds.append(cmd)
        Path(cmd[-1]).write_bytes(b"preview")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert client.get("/api/clips/pvseg/preview?pad=0").status_code == 200
    assert len(cmds) == 3  # two segment cuts + one concat
    assert "-f" in cmds[-1] and cmds[-1][cmds[-1].index("-f") + 1] == "concat"


# ---- real ffmpeg proof (optional) ------------------------------------------

@requires_ffmpeg
def test_render_clip_real_multi_segment_duration(tmp_path, monkeypatch):
    """Real ffmpeg: joining two 2s ranges must yield a ~4s MP4."""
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
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    out = renderer.render_clip(
        src, [], start=0.0, end=4.0, out_path=tmp_path / "out.mp4", work_dir=work,
        clip_segments=[{"start_s": 0.0, "end_s": 2.0}, {"start_s": 4.0, "end_s": 6.0}],
    )
    assert out.is_file() and out.stat().st_size > 0
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True, timeout=30,
    )
    duration = float(probe.stdout.strip())
    print(f"[batch10a] multi-segment output duration = {duration:.3f}s")
    assert abs(duration - 4.0) <= 0.5
