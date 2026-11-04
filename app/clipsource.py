"""Resolve the media file a clip needs (full source or cached segment).

Fast-scan jobs never download the whole video; each clip pulls a padded
`[start-pad, end+pad]` segment on demand and remembers where it starts so all
timings can be rebased. Everything is keyed by clip id under `data/segments`.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Optional

from app import config, storage

log = logging.getLogger("spectre.clipsource")


def segments_dir() -> Path:
    return config.DATA_DIR / "segments"


def segment_path(clip_id: str) -> Path:
    return segments_dir() / f"{clip_id}.mp4"


def sidecar_path(clip_id: str) -> Path:
    return segments_dir() / f"{clip_id}.json"


def _full_source(job) -> Optional[Path]:
    if job and job.source_path:
        path = Path(job.source_path)
        if path.is_file():
            return path
    return None


def _read_sidecar(clip_id: str) -> dict:
    try:
        data = json.loads(sidecar_path(clip_id).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def segment_bounds(clip) -> tuple[float, float]:
    """Padded window to download for a clip, clamped to >= 0 and max length."""
    pad = max(0.0, float(config.FAST_SCAN_PAD_S))
    start = max(0.0, float(clip.start_s) - pad)
    end = max(start, float(clip.end_s) + pad)
    limit = max(1.0, float(config.FAST_SCAN_MAX_SEGMENT_S))
    if end - start > limit:
        end = start + limit
    return start, end


def clip_time_offset(clip) -> float:
    """Seconds the clip's media file starts at inside the original video."""
    job = storage.get_job(clip.job_id)
    if _full_source(job):
        return 0.0
    try:
        return float(_read_sidecar(clip.id).get("offset", 0.0))
    except (TypeError, ValueError):
        return 0.0


def _segment_valid(clip, job) -> bool:
    path = segment_path(clip.id)
    meta = _read_sidecar(clip.id)
    if not path.is_file() or path.stat().st_size == 0 or not meta:
        return False
    if meta.get("url") != (job.source_url if job else None):
        return False
    start, end = segment_bounds(clip)
    try:
        cached_start = float(meta["offset"])
        cached_end = float(meta["end"])
    except (KeyError, TypeError, ValueError):
        return False
    return abs(cached_start - start) <= 0.01 and cached_end + 0.01 >= end


def clip_source_path(clip) -> Optional[Path]:
    """Existing media for a clip, without downloading anything."""
    job = storage.get_job(clip.job_id)
    full = _full_source(job)
    if full:
        return full
    if job is not None and _segment_valid(clip, job):
        return segment_path(clip.id)
    return None


def ensure_clip_source(clip) -> Path:
    """Return a usable media file for `clip`, downloading a segment if needed."""
    job = storage.get_job(clip.job_id)
    if job is None:
        raise ValueError("sumber video tidak tersedia")
    existing = clip_source_path(clip)
    if existing is not None:
        return existing
    if not job.source_url:
        raise ValueError("sumber video tidak tersedia")

    from app.ingest import urls, youtube

    if not urls.is_youtube_url(job.source_url):
        raise ValueError("sumber video tidak tersedia")

    start, end = segment_bounds(clip)
    out_dir = segments_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = youtube.download_youtube_segment(
        job.source_url, clip.id, start, end, out_dir=out_dir
    )
    meta = {
        "offset": start,
        "end": end,
        "url": job.source_url,
        "created_at": time.time(),
    }
    try:
        sidecar_path(clip.id).write_text(json.dumps(meta), encoding="utf-8")
    except OSError as exc:
        log.warning("Gagal menulis sidecar segmen %s: %s", clip.id[:8], exc)
        path.unlink(missing_ok=True)
        raise ValueError(f"Gagal menyimpan metadata segmen: {exc}") from exc
    return path