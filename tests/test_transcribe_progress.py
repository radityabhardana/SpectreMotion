"""Tests for Whisper live progress callbacks, CPU thread resolution, and pipeline wiring."""

import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import cancel, config, storage
from app.adapters import registry
from app.adapters.fakes import FakeTranscriber
from app.adapters.transcriber_whisper import WhisperTranscriberAdapter
from app.media import transcriber
from app.media.transcriber import Segment, Transcript, Word


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    dbp = tmp_path / "app.db"
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    for modname in ("queue_sqlite", "events_memory"):
        m = __import__(f"app.adapters.{modname}", fromlist=["config"])
        monkeypatch.setattr(m.config, "DB_PATH", dbp)
    from app.db import migrate
    monkeypatch.setattr(migrate.config, "DB_PATH", dbp)
    config.ensure_dirs()
    config.TRANSCRIPT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    storage.init_db()
    registry.reset()
    yield tmp_path


def test_resolve_cpu_threads_explicit_and_auto(monkeypatch):
    monkeypatch.setattr(config, "WHISPER_CPU_THREADS", 6)
    assert transcriber._resolve_cpu_threads() == 6

    monkeypatch.setattr(config, "WHISPER_CPU_THREADS", 0)
    monkeypatch.setattr(transcriber.os, "cpu_count", lambda: 12)
    assert transcriber._resolve_cpu_threads() == 6

    monkeypatch.setattr(transcriber.os, "cpu_count", lambda: 2)
    assert transcriber._resolve_cpu_threads() == 2

    monkeypatch.setattr(transcriber.os, "cpu_count", lambda: 32)
    assert transcriber._resolve_cpu_threads() == 8


def test_transcribe_streams_throttled_progress_and_ends_at_duration(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    src = tmp_path / "sample.mp4"
    src.write_bytes(b"video")
    work = tmp_path / "work"
    work.mkdir()

    monkeypatch.setattr(transcriber, "extract_audio", lambda vp, wav, **kw: wav)

    fake_segs = [
        SimpleNamespace(
            start=0.0, end=10.0, text="satu", no_speech_prob=0.1, avg_logprob=-0.2,
            words=[SimpleNamespace(start=0.0, end=10.0, word="satu")],
        ),
        # +1s out of 100s = 1% (< 2%) and monotonic unchanged -> throttled
        SimpleNamespace(
            start=10.0, end=11.0, text="dua", no_speech_prob=0.1, avg_logprob=-0.2,
            words=[SimpleNamespace(start=10.0, end=11.0, word="dua")],
        ),
        # +40s -> >= 2% -> emitted
        SimpleNamespace(
            start=11.0, end=51.0, text="tiga", no_speech_prob=0.1, avg_logprob=-0.2,
            words=[SimpleNamespace(start=11.0, end=51.0, word="tiga")],
        ),
        # stops at 90s (< 100s total duration) -> final callback emits (100.0, 100.0)
        SimpleNamespace(
            start=51.0, end=90.0, text="empat", no_speech_prob=0.1, avg_logprob=-0.2,
            words=[SimpleNamespace(start=51.0, end=90.0, word="empat")],
        ),
    ]

    class _FakeModel:
        def transcribe(self, *args, **kwargs):
            return iter(fake_segs), SimpleNamespace(language="id", duration=100.0)

    monkeypatch.setattr(transcriber, "_get_model", lambda: _FakeModel())
    # Keep monotonic constant at 10.0 so throttling depends solely on >= 2% progress steps.
    monkeypatch.setattr(transcriber.time, "monotonic", lambda: 10.0)

    seen: list[tuple[float, float]] = []
    result = transcriber.transcribe(
        src, work, use_cache=False, on_progress=lambda d, t: seen.append((d, t))
    )

    assert len(result.segments) == 4
    assert seen[0] == (10.0, 100.0)
    assert (11.0, 100.0) not in seen
    assert (51.0, 100.0) in seen
    assert seen[-1] == (100.0, 100.0)


def test_transcribe_propagates_cancel_from_on_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    src = tmp_path / "sample.mp4"
    src.write_bytes(b"video")
    work = tmp_path / "work"
    work.mkdir()

    monkeypatch.setattr(transcriber, "extract_audio", lambda vp, wav, **kw: wav)
    segs = [SimpleNamespace(start=0.0, end=5.0, text="hi", no_speech_prob=0.0, avg_logprob=-0.1, words=[])]

    class _FakeModel:
        def transcribe(self, *args, **kwargs):
            return iter(segs), SimpleNamespace(language="id", duration=10.0)

    monkeypatch.setattr(transcriber, "_get_model", lambda: _FakeModel())

    def _abort(done_s, total_s):
        raise cancel.JobCancelled("dibatalkan")

    with pytest.raises(cancel.JobCancelled):
        transcriber.transcribe(src, work, use_cache=False, on_progress=_abort)


def test_transcriber_adapters_accept_and_forward_on_progress(tmp_path, monkeypatch):
    for fn in (FakeTranscriber.transcribe, WhisperTranscriberAdapter.transcribe, transcriber.transcribe):
        assert "on_progress" in inspect.signature(fn).parameters

    fake_seen = []
    FakeTranscriber().transcribe("v.mp4", str(tmp_path), on_progress=lambda d, t: fake_seen.append((d, t)))
    assert fake_seen == [(14.0, 14.0)]

    captured = {}

    def _stub_impl(vp, wd, *, token=None, on_progress=None):
        captured["vp"] = vp
        captured["wd"] = wd
        captured["token"] = token
        captured["on_progress"] = on_progress
        return Transcript(language="id", duration=1.0, segments=[])

    monkeypatch.setattr(transcriber, "transcribe", _stub_impl)
    cb = lambda d, t: None
    WhisperTranscriberAdapter().transcribe(str(tmp_path / "a.mp4"), str(tmp_path), on_progress=cb)
    assert captured["vp"] == Path(tmp_path / "a.mp4")
    assert captured["wd"] == Path(tmp_path)
    assert captured["on_progress"] is cb


def test_process_job_maps_transcribe_progress_to_20_54(isolated_env, monkeypatch):
    import app.pipeline as pipeline

    src = isolated_env / "uploads" / "in.mp4"
    src.write_bytes(b"video")

    monkeypatch.setattr(config, "LLM_DRIVER", "fake")
    registry.reset()
    monkeypatch.setattr(
        pipeline.renderer,
        "probe_video",
        lambda p, **k: SimpleNamespace(duration=120.0, width=1080, height=1920, has_audio=True),
    )

    class _StreamingTranscriber:
        def transcribe(self, video_path, work_dir, *, token=None, on_progress=None):
            assert on_progress is not None
            on_progress(0.0, 120.0)
            on_progress(60.0, 120.0)
            on_progress(120.0, 120.0)
            return Transcript(
                language="id",
                duration=120.0,
                segments=[
                    Segment(0.0, 8.0, "Pembuka", [Word(0.0, 1.0, "Pembuka")]),
                    Segment(9.0, 14.0, "Penutup", [Word(9.0, 11.0, "Penutup")]),
                ],
            )

    monkeypatch.setattr(registry, "get_transcriber", lambda: _StreamingTranscriber())

    job = storage.create_job(
        source_type="file", source_name="in.mp4", source_path=str(src),
        settings={"auto_render": False},
    )

    seen: list[tuple[str, float, str]] = []
    pipeline.process_job(job, progress=lambda st, pct, msg: seen.append((st, pct, msg)))

    trans_events = [(st, pct, msg) for st, pct, msg in seen if st == "transcribe"]
    assert trans_events[0][1] == pytest.approx(0.20)
    assert (0.37, "Transkripsi audio (01:00 / 02:00)...") in [
        (round(pct, 2), msg) for _, pct, msg in trans_events
    ]
    assert (0.54, "Transkripsi audio (02:00 / 02:00)...") in [
        (round(pct, 2), msg) for _, pct, msg in trans_events
    ]
    assert all(0.20 <= pct <= 0.54 + 1e-9 for _, pct, _ in trans_events)


def test_process_job_skips_on_progress_for_legacy_transcriber(isolated_env, monkeypatch):
    import app.pipeline as pipeline

    src = isolated_env / "uploads" / "legacy.mp4"
    src.write_bytes(b"video")

    monkeypatch.setattr(config, "LLM_DRIVER", "fake")
    registry.reset()
    monkeypatch.setattr(
        pipeline.renderer,
        "probe_video",
        lambda p, **k: SimpleNamespace(duration=14.0, width=1080, height=1920, has_audio=True),
    )

    class _LegacyTranscriber:
        def transcribe(self, video_path, work_dir, *, token=None):
            return Transcript(
                language="id",
                duration=14.0,
                segments=[Segment(0.0, 8.0, "Pembuka", [Word(0.0, 1.0, "Pembuka")])],
            )

    monkeypatch.setattr(registry, "get_transcriber", lambda: _LegacyTranscriber())

    job = storage.create_job(
        source_type="file", source_name="legacy.mp4", source_path=str(src),
        settings={"auto_render": False},
    )
    pipeline.process_job(job)
    assert storage.get_job(job.id).status == storage.JOB_DONE
