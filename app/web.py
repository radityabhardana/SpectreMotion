"""SpectreMotion Web Application (FastAPI).

Provides:
- Web UI: Dashboard, Video Upload / YouTube Link, Hook Preset selector.
- Live Job Tracking: Server-Sent Events (SSE) with real-time progress & stage heartbeat.
- Viral Clip Catalog: Card grid, viral score, standalone reasoning, and in-browser 9:16 video player preview.
- Hook Studio: Integrated visual template editor.
- Embedded Worker: Runs in a background daemon thread so 1-click startup is all that is needed.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask

from app import campaign as campaign_mod
from app import clipsource, config, hookstudio, storage
from app.adapters import registry
from app.db import migrate
from app.errors import SpectreError
from app.logging_setup import setup_logging

setup_logging(log_dir=config.LOG_DIR, level=getattr(logging, config.LOG_LEVEL, logging.INFO))
log = logging.getLogger("spectre.web")

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"

# Interactive docs/OpenAPI schema are a dev-only convenience: disabled in
# production unless SPECTRE_DEV=1 (read at import, which is when FastAPI binds them).
_DEV = os.getenv("SPECTRE_DEV", "").strip().lower() in {"1", "true", "yes", "on"}


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _startup()
    yield


app = FastAPI(
    title="SpectreMotion",
    version="0.2.0",
    docs_url="/docs" if _DEV else None,
    redoc_url="/redoc" if _DEV else None,
    openapi_url="/openapi.json" if _DEV else None,
    lifespan=_lifespan,
)

# Ensure template and static directories exist before mounting
TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
# Templates hide the sidebar account block (user chip / Admin badge / Keluar) in
# the single-user personal mode. Callable so it reflects the env at render time.
templates.env.globals["personal_mode"] = config.personal_mode
app.include_router(hookstudio.router)

_worker_thread: Optional[threading.Thread] = None


@app.exception_handler(SpectreError)
async def _spectre_error_handler(request: Request, exc: SpectreError):
    return JSONResponse(status_code=exc.http_status, content=exc.to_dict())


def _start_embedded_worker() -> None:
    global _worker_thread
    if _worker_thread is not None and _worker_thread.is_alive():
        return
    from app import worker
    log.info("Starting embedded worker in background daemon thread...")
    _worker_thread = threading.Thread(target=worker.run, args=(False,), name="spectre-worker", daemon=True)
    _worker_thread.start()


def _startup() -> None:
    config.ensure_dirs()
    migrate.ensure_schema()
    storage.init_db()
    from app import auth
    auth.bootstrap_admin_from_token()
    if not config.APP_TOKEN and auth.count_users() == 0:
        log.info("SpectreMotion running in OPEN mode (local use).")

    # Start the worker thread automatically for local runs (unless explicitly disabled)
    run_worker = os.getenv("EMBEDDED_WORKER", "1").strip().lower() in {"1", "true", "yes"}
    if run_worker:
        _start_embedded_worker()


# ---- Auth helpers ----

def _legacy_token_ok(request: Request) -> bool:
    if not config.APP_TOKEN:
        return False
    tok = request.cookies.get("app_token") or request.headers.get("X-App-Token", "")
    return hmac.compare_digest(tok.encode("utf-8"), config.APP_TOKEN.encode("utf-8"))


def current_user(request: Request):
    from app import auth
    if config.personal_mode():
        return user_placeholder()
    session_token = request.cookies.get("session") or request.headers.get("X-Session", "")
    if session_token:
        user = auth.resolve_session(session_token)
        if user is not None:
            return user
    if _legacy_token_ok(request):
        return auth.get_user(1) or user_placeholder()
    if not config.APP_TOKEN and auth.count_users() == 0:
        return None
    return _UNAUTHENTICATED


class _Unauthenticated:
    id = None
    username = None
    is_admin = False


_UNAUTHENTICATED = _Unauthenticated()


def user_placeholder():
    from app import auth
    # id=None so personal/legacy-token requests keep the unowned-resource
    # behaviour (no per-user create_job rate limit, sees every session).
    return auth.User(id=None, username="admin", is_admin=True)


def require_auth(request: Request) -> None:
    user = current_user(request)
    if user is _UNAUTHENTICATED:
        raise HTTPException(status_code=401, detail="Unauthorized")


def _ok(request: Request) -> bool:
    return current_user(request) is not _UNAUTHENTICATED


def _user_id(request: Request) -> Optional[int]:
    """Current user id, or None in personal/open/legacy-unowned mode."""
    return getattr(current_user(request), "id", None)


def _check_job_owner(request: Request, job) -> None:
    """404 if a non-owner tries to touch someone else's job (personal mode: no-op)."""
    from app import auth
    owner = getattr(job, "user_id", None)
    if owner is None and getattr(job, "source_type", None) == "clip_render":
        settings = getattr(job, "settings", None) or {}
        payload = settings.get("payload") or {}
        parent_id = payload.get("job_id") or settings.get("job_id")
        parent = storage.get_job(parent_id) if parent_id else None
        if parent is not None:
            owner = parent.user_id
    auth.require_owner(_user_id(request), owner)


def _check_clip_owner(request: Request, clip) -> None:
    """Resolve the owning job and enforce ownership for a clip."""
    job = storage.get_job(clip.job_id)
    if job is not None:
        _check_job_owner(request, job)


# In-process brute-force guard for the public auth endpoints. ponytail: per-process
# only — swap for a shared store (or the rate_limits table) if running multiple workers.
_AUTH_HITS: dict[str, list[float]] = {}
_AUTH_HITS_LOCK = threading.Lock()


def _auth_rate_limit(request: Request, action: str, *, limit: int, window_s: int) -> None:
    host = request.client.host if request.client else "unknown"
    key = f"{action}:{host}"
    now = time.time()
    cutoff = now - window_s
    with _AUTH_HITS_LOCK:
        if len(_AUTH_HITS) > 256:
            stale_keys = [k for k, ts in _AUTH_HITS.items() if not ts or ts[-1] <= cutoff]
            for k in stale_keys:
                _AUTH_HITS.pop(k, None)
        hits = [t for t in _AUTH_HITS.get(key, []) if t > cutoff]
        if len(hits) >= limit:
            _AUTH_HITS[key] = hits
            raise HTTPException(429, "Terlalu banyak percobaan. Coba lagi sebentar lagi.")
        hits.append(now)
        _AUTH_HITS[key] = hits


# ---- Pages ----

@app.get("/", response_class=HTMLResponse)
def landing(request: Request):
    if config.personal_mode():
        return RedirectResponse(url="/studio", status_code=303)
    return templates.TemplateResponse(request, "landing.html", {"request": request})


def _motion_template_context() -> dict:
    from app import presets as presets_mod
    from app.media import remotion_renderer

    ready, detail = remotion_renderer.is_remotion_available()
    return {
        "motion_presets": presets_mod.list_motion_presets(),
        "remotion_ready": ready,
        "remotion_detail": detail,
    }


@app.get("/studio", response_class=HTMLResponse)
def studio(request: Request):
    from app import auth
    if not _ok(request):
        return templates.TemplateResponse(request, "login.html", {
            "request": request,
            "users_count": auth.count_users(),
            "active_tab": "login",
            "error": None,
        })
    from app import presets as presets_mod
    user = current_user(request)
    return templates.TemplateResponse(request, "index.html", {
        "request": request,
        "presets": presets_mod.list_presets(),
        "max_clips": config.MAX_CLIPS,
        "sessions": storage.list_sessions_with_stats(limit=100, user_id=_user_id(request)),
        "channels": storage.list_channel_bookmarks(),
        "user": user,
        "users_count": auth.count_users(),
        "focus_library": False,
        **_motion_template_context(),
    })


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_detail(request: Request, job_id: str):
    from app import auth
    if not _ok(request):
        return templates.TemplateResponse(request, "login.html", {
            "request": request,
            "users_count": auth.count_users(),
            "active_tab": "login",
            "error": None,
        })
    job = storage.get_job(job_id)
    if not job:
        raise HTTPException(404, "Job tidak ditemukan")
    from app import presets as presets_mod
    user = current_user(request)
    auth.require_owner(getattr(user, "id", None), job.user_id)
    clips = storage.list_clips(job_id)
    active_template = presets_mod.active_template()
    return templates.TemplateResponse(request, "job.html", {
        "request": request,
        "job": job,
        "job_settings": job.settings or {},
        "clips": clips,
        "user": user,
        "active_template": active_template,
        "users_count": auth.count_users(),
        **_motion_template_context(),
    })


@app.get("/history", response_class=HTMLResponse)
def history_page(request: Request):
    from app import auth
    if not _ok(request):
        return templates.TemplateResponse(request, "login.html", {
            "request": request,
            "users_count": auth.count_users(),
            "active_tab": "login",
            "error": None,
        })
    sessions = storage.list_sessions_with_stats(limit=100, user_id=_user_id(request))
    from app import presets as presets_mod
    return templates.TemplateResponse(request, "index.html", {
        "request": request,
        "presets": presets_mod.list_presets(),
        "max_clips": config.MAX_CLIPS,
        "sessions": sessions,
        "channels": storage.list_channel_bookmarks(),
        "user": current_user(request),
        "users_count": auth.count_users(),
        "focus_library": True,
        **_motion_template_context(),
    })


# ---- Auth routes ----

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    from app import auth
    user = current_user(request)
    if user is not None and user is not _UNAUTHENTICATED:
        return RedirectResponse(url="/studio", status_code=303)
    active_tab = request.query_params.get("tab", "login")
    if active_tab not in ("login", "register"):
        active_tab = "login"
    users_count = auth.count_users()
    if users_count == 0:
        active_tab = "register"
    return templates.TemplateResponse(request, "login.html", {
        "request": request,
        "users_count": users_count,
        "active_tab": active_tab,
        "error": None,
    })


@app.post("/login")
def login(request: Request, username: str = Form(""), password: str = Form(""), token: str = Form("")):
    from app import auth
    _auth_rate_limit(request, "login", limit=20, window_s=300)
    users_count = auth.count_users()
    if token:
        if config.APP_TOKEN and not hmac.compare_digest(
            token.encode("utf-8"), config.APP_TOKEN.encode("utf-8")
        ):
            return templates.TemplateResponse(
                request, "login.html", {
                    "request": request,
                    "error": "Token tidak valid",
                    "users_count": users_count,
                    "active_tab": "login",
                },
                status_code=401,
            )
        resp = RedirectResponse(url="/studio", status_code=303)
        resp.set_cookie("app_token", token, httponly=True, samesite="lax")
        return resp
    user = auth.authenticate(username, password)
    if user is None:
        return templates.TemplateResponse(
            request, "login.html", {
                "request": request,
                "error": "Username atau password salah",
                "users_count": users_count,
                "active_tab": "login",
            },
            status_code=401,
        )
    session = auth.create_session(user.id, user_agent=request.headers.get("user-agent", ""))
    resp = RedirectResponse(url="/studio", status_code=303)
    resp.set_cookie("session", session, httponly=True, samesite="lax")
    return resp


@app.post("/register")
def register(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    confirm_password: str = Form(""),
):
    from app import auth
    from app.errors import ValidationError
    _auth_rate_limit(request, "register", limit=30, window_s=3600)
    users_count = auth.count_users()
    username = (username or "").strip()

    # Public self-registration is closed once an admin exists — reopen with
    # SPECTRE_ALLOW_REGISTER=1 or have a logged-in admin create the account.
    if users_count >= 1 and not config.allow_open_register():
        caller = current_user(request)
        caller_is_admin = bool(getattr(caller, "is_admin", False)) and getattr(caller, "id", None) is not None
        if not caller_is_admin:
            raise HTTPException(403, "Pendaftaran publik ditutup. Hubungi admin.")
    if not username:
        return templates.TemplateResponse(
            request, "login.html",
            {
                "request": request,
                "error": "Username tidak boleh kosong",
                "active_tab": "register",
                "users_count": users_count,
            },
            status_code=400,
        )
    if len(username) > 64:
        return templates.TemplateResponse(
            request, "login.html",
            {
                "request": request,
                "error": "Username maksimal 64 karakter",
                "active_tab": "register",
                "users_count": users_count,
            },
            status_code=400,
        )
    if len(password) < 6:
        return templates.TemplateResponse(
            request, "login.html",
            {
                "request": request,
                "error": "Password minimal 6 karakter",
                "active_tab": "register",
                "users_count": users_count,
            },
            status_code=400,
        )
    if password != confirm_password:
        return templates.TemplateResponse(
            request, "login.html",
            {
                "request": request,
                "error": "Konfirmasi password tidak cocok",
                "active_tab": "register",
                "users_count": users_count,
            },
            status_code=400,
        )

    is_first = (users_count == 0)
    try:
        user = auth.create_user(username, password, is_admin=is_first)
    except ValidationError as exc:
        return templates.TemplateResponse(
            request, "login.html",
            {
                "request": request,
                "error": str(exc),
                "active_tab": "register",
                "users_count": users_count,
            },
            status_code=400,
        )

    session = auth.create_session(user.id, user_agent=request.headers.get("user-agent", ""))
    resp = RedirectResponse(url="/studio", status_code=303)
    resp.set_cookie("session", session, httponly=True, samesite="lax")
    return resp


@app.get("/logout")
@app.post("/logout")
def logout(request: Request):
    from app import auth
    token = request.cookies.get("session")
    if token:
        auth.revoke_session(token)
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie("session")
    resp.delete_cookie("app_token")
    return resp


@app.get("/api/auth/me")
def auth_me(request: Request):
    from app import auth
    user = current_user(request)
    users_count = auth.count_users()
    if user is None:
        return {"authenticated": False, "mode": "open", "username": None, "is_admin": False, "users_count": users_count}
    if user is _UNAUTHENTICATED:
        return {"authenticated": False, "mode": "locked", "username": None, "is_admin": False, "users_count": users_count}
    return {
        "authenticated": True,
        "mode": "authenticated",
        "username": user.username,
        "is_admin": bool(user.is_admin),
        "id": user.id,
        "users_count": users_count,
    }


# ---- Job & Clip APIs ----

@app.post("/api/jobs")
async def create_job(
    request: Request,
    source_type: str = Form("file"),
    url: str = Form(""),
    campaign_id: str = Form("none"),
    preset_id: str = Form(""),
    auto_render: str = Form("false"),
    file: UploadFile | None = None,
    _: None = Depends(require_auth),
):
    from app import auth, presets as presets_mod
    user = current_user(request)
    uid = getattr(user, "id", None)
    if uid is not None:
        auth.check_rate_limit(uid, "create_job", limit=30, window_s=3600)

    # Determine template to use
    template_path = str(config.TEMPLATE_PATH)
    job_settings = {
        "auto_render": auto_render.strip().lower() in {"1", "true", "yes", "on"},
    }
    if preset_id and preset_id != "default":
        if preset_id.startswith("motion:"):
            theme_id = preset_id.split(":", 1)[1].strip().lower()
            mp = presets_mod.get_motion_preset(theme_id)
            if mp:
                job_settings["preset_id"] = f"motion:{theme_id}"
                job_settings["render_engine"] = "remotion"
                job_settings["motion"] = {
                    "theme": theme_id,
                    "mode": mp.get("default_mode", "hybrid"),
                    "auto_direct": True,
                }
        else:
            preset_data = presets_mod.get_preset(preset_id)
            if preset_data:
                job_settings["preset_id"] = preset_id

    if source_type == "url":
        if not url.strip():
            raise HTTPException(400, "URL kosong")
        from app.ingest import urls as ingest_urls
        if ingest_urls.is_gdrive_folder_url(url):
            raise HTTPException(400, "Link folder Drive tidak didukung — share file individual.")
        resolved_title = ingest_urls.fetch_video_title(url.strip())
        source_name = resolved_title or url.strip()[:100]
        details = ingest_urls.fetch_video_details(url.strip())
        author_name = details.get("author")
        if author_name:
            job_settings["channel_name"] = author_name
        job = storage.create_job(
            source_type="url", source_url=url.strip(),
            source_name=source_name, campaign_id=campaign_id,
            template_path=template_path, user_id=uid, settings=job_settings,
        )
        return JSONResponse({"job_id": job.id})

    if file is None:
        raise HTTPException(400, "File tidak ada")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in config.SUPPORTED_EXTENSIONS:
        raise HTTPException(400, f"Format {ext} tidak didukung (gunakan mp4, mov, mkv, webm)")

    job = storage.create_job(
        source_type="file", source_name=file.filename or "upload",
        campaign_id=campaign_id, template_path=template_path,
        user_id=uid, settings=job_settings,
    )
    dest = config.UPLOAD_DIR / f"{job.id}{ext}"
    with dest.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)

    if config.MAX_UPLOAD_MB and dest.stat().st_size > config.MAX_UPLOAD_MB * 1024 * 1024:
        dest.unlink(missing_ok=True)
        storage.update_job(job.id, status=storage.JOB_FAILED, error="File terlalu besar")
        raise HTTPException(413, f"File melebihi {config.MAX_UPLOAD_MB} MB")

    storage.update_job(job.id, source_path=str(dest))
    return JSONResponse({"job_id": job.id})


@app.get("/api/jobs")
def api_list_jobs(request: Request, _: None = Depends(require_auth)):
    return [_job_summary(j) for j in storage.list_jobs(limit=100, user_id=_user_id(request))]


def _poster_source(job) -> Optional[Path]:
    """Frame source for the poster: the job's video, else the first rendered clip."""
    if job.source_path and Path(job.source_path).is_file():
        return Path(job.source_path)
    for c in storage.list_clips(job.id):
        if c.output_path and Path(c.output_path).is_file():
            return Path(c.output_path)
    return None


def _poster_url(job, clips) -> Optional[str]:
    if (job.source_path and Path(job.source_path).is_file()) or any(
        c.output_path and Path(c.output_path).is_file() for c in clips
    ):
        return f"/api/jobs/{job.id}/poster"
    return storage.youtube_thumbnail_from_url(getattr(job, "source_url", None))


def _job_summary(j) -> dict:
    """Additive job card for the Workspace: clip counts + first rendered clip."""
    clips = storage.list_clips(j.id)
    rendered = [c for c in clips if c.output_path and Path(c.output_path).is_file()]
    first = rendered[0] if rendered else (clips[0] if clips else None)
    return {
        "id": j.id,
        "status": storage.normalize_status(j.status),
        "stage": j.stage,
        "progress": j.progress,
        "message": j.message,
        "error": j.error,
        "source_type": j.source_type,
        "source_name": j.source_name or j.source_url,
        "channel_name": (j.settings or {}).get("channel_name", ""),
        "campaign_id": j.campaign_id,
        "preset_id": (j.settings or {}).get("preset_id"),
        "ingest_mode": (j.settings or {}).get("ingest_mode", "download"),
        "created_at": j.created_at,
        "clip_count": len(clips),
        "rendered_count": len(rendered),
        "first_clip_id": first.id if first else None,
        "poster_url": _poster_url(j, clips),
    }


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str, request: Request, _: None = Depends(require_auth)):
    job = storage.get_job(job_id)
    if not job:
        raise HTTPException(404, "Job tidak ditemukan")
    _check_job_owner(request, job)
    clips = storage.list_clips(job_id)
    needs_download = bool(not job.source_path and job.source_url)
    render_state = _active_render_map()
    return {
        "id": job.id, "status": storage.normalize_status(job.status), "stage": job.stage,
        "progress": job.progress, "message": job.message, "error": job.error,
        "source_name": job.source_name or job.source_url,
        "preset_id": (job.settings or {}).get("preset_id"),
        "render_engine": (job.settings or {}).get("render_engine", "ffmpeg"),
        "motion": (job.settings or {}).get("motion"),
        "ingest_mode": (job.settings or {}).get("ingest_mode", "download"),
        "poster_url": _poster_url(job, clips),
        "clips": [
            {
                "id": c.id, "idx": c.idx, "start": c.start_s, "end": c.end_s,
                "start_s": c.start_s, "end_s": c.end_s,
                "score": c.viral_score, "viral_score": c.viral_score,
                "hook": c.hook, "topic": c.topic,
                "caption": c.caption, "reason": c.reason, "verdict": c.verdict,
                "verdict_msg": c.verdict_msg, "risk_flags": c.risk_flags,
                # Truth comes from the FILE on disk, not the DB flag: a clip
                # whose file disappeared must not be advertised as "ready".
                "rendered": bool(c.output_path) and Path(c.output_path).is_file(),
                "status": _clip_true_status(c),
                "output_path": c.output_path,
                "thumb_url": f"/api/clips/{c.id}/thumb",
                "style_overrides": c.style_overrides,
                "words_override": c.words_override,
                "segments": c.segments,
                "render_progress": render_state.get(c.id, (None, None))[0],
                "render_stage": render_state.get(c.id, (None, None))[1],
                "has_source": bool(job.source_path) and Path(job.source_path).is_file(),
                "needs_download": needs_download,
            }
            for c in clips
        ],
    }


_QUEUE_STATUS_LABEL = {"queued": "Antre", "leased": "Proses", "running": "Proses"}


def _iso_ts(ts: Optional[float]) -> Optional[str]:
    """Epoch seconds -> local ISO string (seconds precision), or None."""
    if not ts:
        return None
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


def _queue_item(job, parent_id: Optional[str], clip) -> dict:
    """One row of the render queue panel (see GET /api/queue)."""
    hook = (clip.hook or "").strip() if clip else ""
    if hook:
        label = hook[:60]
    else:
        label = f"Klip #{clip.idx}" if clip else "Klip"
    running = job.status in ("running", "leased")
    return {
        "job_id": job.id,
        "clip_id": clip.id if clip else None,
        "idx": clip.idx if clip else None,
        "label": label,
        "status": _QUEUE_STATUS_LABEL.get(job.status, job.status),
        "status_raw": job.status,
        "stage": job.stage or None,
        "progress": _render_pct(job),
        # The jobs table has no start column; updated_at is the closest signal
        # that a running render began. Queued rows have not started yet.
        "started_at": _iso_ts(job.updated_at if running else None),
        "parent_id": parent_id,
    }


@app.get("/api/queue")
def api_queue(request: Request, _: None = Depends(require_auth)):
    """In-flight clip render jobs (the child clip_render jobs hidden elsewhere)."""
    uid = _user_id(request)
    entries: list[tuple[tuple[int, float], dict]] = []
    running = queued = 0
    for job in storage.list_active_clip_renders():
        settings = job.settings or {}
        payload = settings.get("payload") or {}
        parent_id = payload.get("job_id") or settings.get("job_id")
        parent = storage.get_job(parent_id) if parent_id else None
        # Child render rows are enqueued without a user_id; ownership follows the
        # parent project job (legacy user_id NULL stays visible, as elsewhere).
        owner = parent.user_id if parent is not None else job.user_id
        if uid is not None and owner is not None and owner != uid:
            continue
        is_running = job.status in ("running", "leased")
        if is_running:
            running += 1
        else:
            queued += 1
        clip = storage.get_clip(payload.get("clip_id") or "")
        ts = job.updated_at if is_running else job.created_at
        entries.append(((0 if is_running else 1, ts or 0.0), _queue_item(job, parent_id, clip)))
    entries.sort(key=lambda e: e[0])
    return {
        "items": [item for _, item in entries[:20]],
        "counts": {"running": running, "queued": queued},
    }


def _clip_true_status(c) -> str:
    """Return the clip status that reflects reality (checks the file on disk)."""
    if c.output_path and Path(c.output_path).is_file():
        return "rendered"
    if c.status == "rendering":
        return "rendering"
    if c.status == "failed":
        return "failed"
    return "idle"


def _render_pct(job) -> int:
    """Job progress (stored 0..1) as an int 0..100."""
    return max(0, min(100, int(round((job.progress or 0.0) * 100))))


def _active_render_map() -> dict[str, tuple[int, Optional[str]]]:
    """clip_id -> (progress, stage) for the latest in-flight render of each clip.

    Jobs are ordered oldest-first so a later enqueue of the same clip wins.
    """
    out: dict[str, tuple[int, Optional[str]]] = {}
    for job in storage.list_active_clip_renders():
        settings = job.settings or {}
        payload = settings.get("payload") or {}
        clip_id = payload.get("clip_id") or settings.get("clip_id")
        if clip_id:
            out[clip_id] = (_render_pct(job), job.stage or None)
    return out


def _clip_render_state(clip_id: str) -> tuple[Optional[int], Optional[str]]:
    return _active_render_map().get(clip_id, (None, None))


def _clip_view(clip) -> dict:
    """Canonical clip JSON for the clip editor (GET /api/clips/{id}, PATCH)."""
    render_progress, render_stage = _clip_render_state(clip.id)
    return {
        "id": clip.id,
        "job_id": clip.job_id,
        "idx": clip.idx,
        "start_s": clip.start_s,
        "end_s": clip.end_s,
        "viral_score": clip.viral_score,
        "hook": clip.hook,
        "topic": clip.topic,
        "caption": clip.caption,
        "reason": clip.reason,
        "risk_flags": clip.risk_flags,
        "verdict": clip.verdict,
        "verdict_msg": clip.verdict_msg,
        # Truth comes from the file on disk, not the DB flag.
        "rendered": bool(clip.output_path) and Path(clip.output_path).is_file(),
        "status": _clip_true_status(clip),
        "output_path": clip.output_path or None,
        "thumb_url": f"/api/clips/{clip.id}/thumb",
        "style_overrides": clip.style_overrides,
        "words_override": clip.words_override,
        "segments": clip.segments,
        "render_progress": render_progress,
        "render_stage": render_stage,
    }


MAX_CLIP_SEGMENTS = 6
MIN_CLIP_SEGMENT_S = 1.0


def _validate_segments(value) -> list[dict]:
    """Validate a multi-segment clip spec; returns normalised {start_s,end_s} dicts."""
    if not isinstance(value, list):
        raise HTTPException(400, "segments harus list objek {start_s, end_s}")
    if len(value) > MAX_CLIP_SEGMENTS:
        raise HTTPException(400, f"segments maksimal {MAX_CLIP_SEGMENTS} segmen")
    out: list[dict] = []
    prev_end: Optional[float] = None
    for item in value:
        if not isinstance(item, dict):
            raise HTTPException(400, "setiap segmen harus objek {start_s, end_s}")
        try:
            s = float(item["start_s"])
            e = float(item["end_s"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "start_s/end_s segmen harus angka")
        if s < 0:
            raise HTTPException(400, "start_s segmen tidak boleh negatif")
        if e - s < MIN_CLIP_SEGMENT_S - 1e-9:
            raise HTTPException(400, f"setiap segmen minimal {MIN_CLIP_SEGMENT_S} detik")
        if prev_end is not None and s < prev_end - 1e-9:
            raise HTTPException(400, "segmen harus urut menaik dan tidak tumpang tindih")
        out.append({"start_s": s, "end_s": e})
        prev_end = e
    return out


_WORD_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _valid_words_override(value) -> bool:
    """Validate a `words_override` list.

    Each entry: {i:int>=0, text?:str, highlight?:bool, color?:"#RRGGBB"}.
    `text`/`highlight`/`color` are all optional individually but at least one
    must be present (an empty entry is meaningless and rejected).
    """
    if not isinstance(value, list):
        return False
    for entry in value:
        if not isinstance(entry, dict):
            return False
        idx = entry.get("i")
        if not isinstance(idx, int) or isinstance(idx, bool) or idx < 0:
            return False
        has_text = "text" in entry
        if has_text and not isinstance(entry["text"], str):
            return False
        if "highlight" in entry and not isinstance(entry["highlight"], bool):
            return False
        if "color" in entry:
            if not isinstance(entry["color"], str) or not _WORD_COLOR_RE.match(entry["color"]):
                return False
        if not (has_text or "highlight" in entry or "color" in entry):
            return False
    return True


def _validate_style_overrides(style_overrides) -> None:
    if style_overrides is None:
        return
    if not isinstance(style_overrides, dict):
        raise HTTPException(400, "style_overrides harus berupa objek JSON")
    for key in ("hook", "subtitle", "video"):
        if key in style_overrides and not isinstance(style_overrides[key], dict):
            raise HTTPException(400, f"style_overrides.{key} harus berupa objek JSON")
    layout = (style_overrides.get("video") or {}).get("layout_mode")
    if layout not in (None, "", "background", "landscape", "portrait", "split"):
        raise HTTPException(400, "style_overrides.video.layout_mode tidak valid")
    aspect = (style_overrides.get("video") or {}).get("aspect")
    if aspect is not None and aspect not in ("9:16", "4:5", "1:1"):
        raise HTTPException(400, "style_overrides.video.aspect tidak valid (9:16, 4:5, 1:1)")
    sub = style_overrides.get("subtitle") or {}
    if sub.get("words_override") is not None and not _valid_words_override(sub["words_override"]):
        raise HTTPException(400, "style_overrides.subtitle.words_override tidak valid")
    if sub.get("transition") is not None and sub["transition"] not in (
        "none", "sub_bounce", "sub_slide", "word_bounce", "word_pop", "word_slide"
    ):
        raise HTTPException(400, "style_overrides.subtitle.transition tidak valid")
    if sub.get("bounce_intensity") is not None:
        _check_num_range(sub["bounce_intensity"], 0.0, 2.0, "style_overrides.subtitle.bounce_intensity")
    # Manual subtitle placement (px) — clamped again in build_ass, but reject
    # nonsense early with a clear message.
    for key in ("margin_l", "margin_r"):
        if sub.get(key) is not None:
            _check_num_range(sub[key], 0, 1080, f"style_overrides.subtitle.{key}")
    if sub.get("alignment") is not None:
        _check_num_range(sub["alignment"], 1, 9,
                         "style_overrides.subtitle.alignment", integer=True)
    if sub.get("margin_v") is not None:
        _check_num_range(sub["margin_v"], 0, 1920, "style_overrides.subtitle.margin_v")
    _validate_hook_pos(style_overrides.get("hook") or {})
    hook_anim = (style_overrides.get("hook") or {}).get("animation")
    if hook_anim is not None and hook_anim not in ("pop", "slide_up", "slide_down", "fade", "none"):
        raise HTTPException(400, "style_overrides.hook.animation tidak valid")
    vid = style_overrides.get("video") or {}
    if vid.get("pan_x") is not None:
        try:
            float(vid["pan_x"])
        except (TypeError, ValueError):
            raise HTTPException(400, "style_overrides.video.pan_x harus angka")
    motion_preset = vid.get("motion_preset")
    if motion_preset is not None and motion_preset not in ("none", "punch_in", "ken_burns", "pulse", "drift"):
        raise HTTPException(400, "style_overrides.video.motion_preset tidak valid")
    if vid.get("motion_intensity") is not None:
        _check_num_range(vid["motion_intensity"], 0.25, 2.5, "style_overrides.video.motion_intensity")
    progress_bar = vid.get("progress_bar")
    if progress_bar is not None and progress_bar not in ("none", "top", "bottom"):
        raise HTTPException(400, "style_overrides.video.progress_bar tidak valid (none, top, bottom)")
    pb_color = vid.get("progress_bar_color")
    if pb_color is not None and (not isinstance(pb_color, str) or not _WORD_COLOR_RE.match(pb_color)):
        raise HTTPException(400, "style_overrides.video.progress_bar_color harus format #RRGGBB")
    wm = vid.get("watermark")
    if wm is not None:
        if not isinstance(wm, dict):
            raise HTTPException(400, "style_overrides.video.watermark harus berupa objek JSON")
        if wm.get("type") is not None and wm["type"] not in ("image", "text"):
            raise HTTPException(400, "style_overrides.video.watermark.type tidak valid (image, text)")
        if wm.get("text") is not None and (not isinstance(wm["text"], str) or len(wm["text"]) > 80):
            raise HTTPException(400, "style_overrides.video.watermark.text maksimal 80 karakter")
        if wm.get("font_name") is not None and (not isinstance(wm["font_name"], str) or len(wm["font_name"]) > 60):
            raise HTTPException(400, "style_overrides.video.watermark.font_name tidak valid")
        if wm.get("font_size") is not None:
            _check_num_range(wm["font_size"], 14, 160, "style_overrides.video.watermark.font_size")
        if wm.get("color") is not None and (not isinstance(wm["color"], str) or not _WORD_COLOR_RE.match(wm["color"])):
            raise HTTPException(400, "style_overrides.video.watermark.color harus format #RRGGBB")
        if wm.get("opacity") is not None:
            _check_num_range(wm["opacity"], 0.05, 1.0, "style_overrides.video.watermark.opacity")
        if wm.get("position") is not None and wm["position"] not in ("tl", "tr", "bl", "br"):
            raise HTTPException(400, "style_overrides.video.watermark.position tidak valid (tl, tr, bl, br)")
        wm_data = wm.get("image_data")
        if wm_data is not None:
            if (
                not isinstance(wm_data, str)
                or not wm_data.startswith("data:image/")
                or len(wm_data) > 8 * 1024 * 1024
            ):
                raise HTTPException(400, "style_overrides.video.watermark.image_data tidak valid")
        wm_path = wm.get("image_path")
        if wm_path is not None:
            if not isinstance(wm_path, str) or not wm_path.strip():
                raise HTTPException(400, "style_overrides.video.watermark.image_path tidak valid")
            try:
                p = Path(wm_path).resolve()
                allowed_roots = (config.DATA_DIR.resolve(), (config.REPO_ROOT / "assets").resolve())
                if (
                    p.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}
                    or not any(p.is_relative_to(root) for root in allowed_roots)
                ):
                    raise HTTPException(400, "style_overrides.video.watermark.image_path tidak valid")
            except HTTPException:
                raise
            except (OSError, ValueError):
                raise HTTPException(400, "style_overrides.video.watermark.image_path tidak valid")
    _validate_audio_overrides(style_overrides.get("audio"))
    _validate_motion_overrides(style_overrides)


def _validate_motion_overrides(style_overrides: dict) -> None:
    """Validate optional `render_engine` and `motion` (Claude Motion / Remotion) fields."""
    from app.media.remotion_renderer import (
        MOTION_BEAT_LAYOUTS,
        MOTION_BEAT_TYPES,
        MOTION_MODES,
        MOTION_SCENE_TYPES,
        MOTION_THEMES,
        SCENE_TRANSITIONS,
        SPEAKER_LAYOUTS,
    )

    engine = style_overrides.get("render_engine")
    if engine is not None and engine not in ("ffmpeg", "remotion"):
        raise HTTPException(400, "style_overrides.render_engine tidak valid (ffmpeg, remotion)")

    motion = style_overrides.get("motion")
    if motion is None:
        return
    if not isinstance(motion, dict):
        raise HTTPException(400, "style_overrides.motion harus berupa objek JSON")
    mode = motion.get("mode")
    if mode is not None and mode not in MOTION_MODES:
        raise HTTPException(400, f"style_overrides.motion.mode tidak valid ({', '.join(MOTION_MODES)})")
    theme = motion.get("theme")
    if theme is not None and theme not in MOTION_THEMES:
        raise HTTPException(400, f"style_overrides.motion.theme tidak valid ({', '.join(MOTION_THEMES)})")
    for flag in ("show_hook", "show_captions", "auto_direct"):
        if flag in motion and not isinstance(motion[flag], bool):
            raise HTTPException(400, f"style_overrides.motion.{flag} harus boolean")
    if motion.get("hook_duration_s") is not None:
        _check_num_range(motion["hook_duration_s"], 0.5, 10.0, "style_overrides.motion.hook_duration_s")
    beats = motion.get("beats")
    if beats is not None:
        if not isinstance(beats, list) or len(beats) > 12:
            raise HTTPException(400, "style_overrides.motion.beats harus array maksimal 12 item")
        for idx, beat in enumerate(beats):
            if not isinstance(beat, dict):
                raise HTTPException(400, f"style_overrides.motion.beats[{idx}] harus objek JSON")
            if beat.get("type") is not None and beat["type"] not in MOTION_BEAT_TYPES:
                raise HTTPException(400, f"style_overrides.motion.beats[{idx}].type tidak valid")
            if beat.get("layout") is not None and beat["layout"] not in MOTION_BEAT_LAYOUTS:
                raise HTTPException(400, f"style_overrides.motion.beats[{idx}].layout tidak valid")
            for tkey in ("start_s", "end_s"):
                if beat.get(tkey) is not None:
                    _check_num_range(beat[tkey], 0.0, 600.0, f"style_overrides.motion.beats[{idx}].{tkey}")
    scenes = motion.get("scenes")
    if scenes is not None:
        if not isinstance(scenes, list) or len(scenes) > 24:
            raise HTTPException(400, "style_overrides.motion.scenes harus array maksimal 24 item")
        for idx, scene in enumerate(scenes):
            if not isinstance(scene, dict):
                raise HTTPException(400, f"style_overrides.motion.scenes[{idx}] harus objek JSON")
            if scene.get("type") is not None and scene["type"] not in MOTION_SCENE_TYPES:
                raise HTTPException(400, f"style_overrides.motion.scenes[{idx}].type tidak valid")
            if scene.get("speaker_layout") is not None and scene["speaker_layout"] not in SPEAKER_LAYOUTS:
                raise HTTPException(400, f"style_overrides.motion.scenes[{idx}].speaker_layout tidak valid")
            if scene.get("transition") is not None and scene["transition"] not in SCENE_TRANSITIONS:
                raise HTTPException(400, f"style_overrides.motion.scenes[{idx}].transition tidak valid")
            for tkey in ("start_s", "end_s"):
                if scene.get(tkey) is not None:
                    _check_num_range(scene[tkey], 0.0, 600.0, f"style_overrides.motion.scenes[{idx}].{tkey}")


# hook.x / hook.y accept either a px number or a small arithmetic expression
# (safe_eval only allows +-*/().,% over the names w/h/text_w/text_h). Reject
# anything else so `__import__`-style payloads never reach the overlay renderer.
_HOOK_EXPR_RE = re.compile(r"^[A-Za-z0-9 +\-*/().,%_]+$")
_HOOK_NAME_RE = re.compile(r"[A-Za-z_]+")
_HOOK_ALLOWED_NAMES = frozenset({"w", "h", "text_w", "text_h"})


def _check_num_range(value, lo, hi, label, *, integer: bool = False) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HTTPException(400, f"{label} harus angka")
    if integer and not isinstance(value, int):
        raise HTTPException(400, f"{label} harus angka bulat")
    if value < lo or value > hi:
        raise HTTPException(400, f"{label} harus antara {lo} dan {hi}")


def _valid_hook_expr(expr: str) -> bool:
    if len(expr) > 60 or not _HOOK_EXPR_RE.match(expr):
        return False
    return all(name in _HOOK_ALLOWED_NAMES for name in _HOOK_NAME_RE.findall(expr))


def _validate_hook_pos(hook: dict) -> None:
    for key in ("x", "y"):
        v = hook.get(key)
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            raise HTTPException(400, f"style_overrides.hook.{key} harus angka atau ekspresi string")
        if isinstance(v, str) and not _valid_hook_expr(v):
            raise HTTPException(400, f"style_overrides.hook.{key} ekspresi tidak valid")


def _validate_audio_overrides(audio) -> None:
    """Validate the optional `audio` (BGM) section of style_overrides."""
    if audio is None:
        return
    if not isinstance(audio, dict):
        raise HTTPException(400, "style_overrides.audio harus berupa objek JSON")
    track = audio.get("bgm_track")
    if track is not None:
        if not isinstance(track, str) or not track.strip():
            raise HTTPException(400, "style_overrides.audio.bgm_track harus string atau null")
        from app.media import renderer
        if renderer.resolve_bgm_track(track) is None:
            raise HTTPException(400, f"Track BGM tidak ditemukan: {track}")
    vol = audio.get("bgm_volume")
    if vol is not None:
        if isinstance(vol, bool):
            raise HTTPException(400, "style_overrides.audio.bgm_volume harus angka")
        try:
            fv = float(vol)
        except (TypeError, ValueError):
            raise HTTPException(400, "style_overrides.audio.bgm_volume harus angka")
        if fv < 0 or fv > 1:
            raise HTTPException(400, "style_overrides.audio.bgm_volume harus antara 0 dan 1")
    duck = audio.get("bgm_duck")
    if duck is not None and not isinstance(duck, bool):
        raise HTTPException(400, "style_overrides.audio.bgm_duck harus boolean")


@app.get("/api/clips/{clip_id}")
def api_get_clip(clip_id: str, request: Request, _: None = Depends(require_auth)):
    """Full editable state of one clip, for the style editor."""
    clip = storage.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Klip tidak ditemukan")
    _check_clip_owner(request, clip)
    return _clip_view(clip)


@app.patch("/api/clips/{clip_id}")
async def api_patch_clip(clip_id: str, request: Request, _: None = Depends(require_auth)):
    """Edit a clip: times, caption, style, and per-word overrides."""
    clip = storage.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Klip tidak ditemukan")
    _check_clip_owner(request, clip)

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Body JSON tidak valid")
    if not isinstance(body, dict):
        raise HTTPException(400, "Body harus objek JSON")

    fields: dict = {}
    times_changed = False

    new_start = clip.start_s
    new_end = clip.end_s
    if "start_s" in body:
        try:
            new_start = float(body["start_s"])
        except (TypeError, ValueError):
            raise HTTPException(400, "start_s harus angka")
        times_changed = True
    if "end_s" in body:
        try:
            new_end = float(body["end_s"])
        except (TypeError, ValueError):
            raise HTTPException(400, "end_s harus angka")
        times_changed = True

    # Multi-segment spec: list of ordered, non-overlapping ranges (or null to
    # fall back to a single [start_s, end_s]). start_s/end_s become min/max.
    segments_in_body = "segments" in body
    segments_cleared = segments_in_body and (
        body["segments"] is None
        or (isinstance(body["segments"], list) and len(body["segments"]) == 0)
    )
    if segments_in_body and not segments_cleared:
        norm = _validate_segments(body["segments"])
        new_start = min(s["start_s"] for s in norm)
        new_end = max(s["end_s"] for s in norm)
        times_changed = True
        fields["segments"] = norm

    if times_changed:
        if new_start < 0:
            raise HTTPException(400, "start_s tidak boleh negatif")
        if new_start >= new_end:
            raise HTTPException(400, "start_s harus lebih kecil dari end_s")
        job = storage.get_job(clip.job_id)
        if job and job.source_path and Path(job.source_path).is_file():
            try:
                from app.media import renderer
                duration = float(renderer.probe_video(Path(job.source_path)).duration)
            except Exception as exc:  # noqa: BLE001 — skip duration check if ffprobe fails
                log.warning("Probe durasi untuk PATCH gagal, cek durasi dilewati: %s", exc)
                duration = 0.0
            if duration > 0 and new_end > duration + 1e-6:
                raise HTTPException(400, "end_s melebihi durasi video sumber")
        fields["start_s"] = new_start
        fields["end_s"] = new_end
        # Old render and preview caches are stale: invalidate them.
        fields["rendered"] = False
        fields["output_path"] = ""
        storage.invalidate_clip_preview_caches(clip.id)

    if segments_cleared:
        # Back to a single range; the stored [start_s, end_s] stays as-is.
        fields["segments"] = None
        fields["rendered"] = False
        fields["output_path"] = ""
        storage.invalidate_clip_preview_caches(clip.id)

    if "caption" in body:
        fields["caption"] = str(body["caption"])

    if "style_overrides" in body:
        style = body["style_overrides"]
        _validate_style_overrides(style)
        if style is not None and not isinstance(style, dict):
            raise HTTPException(400, "style_overrides harus objek atau null")
        fields["style_overrides"] = style

    if "words_override" in body:
        words = body["words_override"]
        if words is not None and not _valid_words_override(words):
            raise HTTPException(400, "words_override harus list {i:int, text:str}")
        fields["words_override"] = words

    if fields:
        storage.update_clip(clip.id, **fields)
    return _clip_view(storage.get_clip(clip.id))


@app.get("/api/jobs/{job_id}/poster")
def api_job_poster(job_id: str, request: Request, t: float = 1.0, _: None = Depends(require_auth)):
    """Cached JPEG poster: one frame at `t` from the job's video (or first clip)."""
    job = storage.get_job(job_id)
    if not job:
        raise HTTPException(404, "Job tidak ditemukan")
    _check_job_owner(request, job)

    source = _poster_source(job)
    if source is None:
        raise HTTPException(404, "Video sumber tidak ditemukan")

    t_clamped = max(0.0, float(t))
    if t_clamped == 1.0:
        cache = config.DATA_DIR / "posters" / f"{job_id}.jpg"
    else:
        cache = config.DATA_DIR / "posters" / f"{job_id}_t{t_clamped:.3f}.jpg"
    headers = {"Cache-Control": "public, max-age=3600"}
    if cache.is_file():
        return FileResponse(str(cache), media_type="image/jpeg", headers=headers)

    cache.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{max(0.0, t):.3f}", "-i", str(source),
        "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "3", str(cache),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (subprocess.SubprocessError, OSError) as exc:
        log.warning("Poster ffmpeg gagal: %s", exc)
        raise HTTPException(404, "Gagal membuat poster")
    if proc.returncode != 0 or not cache.is_file() or cache.stat().st_size == 0:
        cache.unlink(missing_ok=True)
        raise HTTPException(404, "Gagal membuat poster")
    return FileResponse(str(cache), media_type="image/jpeg", headers=headers)


@app.get("/api/clips/{clip_id}/thumb")
def clip_thumb(clip_id: str, request: Request, _: None = Depends(require_auth)):
    """Cached 480px JPEG of the frame at the centre of the clip (raw source)."""
    clip = storage.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Klip tidak ditemukan")
    _check_clip_owner(request, clip)

    job = storage.get_job(clip.job_id)
    if not job or not job.source_path or not Path(job.source_path).is_file():
        raise HTTPException(404, "Video sumber tidak ditemukan")

    headers = {"Cache-Control": "public, max-age=3600"}
    cache = config.DATA_DIR / "thumbs" / f"{clip.id}.jpg"
    if cache.is_file():
        return FileResponse(str(cache), media_type="image/jpeg", headers=headers)

    if clip.segments:
        # Frame from the middle segment (first when there is only one).
        mid = clip.segments[len(clip.segments) // 2]
        midpoint = (float(mid["start_s"]) + float(mid["end_s"])) / 2.0
    else:
        midpoint = (float(clip.start_s) + float(clip.end_s)) / 2.0
    cache.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{max(0.0, midpoint):.3f}", "-i", str(job.source_path),
        "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "3", str(cache),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (subprocess.SubprocessError, OSError) as exc:
        log.warning("Thumb ffmpeg gagal: %s", exc)
        raise HTTPException(404, "Gagal membuat thumbnail")
    if proc.returncode != 0 or not cache.is_file() or cache.stat().st_size == 0:
        cache.unlink(missing_ok=True)
        raise HTTPException(404, "Gagal membuat thumbnail")
    return FileResponse(str(cache), media_type="image/jpeg", headers=headers)


@app.get("/api/jobs/{job_id}/export.zip")
def api_export_zip(job_id: str, request: Request, _: None = Depends(require_auth)):
    """ZIP of every rendered clip (clip{N}.mp4) plus a captions.txt block file."""
    job = storage.get_job(job_id)
    if not job:
        raise HTTPException(404, "Job tidak ditemukan")
    _check_job_owner(request, job)

    clips = [c for c in storage.list_clips(job_id)
             if c.output_path and Path(c.output_path).is_file()]
    if not clips:
        raise HTTPException(404, "Belum ada klip yang dirender")

    fd, tmp_name = tempfile.mkstemp(suffix=".zip", prefix=f"export_{job_id}_")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp_name, "w", zipfile.ZIP_DEFLATED) as zf:
            for c in clips:
                zf.write(c.output_path, arcname=f"clip{c.idx + 1}.mp4")
            lines = []
            for c in clips:
                lines.append(f"Klip {c.idx + 1}: {c.hook or c.topic or 'Klip ' + str(c.idx + 1)}")
                if c.caption:
                    lines.append(c.caption)
                lines.append("")
            zf.writestr("captions.txt", "\n".join(lines).rstrip() + "\n")
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return FileResponse(
        tmp_name,
        media_type="application/zip",
        filename=f"{job_id}.zip",
        background=BackgroundTask(lambda p=tmp_name: Path(p).unlink(missing_ok=True)),
    )


@app.get("/api/history")
def api_history(request: Request, _: None = Depends(require_auth)):
    """Return all historical video sessions with statistics (owned by caller)."""
    return storage.list_sessions_with_stats(limit=100, user_id=_user_id(request))


@app.post("/api/jobs/purge-failed")
def api_purge_failed(request: Request, _: None = Depends(require_auth)):
    """Explicitly purge failed/canceled sessions (no longer done automatically)."""
    return {"ok": True, "purged": storage.purge_dead_sessions(user_id=_user_id(request))}


@app.post("/api/jobs/{job_id}/delete")
@app.delete("/api/jobs/{job_id}")
def api_delete_job(job_id: str, request: Request, _: None = Depends(require_auth)):
    """Permanently delete a session, all its rendered clips, source video, and DB rows."""
    job = storage.get_job(job_id)
    if not job:
        raise HTTPException(404, "Sesi tidak ditemukan")
    _check_job_owner(request, job)
    res = storage.delete_job_and_assets(job_id)
    return res


@app.post("/api/jobs/batch-delete")
async def api_batch_delete_jobs(request: Request, _: None = Depends(require_auth)):
    """Permanently delete multiple video sessions and all their files to free disk space."""
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    job_ids = payload.get("job_ids", [])
    if not isinstance(job_ids, list) or not job_ids:
        raise HTTPException(400, "Daftar job_ids tidak boleh kosong")
    uid = _user_id(request)
    valid_ids: list[str] = []
    for jid in job_ids:
        if not isinstance(jid, str) or not storage._SAFE_ID_RE.match(jid):
            raise HTTPException(400, "ID tidak valid")
        job = storage.get_job(jid)
        if job is not None:
            _check_job_owner(request, job)
            valid_ids.append(jid)
        elif uid is None:
            valid_ids.append(jid)
    return storage.delete_jobs_batch(valid_ids)


@app.post("/api/clips/batch-delete")
async def api_batch_delete_clips(request: Request, _: None = Depends(require_auth)):
    """Permanently delete multiple clips from a session."""
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    clip_ids = payload.get("clip_ids", [])
    if not isinstance(clip_ids, list) or not clip_ids:
        raise HTTPException(400, "Daftar clip_ids tidak boleh kosong")
    uid = _user_id(request)
    valid_ids: list[str] = []
    for cid in clip_ids:
        if not isinstance(cid, str) or not storage._SAFE_ID_RE.match(cid):
            raise HTTPException(400, "ID tidak valid")
        clip = storage.get_clip(cid)
        if clip is not None:
            _check_clip_owner(request, clip)
            valid_ids.append(cid)
        elif uid is None:
            valid_ids.append(cid)
    return storage.delete_clips_batch(valid_ids)


@app.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: str, request: Request, _: None = Depends(require_auth)):
    from app import cancel as cancel_mod
    job = storage.get_job(job_id)
    if not job:
        raise HTTPException(404, "Sesi tidak ditemukan")
    _check_job_owner(request, job)
    queue = registry.get_queue()
    active_children = storage.list_active_clip_renders()
    queue.cancel(job_id)
    cancel_mod.cancel_key(job_id)
    storage.update_job(job_id, status=storage.JOB_CANCELED, stage="canceled", message="Dibatalkan pengguna")
    for child in active_children:
        c_settings = child.settings or {}
        c_payload = c_settings.get("payload") or {}
        c_parent = c_payload.get("job_id") or c_settings.get("job_id")
        if c_parent == job_id or child.id == job_id:
            queue.cancel(child.id)
            cancel_mod.cancel_key(child.id)
            storage.update_job(child.id, status=storage.JOB_CANCELED, stage="canceled", message="Dibatalkan pengguna")
            c_clip_id = c_payload.get("clip_id") or c_settings.get("clip_id")
            if c_clip_id:
                c_obj = storage.get_clip(c_clip_id)
                if c_obj and c_obj.status == "rendering":
                    storage.update_clip(c_clip_id, status="rendered" if c_obj.rendered else "candidate")
    if job.source_type == "clip_render":
        j_settings = job.settings or {}
        j_payload = j_settings.get("payload") or {}
        j_clip_id = j_payload.get("clip_id") or j_settings.get("clip_id")
        if j_clip_id:
            c_obj = storage.get_clip(j_clip_id)
            if c_obj and c_obj.status == "rendering":
                storage.update_clip(j_clip_id, status="rendered" if c_obj.rendered else "candidate")
    events = registry.get_events()
    events.publish(job_id, {"type": "job.canceled", "job_id": job_id})
    events.publish(job_id, {"type": "stage", "stage": "canceled", "progress": 0.0, "message": "Dibatalkan pengguna"})
    return {"ok": True}


@app.post("/api/jobs/{job_id}/retry")
def api_retry_job(job_id: str, request: Request, _: None = Depends(require_auth)):
    """Retry a failed or canceled session, resetting it to queued."""
    from app import cancel as cancel_mod
    job = storage.get_job(job_id)
    if not job:
        raise HTTPException(404, "Sesi tidak ditemukan")
    _check_job_owner(request, job)
    if job.status not in (storage.JOB_FAILED, storage.JOB_CANCELED, "error"):
        raise HTTPException(400, "Hanya sesi yang gagal atau dibatalkan yang dapat dicoba lagi")

    cancel_mod.clear(job_id)

    new_source_name = job.source_name
    from app.ingest import urls as ingest_urls
    if job.source_url:
        resolved = ingest_urls.fetch_video_title(job.source_url)
        if resolved and (not new_source_name or new_source_name == job.source_url or new_source_name.startswith("http")):
            new_source_name = resolved
        details = ingest_urls.fetch_video_details(job.source_url)
        author = details.get("author")
        if author and not (job.settings or {}).get("channel_name"):
            new_settings = dict(job.settings or {})
            new_settings["channel_name"] = author
            storage.update_job(job_id, settings=new_settings)

    storage.retry_job(job_id, source_name=new_source_name)
    events = registry.get_events()
    events.publish(job_id, {"type": "stage", "stage": "queued", "progress": 0.0, "message": "Menunggu giliran..."})
    return {"ok": True, "job_id": job_id, "status": "queued", "source_name": new_source_name}


# ---- Clip Streaming & Download ----

@app.get("/api/clips/{clip_id}/stream")
def stream_clip(clip_id: str, request: Request, v: str = "", _: None = Depends(require_auth)):
    """Stream clip inline for in-browser video player preview.

    `v` is an optional cache-busting token (e.g. the file mtime) — ignored
    functionally, but a different URL forces the browser to refetch.
    """
    clip = storage.get_clip(clip_id)
    if not clip or not clip.output_path or not Path(clip.output_path).is_file():
        raise HTTPException(404, "Klip belum siap atau belum dirender")
    _check_clip_owner(request, clip)
    return FileResponse(clip.output_path, media_type="video/mp4",
                        headers={"Content-Disposition": f"inline; filename={Path(clip.output_path).name}"})


@app.get("/api/clips/{clip_id}/download")
def download_clip(clip_id: str, request: Request, _: None = Depends(require_auth)):
    """Download clip as an attachment."""
    clip = storage.get_clip(clip_id)
    if not clip or not clip.output_path or not Path(clip.output_path).is_file():
        raise HTTPException(404, "Klip belum siap atau belum dirender")
    _check_clip_owner(request, clip)
    return FileResponse(clip.output_path, media_type="video/mp4",
                        filename=Path(clip.output_path).name)


def _preview_cmd(source: Path, out: Path, start: float, duration: float,
                 *, aspect: Optional[str] = None, raw: bool = False) -> list[str]:
    """ffmpeg command that cuts a low-res RAW segment (no subtitles/hook burned).

    `raw=True` reframes the frame to the clip's aspect so the editor preview is
    WYSIWYG; without it the source aspect is preserved at 480px height.
    """
    vf = "scale=-2:480"
    if raw:
        from app.media import renderer
        tw, th = renderer.resolve_canvas(aspect)
        pw = 540
        ph = max(2, int(round(pw * th / tw)))
        ph -= ph % 2  # yuv420p needs even dimensions
        vf = (f"scale={pw}:{ph}:force_original_aspect_ratio=increase,"
              f"crop={pw}:{ph},setsar=1")
    return [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(source),
        "-vf", vf,
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
        "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
        "-f", "mp4", str(out),
    ]


def _preview_window(start_s: float, end_s: float, duration: float,
                    pad: float = 5.0) -> tuple[float, float]:
    """Window [start-5, end+5] clamped to [0, duration]; returns (start, length)."""
    start = max(0.0, start_s - pad)
    end = end_s + pad
    if duration and duration > 0:
        end = min(duration, end)
    return start, max(0.3, end - start)


def _build_multi_preview(source: Path, out: Path, clip, offset: float,
                         duration: float, pad: float,
                         *, aspect: Optional[str] = None, raw: bool = False) -> None:
    """Cut each clip segment (padded) and concat them into one WYSIWYG preview."""
    import subprocess
    cache_dir = out.parent
    parts: list[Path] = []
    listfile = cache_dir / f"{out.stem}_concat.txt"
    try:
        for i, seg in enumerate(clip.segments):
            st = max(0.0, float(seg["start_s"]) - offset - pad)
            en = float(seg["end_s"]) - offset + pad
            if duration and duration > 0:
                en = min(duration, en)
            dur = max(0.3, en - st)
            part = cache_dir / f"{out.stem}_seg{i}.mp4"
            proc = subprocess.run(
                _preview_cmd(source, part, st, dur,
                             **({"aspect": aspect, "raw": True} if raw else {})),
                capture_output=True, text=True, timeout=180)
            if proc.returncode != 0 or not part.is_file() or part.stat().st_size == 0:
                raise HTTPException(500, f"Gagal membuat preview segmen: {proc.stderr.strip()[-200:]}")
            parts.append(part)
        listfile.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in parts), encoding="utf-8")
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
               "-f", "concat", "-safe", "0", "-i", str(listfile),
               "-c", "copy", "-movflags", "+faststart", "-f", "mp4", str(out)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
            raise HTTPException(500, f"Gagal menggabungkan preview: {proc.stderr.strip()[-200:]}")
    finally:
        for p in parts:
            p.unlink(missing_ok=True)
        listfile.unlink(missing_ok=True)
        if not out.is_file():
            out.unlink(missing_ok=True)


@app.get("/api/clips/{clip_id}/preview")
def preview_clip(clip_id: str, request: Request, pad: float = 5.0,
                 raw: int = 0, _: None = Depends(require_auth)):
    """Preview the RAW source segment (never the burned render) for the editor.

    Cuts [start-pad, end+pad] from the job's SOURCE video, clamped to the video
    duration. `pad` is optional (default 5s, clamped 0..30). Cached on disk so
    repeat views are instant. Using the raw source — even after a clip is
    rendered — is what fixes the re-edit bug (double subtitles/hook from
    previewing an already-burned output).
    """
    clip = storage.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Klip tidak ditemukan")
    _check_clip_owner(request, clip)

    try:
        source = clipsource.ensure_clip_source(clip)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    offset = clipsource.clip_time_offset(clip)

    pad = max(0.0, min(30.0, float(pad)))
    try:
        from app.media import renderer
        duration = float(renderer.probe_video(source).duration)
    except Exception as exc:  # noqa: BLE001 — still try to cut without clamp
        log.warning("Probe durasi preview gagal: %s", exc)
        duration = 0.0

    cache_dir = config.DATA_DIR / "previews"
    cache_dir.mkdir(parents=True, exist_ok=True)
    # WYSIWYG aspect only applies when explicitly requested; the default preview
    # keeps the source aspect (unchanged behaviour).
    clip_aspect = (((clip.style_overrides or {}).get("video") or {})
                   .get("aspect") or "9:16")
    # Keep the legacy name for the default pad; other pads get their own cache.
    suffix = "" if pad == 5.0 else f"_p{pad:g}"
    if raw:
        suffix += "_raw" + str(clip_aspect).replace(":", "x")
    out = cache_dir / f"{clip.id}{suffix}.mp4"

    if not out.is_file():
        import subprocess
        if clip.segments:
            _build_multi_preview(source, out, clip, offset, duration, pad,
                                 aspect=clip_aspect, raw=bool(raw))
        else:
            start, dur = _preview_window(float(clip.start_s) - offset,
                                         float(clip.end_s) - offset, duration, pad=pad)
            cmd = _preview_cmd(source, out, start, dur,
                               **({"aspect": clip_aspect, "raw": True} if raw else {}))
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
                out.unlink(missing_ok=True)
                raise HTTPException(500, f"Gagal membuat preview: {proc.stderr.strip()[-200:]}")

    return FileResponse(str(out), media_type="video/mp4",
                        headers={"Content-Disposition": "inline"})


@app.post("/api/clips/{clip_id}/ensure-source")
def api_ensure_source(clip_id: str, request: Request, _: None = Depends(require_auth)):
    """Make sure the clip's media (full source or a downloaded segment) is ready."""
    clip = storage.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Klip tidak ditemukan")
    _check_clip_owner(request, clip)
    cached = clipsource.clip_source_path(clip) is not None
    started = time.time()
    try:
        clipsource.ensure_clip_source(clip)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {
        "ready": True,
        "offset": clipsource.clip_time_offset(clip),
        "cached": cached,
        "ms": int((time.time() - started) * 1000),
    }


@app.post("/api/clips/{clip_id}/trim-silence")
def api_trim_silence(clip_id: str, request: Request, _: None = Depends(require_auth)):
    """Trim leading/trailing silence from a clip window.

    Analyses [start-2, end+2] of the clip's source with ffmpeg silencedetect,
    then moves start_s/end_s inward to the first/last voiced instant (keeping a
    small margin). Never extends the clip, never cuts the middle, and never
    drops below the minimum duration; a failed/no-op detection returns
    applied=False with a reason (HTTP 200).
    """
    clip = storage.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Klip tidak ditemukan")
    _check_clip_owner(request, clip)

    from app.media import renderer
    orig_start, orig_end = float(clip.start_s), float(clip.end_s)

    def _resp(applied: bool, start_s: float, end_s: float, reason: str = "") -> dict:
        out = {
            "applied": applied,
            "start_s": round(float(start_s), 3),
            "end_s": round(float(end_s), 3),
            "trimmed_s": round((float(start_s) - orig_start) + (orig_end - float(end_s)), 3),
        }
        if reason:
            out["reason"] = reason
        return out

    try:
        source = clipsource.ensure_clip_source(clip)
    except ValueError:
        return _resp(False, orig_start, orig_end, "source_missing")
    offset = clipsource.clip_time_offset(clip)

    file_start = orig_start - offset
    file_end = orig_end - offset
    window_start = max(0.0, file_start - 2.0)
    window_end = file_end + 2.0

    try:
        spans = renderer.detect_silence(
            Path(source), window_start, window_end,
            noise=config.TRIM_SILENCE_NOISE, min_d=config.TRIM_SILENCE_MIN_D,
        )
    except Exception as exc:  # noqa: BLE001 — best-effort, never a 500
        log.warning("trim-silence deteksi gagal: %s", exc)
        return _resp(False, orig_start, orig_end, "detect_failed")

    new_start, new_end, applied, reason = renderer.compute_silence_trim(
        file_start, file_end, spans,
        margin=config.TRIM_SILENCE_MARGIN_S,
        min_duration=config.TRIM_SILENCE_MIN_DURATION_S,
    )
    if not applied:
        return _resp(False, orig_start, orig_end, reason)

    new_start_s = new_start + offset
    new_end_s = new_end + offset
    # Times changed -> any existing render and preview caches are stale.
    storage.update_clip(clip.id, start_s=new_start_s, end_s=new_end_s,
                        rendered=False, output_path="")
    storage.invalidate_clip_preview_caches(clip.id)
    return _resp(True, new_start_s, new_end_s)


@app.get("/api/clips/{clip_id}/transcript")
def clip_transcript(clip_id: str, request: Request, _: None = Depends(require_auth)):
    """Return word-level subtitle data for a clip, rebased to clip time.

    Powers the REAL-TIME browser preview in the style editor (like 2short.ai):
    the frontend overlays these words on the video and restyles them instantly
    with CSS — no render needed just to see a font/color change.
    """
    clip = storage.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Klip tidak ditemukan")
    _check_clip_owner(request, clip)
    try:
        source = clipsource.ensure_clip_source(clip)
    except ValueError:
        return {"words": [], "reason": "source_missing"}
    offset = clipsource.clip_time_offset(clip)

    try:
        from app.media import transcriber
        work = config.WORK_DIR / f"tran_{clip.id}"
        work.mkdir(parents=True, exist_ok=True)
        import shutil
        try:
            tr = transcriber.transcribe(Path(source), work)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("Transcript untuk preview gagal: %s", exc)
        return {"words": [], "reason": "transcribe_failed"}

    from app.media import renderer
    if clip.segments:
        ranges = [{"start_s": float(s["start_s"]) - offset,
                   "end_s": float(s["end_s"]) - offset} for s in clip.segments]
    else:
        ranges = [{"start_s": float(clip.start_s) - offset,
                   "end_s": float(clip.end_s) - offset}]
    # Rebase to the joined timeline (same helper the renderer uses) so word
    # indices stay consistent with what words_override.i targets at render time.
    rebased = renderer.rebase_segments(tr.segments, ranges)
    words_out = []
    for seg in rebased:
        if seg.words:
            for w in seg.words:
                words_out.append({"start": round(w.start, 3), "end": round(w.end, 3),
                                  "text": w.text})
        elif seg.text and seg.text.strip():
            words_out.append({"start": round(seg.start, 3), "end": round(seg.end, 3),
                              "text": seg.text.strip()})
    total = sum(r["end_s"] - r["start_s"] for r in ranges)
    return {"words": words_out, "language": tr.language,
            "duration": round(total, 3), "reason": "ok"}


@app.get("/api/clips/{clip_id}/facetrack")
def clip_facetrack(clip_id: str, request: Request, _: None = Depends(require_auth)):
    """Return face-tracking keyframes for real-time CSS preview in the style editor."""
    clip = storage.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Klip tidak ditemukan")
    _check_clip_owner(request, clip)
    if clip.segments:
        # Multi-segment clips are joined from disjoint ranges; face tracking is
        # disabled here and in the renderer (returns empty / found:false).
        return {"found": False, "keyframes": []}
    try:
        source = clipsource.ensure_clip_source(clip)
    except ValueError:
        return {"found": False, "keyframes": []}
    offset = clipsource.clip_time_offset(clip)

    cache_file = config.DATA_DIR / "facetracks" / f"{clip.id}.json"
    if cache_file.is_file():
        try:
            return json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    try:
        from app.media import facetrack
        work = config.WORK_DIR / f"ft_prev_{clip.id}"
        work.mkdir(parents=True, exist_ok=True)
        try:
            ft = facetrack.track_faces(Path(source), float(clip.start_s) - offset,
                                       float(clip.end_s) - offset, work)
            res = {"found": ft.found_any, "keyframes": [[round(t, 3), round(x, 4)] for t, x in ft.keyframes]}
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(res), encoding="utf-8")
            return res
        finally:
            shutil.rmtree(work, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("Face tracking preview gagal: %s", exc)
        return {"found": False, "keyframes": []}


@app.post("/api/clips/{clip_id}/render")
async def api_render_clip(clip_id: str, request: Request, _: None = Depends(require_auth)):
    """Enqueue a render job for an individual clip with optional custom styling."""
    clip = storage.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Klip tidak ditemukan")
    _check_clip_owner(request, clip)
    # Pre-warm the clip's media when possible (fast-scan segments); when nothing
    # is available yet the render job reports the clear failure instead.
    try:
        clipsource.ensure_clip_source(clip)
    except ValueError:
        pass

    # Read optional JSON body for custom style overrides from the 2short.ai editor
    style_overrides = {}
    force = False
    try:
        body = await request.json()
        if isinstance(body, dict):
            style_overrides = body.get("style_overrides", {})
            force = bool(body.get("force", False))
    except Exception:
        pass

    _validate_style_overrides(style_overrides)

    if not force and not style_overrides and clip.rendered and clip.output_path and Path(clip.output_path).is_file():
        return {"ok": True, "already": True}

    # Persist the style so reopening the editor restores the last settings.
    if style_overrides:
        storage.update_clip(clip.id, style_overrides=style_overrides)
    storage.update_clip(clip.id, status="rendering")
    queue = registry.get_queue()
    import time
    dedupe = f"render:{clip.id}:{time.time()}" if (force or style_overrides) else f"render:{clip.id}"
    jid = queue.enqueue("render_clip", {
        "source_type": "clip_render",
        "clip_id": clip.id,
        "job_id": clip.job_id,
        "style_overrides": style_overrides,
    }, dedupe_key=dedupe)
    return {"ok": True, "job_id": jid}


@app.post("/api/clips/batch-apply-style")
async def api_batch_apply_style(request: Request, _: None = Depends(require_auth)):
    """Deep-merge a shared style into many clips' saved overrides (state only,
    no render enqueued — the user renders afterwards via batch-render)."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Body JSON tidak valid")
    if not isinstance(body, dict):
        raise HTTPException(400, "Body harus objek JSON")
    clip_ids = body.get("clip_ids")
    if not isinstance(clip_ids, list) or not clip_ids:
        raise HTTPException(400, "Daftar clip_ids tidak boleh kosong")
    style_overrides = body.get("style_overrides")
    if not isinstance(style_overrides, dict):
        raise HTTPException(400, "style_overrides wajib berupa objek JSON")
    _validate_style_overrides(style_overrides)

    from app import presets as presets_mod
    updated: list[str] = []
    skipped: list[str] = []
    for cid in clip_ids:
        clip = storage.get_clip(cid)
        if clip is None:
            skipped.append(cid)
            continue
        _check_clip_owner(request, clip)
        merged = presets_mod.deep_merge(clip.style_overrides or {}, style_overrides)
        storage.update_clip(cid, style_overrides=merged)
        updated.append(cid)
    return {"updated": updated, "skipped": skipped}


@app.post("/api/clips/batch-render")
async def api_batch_render(request: Request, _: None = Depends(require_auth)):
    """Enqueue renders for many clips at once, with optional shared style."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        raise HTTPException(400, "Body harus objek JSON")
    clip_ids = body.get("clip_ids")
    if not isinstance(clip_ids, list) or not clip_ids:
        raise HTTPException(400, "Daftar clip_ids tidak boleh kosong")
    style_overrides = body.get("style_overrides")
    brand_kit_id = body.get("brand_kit_id")
    if brand_kit_id:
        kit = storage.get_brand_kit(str(brand_kit_id))
        if kit is None:
            raise HTTPException(404, "Brand kit tidak ditemukan")
        from app import presets as presets_mod
        style_overrides = presets_mod.deep_merge(
            kit.get("style_overrides") or {},
            style_overrides if isinstance(style_overrides, dict) else {},
        )
    _validate_style_overrides(style_overrides)
    force = bool(body.get("force", False))

    queue = registry.get_queue()
    queued: list[str] = []
    skipped: list[str] = []
    for cid in clip_ids:
        clip = storage.get_clip(cid)
        if clip is None:
            skipped.append(cid)
            continue
        parent = storage.get_job(clip.job_id)
        if parent is None:
            skipped.append(cid)
            continue
        _check_clip_owner(request, clip)
        try:
            clipsource.ensure_clip_source(clip)
        except ValueError:
            pass
        if (not force and clip.rendered and clip.output_path
                and Path(clip.output_path).is_file()):
            skipped.append(cid)
            continue
        if style_overrides:
            storage.update_clip(cid, style_overrides=style_overrides)
        storage.update_clip(cid, status="rendering")
        dedupe = f"render:{cid}:{time.time()}" if (force or style_overrides) else f"render:{cid}"
        queue.enqueue("render_clip", {
            "source_type": "clip_render",
            "clip_id": cid,
            "job_id": clip.job_id,
            "style_overrides": style_overrides or {},
        }, dedupe_key=dedupe)
        queued.append(cid)
    return {"queued": queued, "skipped": skipped}


@app.post("/api/jobs/{job_id}/render-all")
def api_render_all(job_id: str, request: Request, _: None = Depends(require_auth)):
    job = storage.get_job(job_id)
    if not job:
        raise HTTPException(404, "Job tidak ditemukan")
    _check_job_owner(request, job)
    queue = registry.get_queue()
    enqueued = []
    for clip in storage.list_clips(job_id):
        if not clip.rendered and clip.status != "rejected":
            storage.update_clip(clip.id, status="rendering")
            enqueued.append(queue.enqueue("render_clip", {
                "source_type": "clip_render", "clip_id": clip.id, "job_id": job_id,
            }, dedupe_key=f"render:{clip.id}"))
    return {"ok": True, "enqueued": len(enqueued)}


# ---- Real-time SSE Progress ----

@app.get("/events/{job_id}")
async def events(job_id: str, request: Request, _: None = Depends(require_auth)):
    """Server-Sent Events stream for a job with Last-Event-ID replay."""
    job = storage.get_job(job_id)
    if job is not None:
        _check_job_owner(request, job)
    events_bus = registry.get_events()
    last_seq = 0
    header_last = request.headers.get("Last-Event-ID")
    if header_last and header_last.isdigit():
        last_seq = int(header_last)

    def stream():
        for event in events_bus.subscribe(job_id, last_seq=last_seq):
            seq = event.get("seq", 0)
            payload = json.dumps(event, ensure_ascii=False)
            yield f"id: {seq}\ndata: {payload}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---- System health ----

_BUNDLED_FONTS = ["Montserrat", "Poppins", "Anton", "Bangers", "Inter", "Plus Jakarta Sans"]

# The LLM probe is the only network call here; cache it briefly so a polling UI
# doesn't hammer the proxy. Module-level + timestamp (single-process app).
_HEALTH_CACHE: dict = {"at": 0.0, "llm": None}
_HEALTH_TTL_S = 10.0


def _llm_probe() -> dict:
    """Lightweight GET to the LLM base URL. Never raises; fake driver = unreachable."""
    base = config.LLM_BASE_URL
    parsed = urlparse(base)
    host = parsed.hostname or base
    if parsed.port:
        host = f"{host}:{parsed.port}"
    info = {
        "model": config.LLM_MODEL,
        "base_url_host": host,
        "reachable": False,
        "latency_ms": None,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    if config.LLM_DRIVER == "fake" or not base:
        return info
    for url in (f"{base}/models", base):
        started = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=2) as resp:
                resp.read(1)
            reachable = True
        except urllib.error.HTTPError:
            reachable = True  # server answered (any status) => reachable
        except Exception:  # noqa: BLE001 — a health probe must never throw
            reachable = False
        if reachable:
            info["reachable"] = True
            info["latency_ms"] = int((time.time() - started) * 1000)
            break
    return info


def _whisper_info() -> dict:
    cached = False
    try:
        from app.media.transcriber import _local_model_dir
        cached = _local_model_dir(config.WHISPER_MODEL) is not None
    except Exception:  # noqa: BLE001
        cached = False
    return {
        "model": config.WHISPER_MODEL,
        "device": config.WHISPER_DEVICE,
        "compute_type": config.WHISPER_COMPUTE_TYPE,
        "cached_in_hf": cached,
    }


def _queue_counts() -> dict:
    counts = {"queued": 0, "running": 0, "done": 0, "failed": 0, "canceled": 0}
    try:
        with storage._connect() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS c FROM jobs GROUP BY status").fetchall()
        for r in rows:
            status = storage.normalize_status(r["status"])
            if status in counts:
                counts[status] += int(r["c"])
    except Exception as exc:  # noqa: BLE001
        log.warning("Health: hitung queue gagal: %s", exc)
    return counts


def _dir_bytes(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                continue
    return total


def _count_files(path: Path, pattern: str) -> int:
    try:
        return sum(1 for p in path.glob(pattern) if p.is_file())
    except OSError:
        return 0


def _storage_info() -> dict:
    data_dir = config.DATA_DIR
    try:
        usage = shutil.disk_usage(data_dir if data_dir.exists() else config.REPO_ROOT)
        free, total = int(usage.free), int(usage.total)
    except OSError:
        free = total = 0
    db_path = config.DB_PATH
    try:
        db_bytes = db_path.stat().st_size if db_path.is_file() else 0
    except OSError:
        db_bytes = 0
    return {
        "data_dir_bytes": _dir_bytes(data_dir),
        "db_bytes": db_bytes,
        "disk_free_bytes": free,
        "disk_total_bytes": total,
        "previews": _count_files(data_dir / "previews", "*.mp4"),
        "facetracks": _count_files(data_dir / "facetracks", "*.json"),
        "thumbs": _count_files(data_dir / "thumbs", "*.jpg"),
        "posters": _count_files(data_dir / "posters", "*.jpg"),
    }


def _fonts_info() -> dict:
    name = ""
    try:
        from app.media.renderer import resolve_font_path
        path = resolve_font_path(config.SUBTITLE_FONT_PATH, config.SUBTITLE_FONT_NAME)
        if path:
            name = Path(path).name
    except Exception:  # noqa: BLE001
        name = Path(config.SUBTITLE_FONT_PATH or config.SUBTITLE_FONT_NAME).name
    return {"bundled": list(_BUNDLED_FONTS), "subtitle_font_path": name}


@app.get("/api/system/health")
def api_system_health(_: None = Depends(require_auth)):
    """System health for the UI: LLM, whisper, queue, storage, fonts, version."""
    now = time.time()
    llm = _HEALTH_CACHE.get("llm")
    if llm is None or (now - _HEALTH_CACHE.get("at", 0.0)) > _HEALTH_TTL_S:
        llm = _llm_probe()
        _HEALTH_CACHE["llm"] = llm
        _HEALTH_CACHE["at"] = now
    return {
        "llm": llm,
        "whisper": _whisper_info(),
        "queue": _queue_counts(),
        "storage": _storage_info(),
        "fonts": _fonts_info(),
        "version": app.version,
    }


# ---- Preset & Campaign APIs ----

@app.get("/api/presets")
def api_presets(_: None = Depends(require_auth)):
    from app import presets as presets_mod
    return presets_mod.list_presets()


@app.get("/api/motion/presets")
def api_motion_presets(_: None = Depends(require_auth)):
    from app import presets as presets_mod
    from app.media import remotion_renderer
    ready, detail = remotion_renderer.is_remotion_available()
    return {
        "presets": presets_mod.list_motion_presets(),
        "modes": list(remotion_renderer.MOTION_MODES),
        "scene_types": list(remotion_renderer.MOTION_SCENE_TYPES),
        "remotion_ready": ready,
        "remotion_detail": detail,
    }


def _extract_clip_words_for_motion(clip: storage.Clip, source: Path, offset: float) -> tuple[list[dict], float]:
    """Load cached/transcribed Whisper words rebased onto the clip's timeline."""
    from app.media import remotion_renderer, renderer, transcriber

    tr_segments = []
    work = config.WORK_DIR / f"motion_plan_{clip.id}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        tr = transcriber.transcribe(Path(source), work)
        tr_segments = tr.segments or []
    except Exception as exc:  # noqa: BLE001 — hook/topic still allow storyboard generation
        log.warning("Transkrip untuk motion-plan gagal (%s), lanjut dengan hook/topik", exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    if clip.segments:
        ranges = [{"start_s": float(s["start_s"]) - offset,
                   "end_s": float(s["end_s"]) - offset} for s in clip.segments]
        rebased = renderer.rebase_segments(tr_segments, ranges) if tr_segments else []
        duration = max(0.5, sum(r["end_s"] - r["start_s"] for r in ranges))
        clip_start, clip_end = 0.0, duration
    else:
        rebased = tr_segments
        clip_start = float(clip.start_s) - offset
        clip_end = float(clip.end_s) - offset
        duration = max(0.5, clip_end - clip_start)

    words = remotion_renderer.extract_clip_words(
        rebased,
        clip_start,
        clip_end,
        words_override=clip.words_override,
    )
    return words, duration


@app.post("/api/clips/{clip_id}/motion-plan")
async def api_clip_motion_plan(clip_id: str, request: Request, _: None = Depends(require_auth)):
    """Generate (and optionally persist) an AI-directed Claude Motion storyboard for a clip."""
    import asyncio
    from app.media import motion_director, remotion_renderer

    clip = storage.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Klip tidak ditemukan")
    _check_clip_owner(request, clip)

    raw_bytes = await request.body()
    if raw_bytes.strip():
        try:
            body = json.loads(raw_bytes)
        except Exception as exc:
            raise HTTPException(400, f"Payload JSON tidak valid: {exc}") from exc
        if not isinstance(body, dict):
            raise HTTPException(400, "Payload harus berupa objek JSON")
    else:
        body = {}

    existing_ovr = dict(clip.style_overrides or {})
    existing_motion = dict(existing_ovr.get("motion") or {})
    mode = str(body.get("mode") or existing_motion.get("mode") or "hybrid").lower()
    if mode not in remotion_renderer.MOTION_MODES:
        raise HTTPException(400, f"mode tidak valid ({', '.join(remotion_renderer.MOTION_MODES)})")
    theme = str(body.get("theme") or existing_motion.get("theme") or "claude_editorial").lower()
    if theme not in remotion_renderer.MOTION_THEMES:
        raise HTTPException(400, f"theme tidak valid ({', '.join(remotion_renderer.MOTION_THEMES)})")

    use_llm = body.get("use_llm", True)
    save = body.get("save", False)
    if not isinstance(use_llm, bool) or not isinstance(save, bool):
        raise HTTPException(400, "use_llm dan save harus boolean")

    try:
        source = clipsource.ensure_clip_source(clip)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    offset = clipsource.clip_time_offset(clip)

    def _run_director():
        words, duration = _extract_clip_words_for_motion(clip, Path(source), offset)
        plan = motion_director.generate_motion_plan(
            words,
            duration,
            hook_text=clip.hook or "",
            topic=clip.topic or "",
            mode=mode,
            use_llm=use_llm,
        )
        return duration, plan

    duration, plan = await asyncio.to_thread(_run_director)

    if save:
        updated_motion = {
            **existing_motion,
            "mode": mode,
            "theme": theme,
            "scenes": plan.scenes,
            "plan_source": plan.source,
        }
        updated_ovr = {
            **existing_ovr,
            "render_engine": "remotion",
            "motion": updated_motion,
        }
        storage.update_clip(clip.id, style_overrides=updated_ovr)

    return {
        "clip_id": clip.id,
        "mode": mode,
        "theme": theme,
        "duration": round(duration, 3),
        "source": plan.source,
        "model": plan.model,
        "warning": plan.warning,
        "saved": save,
        "scenes": plan.scenes,
    }


@app.get("/api/preset/{preset_id}")
def api_preset(preset_id: str, _: None = Depends(require_auth)):
    from app import presets as presets_mod
    preset = presets_mod.get_preset(preset_id)
    if preset is None:
        raise HTTPException(404, "Preset tidak ditemukan")
    return JSONResponse(preset)


@app.get("/api/bgm/tracks")
def api_bgm_tracks(_: None = Depends(require_auth)):
    """List background-music files in the BGM folder (empty list if missing)."""
    from app.media import renderer
    return {"tracks": renderer.list_bgm_tracks()}


# ---- Brand kits (saved style themes) ----

@app.get("/api/brand-kits")
def api_list_brand_kits(_: None = Depends(require_auth)):
    return {"kits": storage.list_brand_kits()}


@app.post("/api/brand-kits")
async def api_save_brand_kit(request: Request, _: None = Depends(require_auth)):
    """Create or update a saved brand kit (upsert when `id` is an existing kit)."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Body JSON tidak valid")
    if not isinstance(body, dict):
        raise HTTPException(400, "Body harus objek JSON")
    name = str(body.get("name") or "").strip()
    if not name or len(name) > 60:
        raise HTTPException(400, "name wajib diisi, maksimal 60 karakter")
    style = body.get("style_overrides")
    if not isinstance(style, dict):
        raise HTTPException(400, "style_overrides wajib berupa objek JSON")
    _validate_style_overrides(style)
    kit_id = str(body["id"]) if body.get("id") else None
    return storage.save_brand_kit(name, style, kit_id=kit_id)


@app.delete("/api/brand-kits/{kit_id}")
def api_delete_brand_kit(kit_id: str, _: None = Depends(require_auth)):
    return {"deleted": storage.delete_brand_kit(kit_id)}


@app.get("/api/campaigns")
def api_list_campaigns(_: None = Depends(require_auth)):
    return campaign_mod.list_campaigns()


@app.post("/api/campaigns/compile")
async def api_compile_campaign(request: Request, _: None = Depends(require_auth)):
    from app import audit, campaign_compiler
    body = await request.json()
    text = str(body.get("text") or "").strip()
    if len(text) < 20:
        raise HTTPException(400, "Teks S&K terlalu pendek")
    llm = registry.get_llm()
    profile = campaign_compiler.compile_profile(text, llm=llm, name_hint=str(body.get("name") or ""))
    if body.get("save"):
        cid = campaign_mod.save_profile(profile)
        return {"saved": cid, "profile": profile}
    return {"profile": profile}


@app.get("/api/youtube/search")
def api_search_youtube_videos(q: str = "", limit: int = 12, _: None = Depends(require_auth)):
    query = (q or "").strip()
    if not query:
        return {"query": "", "results": []}
    clamped = max(1, min(limit, 24))
    from app.ingest import youtube as yt_ingest
    try:
        results = yt_ingest.search_youtube_videos(query, max_results=clamped)
    except Exception as exc:
        raise HTTPException(502, f"Gagal mencari video YouTube: {exc}")
    return {"query": query, "results": results}


@app.get("/api/channels")
def api_list_channels(_: None = Depends(require_auth)):
    return {"channels": storage.list_channel_bookmarks()}


@app.get("/api/channels/search")
def api_search_channels(q: str = "", _: None = Depends(require_auth)):
    query = (q or "").strip()
    if not query:
        return {"results": []}
    from app.ingest import youtube as yt_ingest
    try:
        results = yt_ingest.search_youtube_channels(query, max_results=5)
    except Exception as exc:
        raise HTTPException(502, f"Gagal mencari channel: {exc}")
    return {"results": results}


@app.post("/api/channels")
async def api_save_channel(request: Request, _: None = Depends(require_auth)):
    """Bookmark a YouTube channel by handle, ID, or URL and fetch its latest uploads."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Body JSON tidak valid")
    if not isinstance(body, dict):
        raise HTTPException(400, "Body harus objek JSON")
    url_or_handle = str(body.get("url") or "").strip()
    if not url_or_handle:
        raise HTTPException(400, "URL atau handle channel wajib diisi")

    from app.ingest import youtube as yt_ingest
    try:
        info = yt_ingest.fetch_channel_info(url_or_handle)
    except Exception as exc:
        raise HTTPException(400, f"Gagal memuat channel YouTube: {exc}")

    saved = storage.save_channel_bookmark(info)
    return {"ok": True, "channel": saved}


@app.delete("/api/channels/{channel_id}")
def api_delete_channel(channel_id: str, _: None = Depends(require_auth)):
    deleted = storage.delete_channel_bookmark(channel_id)
    if not deleted:
        raise HTTPException(404, "Channel tidak ditemukan")
    return {"deleted": True}


@app.post("/api/channels/{channel_id}/refresh")
def api_refresh_channel(channel_id: str, _: None = Depends(require_auth)):
    ch = storage.get_channel_bookmark(channel_id)
    if not ch:
        raise HTTPException(404, "Channel tidak ditemukan")

    from app.ingest import youtube as yt_ingest
    url_to_fetch = ch.get("url") or channel_id
    try:
        info = yt_ingest.fetch_channel_info(url_to_fetch)
    except Exception as exc:
        raise HTTPException(502, f"Gagal memperbarui channel: {exc}")

    updated = storage.save_channel_bookmark(info)
    return {"ok": True, "channel": updated}


@app.post("/api/channels/refresh-all")
def api_refresh_all_channels(_: None = Depends(require_auth)):
    channels = storage.list_channel_bookmarks()
    from app.ingest import youtube as yt_ingest
    updated_channels = []
    for ch in channels:
        cid = ch.get("id")
        if not cid:
            continue
        try:
            url_to_fetch = ch.get("url") or cid
            info = yt_ingest.fetch_channel_info(url_to_fetch)
            saved = storage.save_channel_bookmark(info)
            updated_channels.append(saved)
        except Exception as exc:
            log.warning("Gagal refresh channel %s: %s", cid, exc)
            updated_channels.append(ch)
    return {"ok": True, "channels": updated_channels}


@app.get("/health")
def health():
    return {"ok": True, "version": app.version}
