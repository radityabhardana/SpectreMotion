"""Batch 6a backend: fast YouTube caption scan + on-demand clip segments.

Hermetic — temp DB/paths, no network, no ffmpeg (transcriber/LLM and yt-dlp
subprocess are all faked).
"""

from types import SimpleNamespace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import clipsource, config, storage
from app.ingest import youtube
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


VTT = """WEBVTT

00:00:00.000 --> 00:00:04.000
Ini kalimat pembuka yang menarik.

00:00:04.000 --> 00:00:08.000
<c.color2>Lalu ada poin penting berdiri sendiri.</c>

00:00:09.000 --> 00:00:14.000
Dan akhirnya kesimpulan bahasan ini.
"""


def _clip(job, clip_id="clip1", start=30.0, end=40.0):
    clip = storage.Clip(id=clip_id, job_id=job.id, idx=0, start_s=start, end_s=end)
    storage.replace_clips(job.id, [clip])
    return storage.get_clip(clip_id)


def _fake_segment_download(monkeypatch, calls):
    def fake(url, clip_id, start, end, *, out_dir, max_height=1080):
        calls.append((start, end))
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        path = Path(out_dir) / f"{clip_id}.mp4"
        path.write_bytes(b"segment-bytes")
        return path

    monkeypatch.setattr(youtube, "download_youtube_segment", fake)


# ---- VTT parsing -----------------------------------------------------------

def test_parse_vtt_strips_tags_and_timings():
    cues = youtube.parse_vtt(VTT)
    assert len(cues) == 3
    assert cues[0] == {"start": 0.0, "end": 4.0, "text": "Ini kalimat pembuka yang menarik."}
    assert cues[1]["text"] == "Lalu ada poin penting berdiri sendiri."
    assert cues[2]["start"] == 9.0 and cues[2]["end"] == 14.0


def test_parse_vtt_handles_multiline_and_empty():
    text = "WEBVTT\n\n00:01.000 --> 00:02.500\nbaris satu\nbaris dua\n\n"
    cues = youtube.parse_vtt(text)
    assert len(cues) == 1
    assert cues[0]["text"] == "baris satu baris dua"
    assert cues[0]["start"] == 1.0 and cues[0]["end"] == 2.5
    assert youtube.parse_vtt("") == []


def test_captions_to_transcript_spreads_words():
    tr = youtube.captions_to_transcript(youtube.parse_vtt(VTT))
    assert tr.duration == 14.0
    assert len(tr.segments) == 3
    first = tr.segments[0]
    assert len(first.words) == 5
    assert first.words[0].start == 0.0
    assert first.words[-1].end == pytest.approx(4.0)
    # monotonic, non-overlapping
    for a, b in zip(first.words, first.words[1:]):
        assert a.end <= b.start + 1e-9


# ---- download_youtube_segment (subprocess mocked) --------------------------

def test_download_segment_uses_download_sections(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        out = cmd[cmd.index("-o") + 1]
        Path(out.replace("%(ext)s", "mp4")).write_bytes(b"v")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(youtube.subprocess, "run", fake_run)
    path = youtube.download_youtube_segment(
        "https://youtu.be/dQw4w9WgXcQ", "abc", 10.0, 20.0, out_dir=tmp_path
    )
    assert path == tmp_path / "abc.mp4"
    assert path.read_bytes() == b"v"
    cmd = seen["cmd"]
    assert "--download-sections" in cmd
    assert cmd[cmd.index("--download-sections") + 1] == "*10.000-20.000"
    assert "--force-keyframes-at-cuts" in cmd


# ---- process_job: fast scan & fallback -------------------------------------

def test_fast_scan_builds_catalog_without_video(tmp_path, monkeypatch):
    import app.pipeline as pipeline
    from app.adapters import registry

    monkeypatch.setattr(config, "LLM_DRIVER", "fake")
    registry.reset()

    monkeypatch.setattr(youtube, "fetch_youtube_captions", lambda url, out: VTT)

    def _no_download(*a, **k):
        raise AssertionError("fast scan tidak boleh mengunduh video")

    monkeypatch.setattr(pipeline, "_download_source", _no_download)

    def _no_whisper():
        raise AssertionError("fast scan tidak boleh memanggil transcriber")

    monkeypatch.setattr(registry, "get_transcriber", _no_whisper)

    job = storage.create_job(
        source_type="url", source_url="https://youtu.be/dQw4w9WgXcQ",
        settings={"auto_render": False, "fast_scan": True},
    )
    pipeline.process_job(job)

    done = storage.get_job(job.id)
    assert done.status == storage.JOB_DONE, done.error
    assert done.source_path == ""
    assert done.settings.get("ingest_mode") == "captions"
    clips = storage.list_clips(job.id)
    assert len(clips) >= 1
    assert all(not c.rendered for c in clips)


def test_fast_scan_falls_back_to_download_on_empty_captions(tmp_path, monkeypatch):
    import app.pipeline as pipeline
    from app.adapters import registry
    from app.media import renderer

    monkeypatch.setattr(config, "LLM_DRIVER", "fake")
    monkeypatch.setattr(config, "TRANSCRIBER_DRIVER", "fake")
    registry.reset()

    monkeypatch.setattr(youtube, "fetch_youtube_captions", lambda url, out: "")

    def fake_download(url, work_dir):
        work_dir.mkdir(parents=True, exist_ok=True)
        p = work_dir / "source.mp4"
        p.write_bytes(b"video")
        return p

    monkeypatch.setattr(pipeline, "_download_source", fake_download)
    monkeypatch.setattr(renderer, "probe_video",
                        lambda p, **k: SimpleNamespace(duration=14.0))

    job = storage.create_job(
        source_type="url", source_url="https://youtu.be/dQw4w9WgXcQ",
        settings={"auto_render": False},
    )
    pipeline.process_job(job)

    done = storage.get_job(job.id)
    assert done.status == storage.JOB_DONE, done.error
    assert done.source_path and Path(done.source_path).is_file()
    assert done.settings.get("ingest_mode") == "download"


# ---- ensure_clip_source / ensure-source endpoint ---------------------------

def test_ensure_source_downloads_then_caches(client, monkeypatch):
    job = storage.create_job(source_type="url", source_url="https://youtu.be/abc12345678")
    clip = _clip(job, start=30.0, end=40.0)
    calls = []
    _fake_segment_download(monkeypatch, calls)

    res = client.post("/api/clips/clip1/ensure-source")
    assert res.status_code == 200
    data = res.json()
    assert data["ready"] is True
    assert data["offset"] == 25.0  # 30 - pad(5)
    assert data["cached"] is False
    assert data["ms"] >= 0
    assert clipsource.segment_path("clip1").is_file()
    assert clipsource.sidecar_path("clip1").is_file()
    assert calls == [(25.0, 45.0)]

    res2 = client.post("/api/clips/clip1/ensure-source")
    assert res2.status_code == 200
    assert res2.json()["cached"] is True
    assert calls == [(25.0, 45.0)]  # no second download
    assert clipsource.clip_time_offset(clip) == 25.0


def test_ensure_source_409_without_url(client):
    job = storage.create_job(source_type="file", source_name="x.mp4")
    _clip(job, start=0.0, end=5.0)
    res = client.post("/api/clips/clip1/ensure-source")
    assert res.status_code == 409
    assert "sumber video" in res.json()["detail"]


# ---- payload: ingest_mode + needs_download ---------------------------------

def test_job_payload_exposes_ingest_mode_and_needs_download(client):
    job = storage.create_job(source_type="url", source_url="https://youtu.be/abc12345678")
    _clip(job, start=1.0, end=6.0)

    data = client.get(f"/api/jobs/{job.id}").json()
    assert data["ingest_mode"] == "download"
    assert data["clips"][0]["needs_download"] is True

    storage.update_job(job.id, settings={"ingest_mode": "captions"})
    data = client.get(f"/api/jobs/{job.id}").json()
    assert data["ingest_mode"] == "captions"

    summary = next(j for j in client.get("/api/jobs").json() if j["id"] == job.id)
    assert summary["ingest_mode"] == "captions"


# ---- segment housekeeping --------------------------------------------------

def test_delete_clip_removes_segment(tmp_path):
    job = storage.create_job(source_type="url", source_url="https://youtu.be/abc12345678")
    _clip(job, start=0.0, end=5.0)
    clipsource.segments_dir().mkdir(parents=True, exist_ok=True)
    clipsource.segment_path("clip1").write_bytes(b"seg")
    clipsource.sidecar_path("clip1").write_text("{}", encoding="utf-8")

    storage.delete_clip_and_assets("clip1")
    assert not clipsource.segment_path("clip1").exists()
    assert not clipsource.sidecar_path("clip1").exists()


# ---- rebased transcript / preview ------------------------------------------

def test_transcript_endpoint_rebases_segment_offset(client, monkeypatch):
    from app.media import transcriber

    job = storage.create_job(source_type="url", source_url="https://youtu.be/abc12345678")
    _clip(job, start=30.0, end=40.0)
    calls = []
    _fake_segment_download(monkeypatch, calls)

    def fake_transcribe(video_path, work_dir, **kwargs):
        return Transcript(language="id", duration=20.0, segments=[
            Segment(6.0, 8.0, "halo", words=[Word(6.0, 7.0, "halo")]),
        ])

    monkeypatch.setattr(transcriber, "transcribe", fake_transcribe)

    data = client.get("/api/clips/clip1/transcript").json()
    assert data["reason"] == "ok"
    assert data["words"] == [{"start": 1.0, "end": 2.0, "text": "halo"}]


def test_preview_endpoint_cuts_relative_to_segment(client, monkeypatch):
    from app import web
    from app.media import renderer

    job = storage.create_job(source_type="url", source_url="https://youtu.be/abc12345678")
    _clip(job, start=30.0, end=40.0)
    calls = []
    _fake_segment_download(monkeypatch, calls)

    monkeypatch.setattr(renderer, "probe_video",
                        lambda p, **k: SimpleNamespace(duration=20.0))

    captured = {}

    def fake_cmd(source, out, start, duration):
        captured["source"] = source
        captured["start"] = start
        captured["duration"] = duration
        Path(out).write_bytes(b"preview")
        return ["fake-ffmpeg"]

    monkeypatch.setattr(web, "_preview_cmd", fake_cmd)
    monkeypatch.setattr(web.subprocess, "run",
                        lambda cmd, **k: SimpleNamespace(returncode=0, stderr=""))

    res = client.get("/api/clips/clip1/preview")
    assert res.status_code == 200
    assert captured["source"] == clipsource.segment_path("clip1")
    assert captured["start"] == 0.0  # clip starts at pad(5) into the segment
    assert captured["duration"] == pytest.approx(20.0)
