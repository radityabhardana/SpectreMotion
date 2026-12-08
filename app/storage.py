"""SQLite-backed storage for jobs and clips.

Deliberately small and dependency-free (stdlib `sqlite3`). The schema is kept
migration-friendly: bump `SCHEMA_VERSION` and add an ALTER in `_migrate` when
you need Postgres later — the accessors below are the only thing the rest of
the app touches, so swapping the backend later is a contained change.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from app import config

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")

SCHEMA_VERSION = 1

# Job lifecycle: queued -> running -> done | failed | canceled
JOB_QUEUED = "queued"
JOB_RUNNING = "running"
JOB_DONE = "done"
JOB_FAILED = "failed"
JOB_CANCELED = "canceled"

# The queue port writes "succeeded"/"leased" while the UI/storage speak
# "done"/"running". Normalize at the API boundary so every JSON response uses
# one vocabulary; the DB values are never rewritten.
_STATUS_ALIASES = {"succeeded": "done", "leased": "running"}


def normalize_status(status: str) -> str:
    return _STATUS_ALIASES.get(status, status)


_lock = threading.Lock()


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    """Ensure the schema exists by running the migration runner.

    Single source of truth: migrations own the schema. This used to duplicate
    CREATE TABLEs, which drifted from migrations (missing columns like
    user_id). Delegating avoids that class of bug entirely.
    """
    config.ensure_dirs()
    from app.db import migrate
    migrate.ensure_schema()


@dataclass
class Clip:
    id: str
    job_id: str
    idx: int
    start_s: float
    end_s: float
    viral_score: int = 0
    hook: str = ""
    topic: str = ""
    caption: str = ""
    reason: str = ""
    risk_flags: list[str] = field(default_factory=list)
    verdict: str = "pass"
    verdict_msg: str = ""
    output_path: str = ""
    rendered: bool = False
    status: str = "candidate"
    rank: int = 0
    thumbnail_path: str = ""
    style_overrides: Optional[dict[str, Any]] = None
    words_override: Optional[list[dict[str, Any]]] = None
    # Multi-segment clips: ordered, non-overlapping source-time ranges. When set,
    # start_s/end_s are the min/max bounds (kept in sync by the API boundary).
    segments: Optional[list[dict[str, Any]]] = None
    created_at: float = field(default_factory=time.time)

    @property
    def duration(self) -> float:
        # Multi-segment clips report the sum of the joined ranges, not the span.
        if self.segments:
            total = 0.0
            for seg in self.segments:
                try:
                    total += max(0.0, float(seg["end_s"]) - float(seg["start_s"]))
                except (KeyError, TypeError, ValueError):
                    continue
            return total
        return max(0.0, self.end_s - self.start_s)


@dataclass
class Job:
    id: str
    status: str
    stage: str = ""
    progress: float = 0.0
    source_type: str = "file"
    source_name: str = ""
    source_path: str = ""
    source_url: str = ""
    campaign_id: str = "none"
    template_path: str = ""
    settings: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    message: str = ""
    user_id: Optional[int] = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


def _job_from_row(row: sqlite3.Row) -> Job:
    return Job(
        id=row["id"],
        status=row["status"],
        stage=row["stage"],
        progress=row["progress"],
        source_type=row["source_type"],
        source_name=row["source_name"],
        source_path=row["source_path"],
        source_url=row["source_url"],
        campaign_id=row["campaign_id"],
        template_path=row["template_path"],
        settings=json.loads(row["settings_json"] or "{}"),
        error=row["error"],
        message=row["message"],
        user_id=row["user_id"] if "user_id" in row.keys() else None,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _parse_json(value: Any, default: Any = None) -> Any:
    """Best-effort JSON decode: corrupt/empty values fall back instead of crashing."""
    if value is None or value == "":
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _clip_from_row(row: sqlite3.Row) -> Clip:
    style_overrides = _parse_json(
        row["style_overrides_json"] if "style_overrides_json" in row.keys() else None
    )
    words_override = _parse_json(
        row["words_override_json"] if "words_override_json" in row.keys() else None
    )
    segments = _parse_json(
        row["segments_json"] if "segments_json" in row.keys() else None
    )
    return Clip(
        id=row["id"],
        job_id=row["job_id"],
        idx=row["idx"],
        start_s=row["start_s"],
        end_s=row["end_s"],
        viral_score=row["viral_score"],
        hook=row["hook"],
        topic=row["topic"],
        caption=row["caption"],
        reason=row["reason"],
        risk_flags=json.loads(row["risk_flags"] or "[]"),
        verdict=row["verdict"],
        verdict_msg=row["verdict_msg"],
        output_path=row["output_path"],
        rendered=bool(row["rendered"]),
        status=row["status"] if "status" in row.keys() else "candidate",
        rank=row["rank"] if "rank" in row.keys() else 0,
        thumbnail_path=row["thumbnail_path"] if "thumbnail_path" in row.keys() else "",
        style_overrides=style_overrides if isinstance(style_overrides, dict) else None,
        words_override=words_override if isinstance(words_override, list) else None,
        segments=segments if isinstance(segments, list) else None,
        created_at=row["created_at"],
    )


def create_job(
    *,
    source_type: str,
    source_name: str = "",
    source_path: str = "",
    source_url: str = "",
    campaign_id: str = "none",
    template_path: str = "",
    settings: Optional[dict[str, Any]] = None,
    user_id: Optional[int] = None,
) -> Job:
    now = time.time()
    job = Job(
        id=uuid.uuid4().hex,
        status=JOB_QUEUED,
        source_type=source_type,
        source_name=source_name,
        source_path=source_path,
        source_url=source_url,
        campaign_id=campaign_id,
        template_path=template_path,
        settings=settings or {},
        created_at=now,
        updated_at=now,
    )
    with _lock, _connect() as conn:
        conn.execute(
            """INSERT INTO jobs
               (id, created_at, updated_at, status, stage, progress, source_type,
                source_name, source_path, source_url, campaign_id, template_path,
                settings_json, error, message, user_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                job.id, job.created_at, job.updated_at, job.status, job.stage,
                job.progress, job.source_type, job.source_name, job.source_path,
                job.source_url, job.campaign_id, job.template_path,
                json.dumps(job.settings), job.error, job.message, user_id,
            ),
        )
        conn.commit()
    return job


def get_job(job_id: str) -> Optional[Job]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    return _job_from_row(row) if row else None


def list_jobs(limit: int = 100, user_id: Optional[int] = None) -> list[Job]:
    with _connect() as conn:
        if user_id is None:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE source_type != 'clip_render' "
                "ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            # Unowned (legacy) rows stay visible to any authenticated user, same
            # rule as require_owner; only another user's owned jobs are hidden.
            rows = conn.execute(
                "SELECT * FROM jobs WHERE source_type != 'clip_render' "
                "AND (user_id=? OR user_id IS NULL) "
                "ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
    return [_job_from_row(r) for r in rows]


# Queue writes "leased" for the short window between claim selection and the
# status flip to "running"; include both so nothing in-flight is missed.
_ACTIVE_RENDER_STATUSES = (JOB_QUEUED, "leased", JOB_RUNNING)


def list_active_clip_renders() -> list[Job]:
    """Child clip_render jobs still queued/running, oldest first.

    Deliberately separate from list_jobs(), which hides every clip_render row
    from the project list; the queue panel is the one place they surface.
    """
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE source_type = 'clip_render' "
            f"AND status IN ({','.join('?' * len(_ACTIVE_RENDER_STATUSES))}) "
            "ORDER BY created_at ASC",
            _ACTIVE_RENDER_STATUSES,
        ).fetchall()
    return [_job_from_row(r) for r in rows]


def update_job(job_id: str, **fields: Any) -> None:
    if not fields:
        return
    allowed = {
        "status", "stage", "progress", "error", "message",
        "campaign_id", "template_path", "source_path", "source_name", "settings",
    }
    cols, vals = [], []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key == "settings":
            key, value = "settings_json", json.dumps(value)
        if key == "settings_json":
            pass
        cols.append(f"{key}=?")
        vals.append(value)
    if not cols:
        return
    cols.append("updated_at=?")
    vals.append(time.time())
    vals.append(job_id)
    with _lock, _connect() as conn:
        conn.execute(f"UPDATE jobs SET {', '.join(cols)} WHERE id=?", vals)
        conn.commit()


def retry_job(job_id: str, source_name: Optional[str] = None) -> bool:
    """Reset a failed or canceled job back to queued so a worker will claim it."""
    now = time.time()
    with _lock, _connect() as conn:
        if source_name:
            conn.execute(
                """UPDATE jobs SET
                   status=?, stage=?, progress=0.0, error='',
                   message='Menunggu giliran...', source_name=?,
                   available_at=?, lease_owner=NULL,
                   lease_expires_at=NULL, finished_at=NULL, attempt=0, updated_at=?
                   WHERE id=?""",
                (JOB_QUEUED, "queued", source_name, now, now, job_id),
            )
        else:
            conn.execute(
                """UPDATE jobs SET
                   status=?, stage=?, progress=0.0, error='',
                   message='Menunggu giliran...',
                   available_at=?, lease_owner=NULL,
                   lease_expires_at=NULL, finished_at=NULL, attempt=0, updated_at=?
                   WHERE id=?""",
                (JOB_QUEUED, "queued", now, now, job_id),
            )
        conn.commit()
    return True


def claim_next_job() -> Optional[Job]:
    """Atomically claim the oldest queued job (safe across processes)."""
    with _lock, _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM jobs WHERE status=? ORDER BY created_at LIMIT 1",
            (JOB_QUEUED,),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        conn.execute(
            "UPDATE jobs SET status=?, stage=?, updated_at=? WHERE id=?",
            (JOB_RUNNING, "starting", time.time(), row["id"]),
        )
        conn.commit()
        job = _job_from_row(row)
    job.status = JOB_RUNNING
    return job


def delete_job(job_id: str) -> bool:
    """Permanently delete a job and all its related database records."""
    with _lock, _connect() as conn:
        conn.execute("DELETE FROM clips WHERE job_id=?", (job_id,))
        conn.execute("DELETE FROM job_events WHERE job_id=?", (job_id,))
        conn.execute("DELETE FROM job_stages WHERE job_id=?", (job_id,))
        res = conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        conn.commit()
        return res.rowcount > 0


def _purge_clip_caches(clip_id: str) -> int:
    """Remove all disk caches keyed by clip id (preview + video thumb + face track + segments + transcripts)."""
    if not isinstance(clip_id, str) or not _SAFE_ID_RE.match(clip_id):
        return 0
    removed = 0
    folders = ["facetracks", "thumbs", "segments", "previews"]
    for folder in folders:
        d = config.DATA_DIR / folder
        if d.is_dir():
            try:
                for p in d.glob(f"{clip_id}*"):
                    if p.is_file():
                        p.unlink(missing_ok=True)
                        removed += 1
            except OSError:
                pass

    if config.TRANSCRIPT_CACHE_DIR.is_dir():
        try:
            for p in config.TRANSCRIPT_CACHE_DIR.glob(f"*{clip_id}*"):
                if p.is_file():
                    p.unlink(missing_ok=True)
                    removed += 1
        except OSError:
            pass
    return removed


def invalidate_clip_preview_caches(clip_id: str) -> int:
    """Remove derived preview/thumb/facetrack caches when clip timing/segments change (keeps segments & transcripts)."""
    if not isinstance(clip_id, str) or not _SAFE_ID_RE.match(clip_id):
        return 0
    removed = 0
    for folder in ("facetracks", "thumbs", "previews"):
        d = config.DATA_DIR / folder
        if d.is_dir():
            try:
                for p in d.glob(f"{clip_id}*"):
                    if p.is_file():
                        p.unlink(missing_ok=True)
                        removed += 1
            except OSError:
                pass
    return removed


def delete_job_and_assets(job_id: str) -> dict[str, Any]:
    """Permanently delete a job, all its rendered MP4 clips, source video, temp dirs, and DB records."""
    if not isinstance(job_id, str) or not _SAFE_ID_RE.match(job_id):
        return {"ok": False, "deleted_files": 0, "freed_mb": 0.0}
    import shutil
    from app import config

    deleted_files = 0
    freed_bytes = 0

    job = get_job(job_id)
    clips = list_clips(job_id)

    # 1. Delete all rendered clip video files
    for c in clips:
        if c.output_path:
            p = Path(c.output_path)
            if p.is_file():
                try:
                    freed_bytes += p.stat().st_size
                    p.unlink(missing_ok=True)
                    deleted_files += 1
                except OSError:
                    pass
        deleted_files += _purge_clip_caches(c.id)

    # Check for any remaining files with this job_id in output dir
    if config.OUTPUT_DIR.is_dir():
        for p in config.OUTPUT_DIR.glob(f"{job_id}*"):
            if p.is_file():
                try:
                    freed_bytes += p.stat().st_size
                    p.unlink(missing_ok=True)
                    deleted_files += 1
                except OSError:
                    pass

    # 2. Delete source video file
    if job and job.source_path:
        sp = Path(job.source_path)
        if sp.is_file():
            try:
                freed_bytes += sp.stat().st_size
                sp.unlink(missing_ok=True)
                deleted_files += 1
            except OSError:
                pass

    if config.UPLOAD_DIR.is_dir():
        for p in config.UPLOAD_DIR.glob(f"{job_id}*"):
            if p.is_file():
                try:
                    freed_bytes += p.stat().st_size
                    p.unlink(missing_ok=True)
                    deleted_files += 1
                except OSError:
                    pass

    # 2b. Delete the cached poster frame (data/posters/<job_id>.jpg)
    poster = config.DATA_DIR / "posters" / f"{job_id}.jpg"
    try:
        if poster.is_file():
            poster.unlink(missing_ok=True)
            deleted_files += 1
    except OSError:
        pass

    # 2c. Delete cached transcript files matching job_id or source video stem
    if config.TRANSCRIPT_CACHE_DIR.is_dir():
        try:
            for p in config.TRANSCRIPT_CACHE_DIR.glob(f"*{job_id}*"):
                if p.is_file():
                    try:
                        freed_bytes += p.stat().st_size
                        p.unlink(missing_ok=True)
                        deleted_files += 1
                    except OSError:
                        pass
            if job and job.source_path:
                stem = Path(job.source_path).stem
                if stem and stem != job_id:
                    for p in config.TRANSCRIPT_CACHE_DIR.glob(f"*{stem}*"):
                        if p.is_file():
                            try:
                                freed_bytes += p.stat().st_size
                                p.unlink(missing_ok=True)
                                deleted_files += 1
                            except OSError:
                                pass
        except OSError:
            pass

    # 2d. Clean any stray cache files in facetracks, thumbs, previews, segments with job_id
    for folder in ["facetracks", "thumbs", "segments", "previews", "posters"]:
        d = config.DATA_DIR / folder
        if d.is_dir():
            try:
                for p in d.glob(f"*{job_id}*"):
                    if p.is_file():
                        try:
                            freed_bytes += p.stat().st_size
                            p.unlink(missing_ok=True)
                            deleted_files += 1
                        except OSError:
                            pass
            except OSError:
                pass

    # 2e. Clean exported temporary ZIP files in system temp dir
    try:
        import tempfile
        tmp_dir = Path(tempfile.gettempdir())
        if tmp_dir.is_dir():
            for p in tmp_dir.glob(f"export_{job_id}_*.zip"):
                if p.is_file():
                    try:
                        freed_bytes += p.stat().st_size
                        p.unlink(missing_ok=True)
                        deleted_files += 1
                    except OSError:
                        pass
    except Exception:
        pass

    # 3. Clean temporary work directories
    if config.WORK_DIR.is_dir():
        shutil.rmtree(config.WORK_DIR / job_id, ignore_errors=True)
        shutil.rmtree(config.WORK_DIR / f"recover_{job_id}", ignore_errors=True)
        try:
            for p in config.WORK_DIR.glob(f"*{job_id}*"):
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                elif p.is_file():
                    p.unlink(missing_ok=True)
        except OSError:
            pass

    # 4. Clean database records (job + clips + events + stages + child clip render jobs)
    with _lock, _connect() as conn:
        child_rows = conn.execute(
            "SELECT id FROM jobs WHERE settings_json LIKE ?",
            (f'%"{job_id}"%',),
        ).fetchall()
        for r in child_rows:
            conn.execute("DELETE FROM clips WHERE job_id=?", (r["id"],))
            conn.execute("DELETE FROM job_events WHERE job_id=?", (r["id"],))
            conn.execute("DELETE FROM job_stages WHERE job_id=?", (r["id"],))
            conn.execute("DELETE FROM jobs WHERE id=?", (r["id"],))

        conn.execute("DELETE FROM clips WHERE job_id=?", (job_id,))
        conn.execute("DELETE FROM job_events WHERE job_id=?", (job_id,))
        conn.execute("DELETE FROM job_stages WHERE job_id=?", (job_id,))
        conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        conn.commit()

    return {
        "ok": True,
        "deleted_files": deleted_files,
        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
    }


def delete_jobs_batch(job_ids: list[str]) -> dict:
    total_deleted_files = 0
    total_freed_mb = 0.0
    deleted_jobs = 0
    for jid in job_ids:
        res = delete_job_and_assets(jid)
        if res.get("ok"):
            deleted_jobs += 1
            total_deleted_files += res.get("deleted_files", 0)
            total_freed_mb += res.get("freed_mb", 0.0)
    return {
        "ok": True,
        "deleted_jobs": deleted_jobs,
        "deleted_files": total_deleted_files,
        "freed_mb": round(total_freed_mb, 2),
    }


def delete_clip_and_assets(clip_id: str) -> dict:
    clip = get_clip(clip_id)
    if not clip:
        return {"ok": False, "error": "Clip tidak ditemukan"}
    deleted_files = 0
    freed_bytes = 0
    if clip.output_path:
        p = Path(clip.output_path)
        if p.is_file():
            try:
                freed_bytes += p.stat().st_size
                p.unlink(missing_ok=True)
                deleted_files += 1
            except OSError:
                pass
    deleted_files += _purge_clip_caches(clip_id)
    with _lock, _connect() as conn:
        conn.execute("DELETE FROM clips WHERE id=?", (clip_id,))
        conn.commit()
    return {
        "ok": True,
        "deleted_files": deleted_files,
        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
    }


def delete_clips_batch(clip_ids: list[str]) -> dict:
    deleted_clips = 0
    deleted_files = 0
    freed_mb = 0.0
    for cid in clip_ids:
        res = delete_clip_and_assets(cid)
        if res.get("ok"):
            deleted_clips += 1
            deleted_files += res.get("deleted_files", 0)
            freed_mb += res.get("freed_mb", 0.0)
    return {
        "ok": True,
        "deleted_clips": deleted_clips,
        "deleted_files": deleted_files,
        "freed_mb": round(freed_mb, 2),
    }


def purge_dead_sessions(user_id: Optional[int] = None) -> int:
    """Permanently delete jobs with status 'failed' or 'canceled' along with their files."""
    sql = "SELECT id FROM jobs WHERE status IN (?, ?)"
    params: list[Any] = [JOB_CANCELED, JOB_FAILED]
    if user_id is not None:
        sql += " AND (user_id = ? OR user_id IS NULL)"
        params.append(user_id)
    with _connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    count = 0
    for r in rows:
        try:
            delete_job_and_assets(r["id"])
            count += 1
        except Exception:
            pass
    return count


_YOUTUBE_ID_RE = re.compile(r"(?:v=|youtu\.be/|/shorts/|/live/)([A-Za-z0-9_-]{11})")


def youtube_thumbnail_from_url(url: Optional[str]) -> Optional[str]:
    """Return high-quality YouTube thumbnail URL when `url` contains a video ID."""
    if not url:
        return None
    m = _YOUTUBE_ID_RE.search(str(url))
    return f"https://i.ytimg.com/vi/{m.group(1)}/hqdefault.jpg" if m else None


def list_sessions_with_stats(limit: int = 100, user_id: Optional[int] = None) -> list[dict]:
    """List original video sessions with total clips and rendered clips counts.

    Failed/canceled sessions are NOT purged here — deletion is explicit via
    `purge_dead_sessions()` (POST /api/jobs/purge-failed). When `user_id` is
    given, only that user's sessions (plus unowned legacy rows) are returned.
    """
    sql = (
        """SELECT j.*,
                  COUNT(c.id) as total_clips,
                  SUM(CASE WHEN c.rendered = 1 THEN 1 ELSE 0 END) as rendered_clips
           FROM jobs j
           LEFT JOIN clips c ON c.job_id = j.id
           WHERE j.source_type != 'clip_render'
             AND j.status NOT IN ('canceled', 'failed')"""
    )
    params: list = []
    if user_id is not None:
        sql += " AND (j.user_id = ? OR j.user_id IS NULL)"
        params.append(user_id)
    sql += " GROUP BY j.id ORDER BY j.created_at DESC LIMIT ?"
    params.append(limit)
    with _connect() as conn:
        rows = conn.execute(sql, params).fetchall()
        return [
            {
                "id": r["id"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "status": normalize_status(r["status"]),
                "stage": r["stage"],
                "progress": r["progress"],
                "message": r["message"],
                "error": r["error"],
                "source_type": r["source_type"],
                "source_name": r["source_name"] or r["source_url"] or "(file)",
                "channel_name": (_parse_json(r["settings_json"], {}) or {}).get("channel_name", ""),
                "source_url": r["source_url"],
                "source_path": r["source_path"],
                "poster_url": (
                    f"/api/jobs/{r['id']}/poster"
                    if (r["source_path"] and Path(r["source_path"]).is_file())
                    else youtube_thumbnail_from_url(r["source_url"])
                ),
                "total_clips": int(r["total_clips"] or 0),
                "rendered_clips": int(r["rendered_clips"] or 0),
            }
            for r in rows
        ]


# ---- Clips ----

def _dump_json(value: Any) -> Optional[str]:
    return None if value is None else json.dumps(value, ensure_ascii=False)


def add_clip(job_id: str, clip: Clip) -> None:
    with _lock, _connect() as conn:
        conn.execute(
            """INSERT INTO clips
               (id, job_id, idx, created_at, start_s, end_s, viral_score, hook,
                topic, caption, reason, risk_flags, verdict, verdict_msg,
                output_path, rendered, style_overrides_json, words_override_json,
                segments_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                clip.id, job_id, clip.idx, clip.created_at, clip.start_s, clip.end_s,
                clip.viral_score, clip.hook, clip.topic, clip.caption, clip.reason,
                json.dumps(clip.risk_flags), clip.verdict, clip.verdict_msg,
                clip.output_path, 1 if clip.rendered else 0,
                _dump_json(clip.style_overrides), _dump_json(clip.words_override),
                _dump_json(clip.segments),
            ),
        )
        conn.commit()


def replace_clips(job_id: str, clips: Iterable[Clip]) -> None:
    with _lock, _connect() as conn:
        conn.execute("DELETE FROM clips WHERE job_id=?", (job_id,))
        for clip in clips:
            conn.execute(
                """INSERT INTO clips
                   (id, job_id, idx, created_at, start_s, end_s, viral_score, hook,
                    topic, caption, reason, risk_flags, verdict, verdict_msg,
                    output_path, rendered, style_overrides_json, words_override_json,
                    segments_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    clip.id, job_id, clip.idx, clip.created_at, clip.start_s,
                    clip.end_s, clip.viral_score, clip.hook, clip.topic,
                    clip.caption, clip.reason, json.dumps(clip.risk_flags),
                    clip.verdict, clip.verdict_msg, clip.output_path,
                    1 if clip.rendered else 0,
                    _dump_json(clip.style_overrides), _dump_json(clip.words_override),
                    _dump_json(clip.segments),
                ),
            )
        conn.commit()


def get_clip(clip_id: str) -> Optional[Clip]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
    return _clip_from_row(row) if row else None


def list_clips(job_id: str) -> list[Clip]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM clips WHERE job_id=? ORDER BY idx", (job_id,)
        ).fetchall()
    return [_clip_from_row(r) for r in rows]


def update_clip(clip_id: str, **fields: Any) -> None:
    if not fields:
        return
    allowed = {
        "hook", "topic", "caption", "verdict", "verdict_msg",
        "output_path", "rendered", "risk_flags", "viral_score",
        "status", "rank", "thumbnail_path",
        "start_s", "end_s", "style_overrides", "words_override", "segments",
    }
    cols, vals = [], []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key == "risk_flags":
            value = json.dumps(value)
        elif key in ("style_overrides", "words_override", "segments"):
            key, value = f"{key}_json", _dump_json(value)
        elif key == "rendered":
            value = 1 if value else 0
        elif key == "output_path" and value is None:
            value = ""  # NOT NULL column; invalidation clears via empty string
        cols.append(f"{key}=?")
        vals.append(value)
    if not cols:
        return
    vals.append(clip_id)
    with _lock, _connect() as conn:
        conn.execute(f"UPDATE clips SET {', '.join(cols)} WHERE id=?", vals)
        conn.commit()


# ---- Template overrides (custom presets) ----

def list_template_overrides() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM template_overrides ORDER BY updated_at DESC"
        ).fetchall()
    return [
        {
            "id": r["id"], "preset_id": r["preset_id"], "name": r["name"],
            "props": json.loads(r["props_json"] or "{}"),
            "is_default": bool(r["is_default"]),
        }
        for r in rows
    ]


def save_template_override(name: str, props: dict[str, Any],
                           preset_id: str = "custom") -> str:
    now = time.time()
    with _lock, _connect() as conn:
        existing = conn.execute(
            "SELECT id FROM template_overrides WHERE name=?", (name,)
        ).fetchone()
        if existing is not None:
            conn.execute(
                "UPDATE template_overrides SET props_json=?, preset_id=?, updated_at=? "
                "WHERE id=?",
                (json.dumps(props), preset_id, now, existing["id"]),
            )
            conn.commit()
            return existing["id"]
        oid = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO template_overrides(id, preset_id, name, props_json, "
            "is_default, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            (oid, preset_id, name, json.dumps(props), 0, now, now),
        )
        conn.commit()
    return oid


def get_template_override(name: str) -> Optional[dict[str, Any]]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM template_overrides WHERE name=?", (name,)
        ).fetchone()
    if row is None:
        return None
    return {"id": row["id"], "name": row["name"], "preset_id": row["preset_id"],
            "props": json.loads(row["props_json"] or "{}")}


# ---- Brand kits (saved style themes; flat JSON file, no DB migration) ----

def _brand_kits_path() -> Path:
    return config.DATA_DIR / "brand_kits.json"


def _clean_style(style: Any) -> Any:
    """Drop None/empty leaves so the on-disk JSON stays tidy."""
    if isinstance(style, dict):
        out = {}
        for key, value in style.items():
            value = _clean_style(value)
            if value is None or value == "" or value == {} or value == []:
                continue
            out[key] = value
        return out
    if isinstance(style, list):
        return [_clean_style(v) for v in style]
    return style


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)  # atomic on the same filesystem


def _read_brand_kits() -> list[dict[str, Any]]:
    path = _brand_kits_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    kits = data.get("kits") if isinstance(data, dict) else None
    return kits if isinstance(kits, list) else []


def list_brand_kits() -> list[dict[str, Any]]:
    """All brand kits, newest (most recently updated) first."""
    return sorted(_read_brand_kits(), key=lambda k: k.get("updated_at", ""), reverse=True)


def get_brand_kit(kit_id: str) -> Optional[dict[str, Any]]:
    return next((k for k in _read_brand_kits() if k.get("id") == kit_id), None)


def save_brand_kit(name: str, style_overrides: dict[str, Any],
                   kit_id: Optional[str] = None) -> dict[str, Any]:
    """Upsert a brand kit. When `kit_id` matches an existing kit it is updated
    (created_at kept); otherwise a new kit is created with a short id."""
    now = datetime.now(timezone.utc).isoformat()
    style = _clean_style(style_overrides or {})
    with _lock:
        kits = _read_brand_kits()
        existing = next((k for k in kits if k.get("id") == kit_id), None) if kit_id else None
        if existing is not None:
            existing["name"] = name
            existing["style_overrides"] = style
            existing["updated_at"] = now
            kit = existing
        else:
            kit = {
                "id": kit_id or uuid.uuid4().hex[:12],
                "name": name,
                "created_at": now,
                "updated_at": now,
                "style_overrides": style,
            }
            kits.append(kit)
        _atomic_write_json(_brand_kits_path(), {"kits": kits})
    return kit


def delete_brand_kit(kit_id: str) -> bool:
    with _lock:
        kits = _read_brand_kits()
        remaining = [k for k in kits if k.get("id") != kit_id]
        if len(remaining) == len(kits):
            return False
        _atomic_write_json(_brand_kits_path(), {"kits": remaining})
        return True


def _channel_bookmarks_path() -> Path:
    return config.DATA_DIR / "channel_bookmarks.json"


def _read_channel_bookmarks() -> list[dict[str, Any]]:
    path = _channel_bookmarks_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    channels = data.get("channels") if isinstance(data, dict) else None
    return channels if isinstance(channels, list) else []


def list_channel_bookmarks() -> list[dict[str, Any]]:
    """All bookmarked YouTube channels, newest updated first."""
    return sorted(_read_channel_bookmarks(), key=lambda c: c.get("updated_at", ""), reverse=True)


def get_channel_bookmark(channel_id: str) -> Optional[dict[str, Any]]:
    return next((c for c in _read_channel_bookmarks() if c.get("id") == channel_id), None)


def save_channel_bookmark(channel_data: dict[str, Any]) -> dict[str, Any]:
    """Upsert a channel bookmark."""
    cid = channel_data.get("id")
    if not cid:
        raise ValueError("channel id tidak boleh kosong")
    now = datetime.now(timezone.utc).isoformat()
    with _lock:
        channels = _read_channel_bookmarks()
        existing = next((c for c in channels if c.get("id") == cid), None)
        if existing is not None:
            existing.update(channel_data)
            existing["updated_at"] = now
            res = existing
        else:
            channel_data["created_at"] = channel_data.get("created_at") or now
            channel_data["updated_at"] = now
            channels.append(channel_data)
            res = channel_data
        _atomic_write_json(_channel_bookmarks_path(), {"channels": channels})
    return res


def delete_channel_bookmark(channel_id: str) -> bool:
    with _lock:
        channels = _read_channel_bookmarks()
        remaining = [c for c in channels if c.get("id") != channel_id]
        if len(remaining) == len(channels):
            return False
        _atomic_write_json(_channel_bookmarks_path(), {"channels": remaining})
        return True

