"""Job pipeline: turns a queued source video into clips.

Orchestrator the worker calls. Synchronous, single job at a time. Dependencies
(transcriber, LLM, storage, events) come from the adapter registry so drivers
can be swapped via config without touching this file.
"""

from __future__ import annotations

import inspect
import logging
import shutil
import uuid
from pathlib import Path
from typing import Callable, Optional

from app import campaign as campaign_mod
from app import cancel as cancel_mod
from app import config, storage
from app.adapters import registry
from app.errors import PipelineError
from app.media import analyzer, renderer

log = logging.getLogger("spectre.pipeline")

ProgressFn = Callable[[str, float, str], None]


def _segments_for_window(segments, start: float, end: float) -> str:
    parts = [s.text for s in segments if s.end > start and s.start < end]
    return " ".join(parts)


def _fmt_mmss(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    mins, secs = divmod(total, 60)
    return f"{mins:02d}:{secs:02d}"


def _call_transcribe(transcriber, source: Path, work_dir: Path, *, token=None, on_progress=None):
    """Invoke transcriber.transcribe, passing on_progress only if supported."""
    kwargs = {"token": token}
    if on_progress is not None:
        try:
            params = inspect.signature(transcriber.transcribe).parameters
            accepts_var_kw = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
            if "on_progress" in params or accepts_var_kw:
                kwargs["on_progress"] = on_progress
        except (TypeError, ValueError):
            pass
    return transcriber.transcribe(str(source), str(work_dir), **kwargs)


def render_clip_job(job: "storage.Job") -> None:
    """Render a single, user-selected clip (kind == 'render_clip').

    Renders just the requested clip window. The transcript comes from the
    cache populated during the source job's first run, so timing is consistent
    without re-transcribing the whole video from scratch.
    """
    events = registry.get_events()
    settings = job.settings or {}
    payload = settings.get("payload") or {}
    clip_id = settings.get("clip_id") or payload.get("clip_id") or ""
    parent_job_id = settings.get("job_id") or payload.get("job_id") or ""

    def _get_active_token() -> Optional[cancel_mod.CancelToken]:
        tok = cancel_mod.get_token(job.id)
        if tok is not None and tok.cancelled():
            return tok
        if parent_job_id:
            ptok = cancel_mod.get_token(parent_job_id)
            if ptok is not None and ptok.cancelled():
                return ptok
        return tok or (cancel_mod.get_token(parent_job_id) if parent_job_id else None)

    token = _get_active_token()

    def emit(stage: str, pct: float, msg: str = "") -> None:
        cur_tok = _get_active_token()
        if cur_tok and cur_tok.cancelled():
            raise cancel_mod.JobCancelled(f"Render {job.id[:8]} dibatalkan")
        storage.update_job(job.id, stage=stage, progress=pct, message=msg)
        if parent_job_id:
            events.publish(parent_job_id, {"type": "render.stage", "stage": stage,
                                           "progress": pct, "message": msg,
                                           "clip_id": clip_id})
        log.info("[render %s] %s (%.0f%%) %s", job.id[:8], stage, pct * 100, msg)

    try:
        clip = storage.get_clip(clip_id)
        parent = storage.get_job(parent_job_id) if parent_job_id else None
        if clip is None or parent is None:
            raise PipelineError("Klip atau job induk tidak ditemukan")

        # Full source when available, else a cached/downloaded segment.
        from app import clipsource
        try:
            source = clipsource.ensure_clip_source(clip)
        except ValueError as exc:
            raise PipelineError(str(exc)) from exc
        offset = clipsource.clip_time_offset(clip)
        # Multi-segment clips: hand the renderer the source-time ranges (offset
        # applied) so it cuts & joins them before the normal filter chain.
        clip_segments = None
        if clip.segments:
            clip_segments = [{"start_s": float(s["start_s"]) - offset,
                              "end_s": float(s["end_s"]) - offset} for s in clip.segments]

        emit("transcribe", 0.2, "Menyiapkan transkrip...")
        transcriber = registry.get_transcriber()
        work_dir = config.WORK_DIR / job.id
        work_dir.mkdir(parents=True, exist_ok=True)
        out_path: Optional[Path] = None
        try:
            transcript = transcriber.transcribe(str(source), str(work_dir), token=token)
            info = renderer.probe_video(source, token=token)
            template = _load_template(parent.template_path) or {}
            from app import presets as presets_mod
            # Apply the preset chosen at ingest (parent job settings); a render
            # job may carry its own as fallback. Without this the selected style
            # never reaches the renderer.
            session_preset = ((parent.settings or {}).get("preset_id")
                              or settings.get("preset_id"))
            template = presets_mod.merge_into_template(template, session_preset)

            # Restore per-clip word edits saved via PATCH (used unless the render
            # payload carries a fresh subtitle.words_override, which merges later).
            if clip.words_override:
                template.setdefault("subtitle", {})["words_override"] = clip.words_override

            effective_hook = clip.hook
            # Apply 2short.ai custom style overrides if provided in job settings or payload
            style_overrides = dict(
                settings.get("style_overrides")
                or payload.get("style_overrides")
                or clip.style_overrides
                or {}
            )
            if style_overrides:
                # A preset in the render payload wins over the session preset:
                # re-merge with the same helper (idempotent) before the granular
                # hook/subtitle/video overrides below.
                payload_preset = style_overrides.get("preset_id")
                if payload_preset:
                    template = presets_mod.merge_into_template(template, payload_preset)

                # Apply hook overrides if present
                if "hook_enabled" in style_overrides and not style_overrides["hook_enabled"]:
                    effective_hook = ""
                elif style_overrides.get("hook_text") is not None:
                    custom_hook = str(style_overrides["hook_text"]).strip()
                    effective_hook = custom_hook
                    if custom_hook and custom_hook != clip.hook:
                        try:
                            storage.update_clip(clip.id, hook=custom_hook)
                        except Exception:
                            pass

                # Apply hook style overrides (font, colors, box, stroke, position)
                hook_overrides = dict(style_overrides.get("hook") or {})
                if hook_overrides:
                    box_hex = hook_overrides.pop("box_color", None)
                    box_op = hook_overrides.pop("box_opacity", None)
                    if box_hex:
                        hook_overrides["box_color"] = (
                            f"{box_hex}@{float(box_op)}" if box_op is not None else box_hex
                        )
                    shadow = hook_overrides.pop("shadow", None)
                    if shadow is not None:
                        hook_overrides["shadow_x"] = hook_overrides["shadow_y"] = int(shadow)
                    y_pct = hook_overrides.pop("y_percent", None)
                    if y_pct is not None:
                        hook_overrides["y"] = f"h*{int(y_pct)}/100"
                    template["hook"] = {**(template.get("hook") or {}), **hook_overrides}

                # Apply subtitle overrides (font, size, colors, splitting, position)
                sub_overrides = dict(style_overrides.get("subtitle") or {})
                if sub_overrides:
                    box_hex = sub_overrides.pop("box_color", None)
                    box_op = sub_overrides.pop("box_opacity", None)
                    if box_hex:
                        sub_overrides["box_color"] = (
                            f"{box_hex}@{float(box_op)}" if box_op is not None else box_hex
                        )
                    template["subtitle"] = {**(template.get("subtitle") or {}), **sub_overrides}

                # Map helper position to margin_v if present
                pos = style_overrides.get("position")
                if pos == "bottom":
                    template.setdefault("subtitle", {})["margin_v"] = 420
                elif pos == "center":
                    template.setdefault("subtitle", {})["margin_v"] = 850
                elif pos == "top":
                    template.setdefault("subtitle", {})["margin_v"] = 1400

                # Explicit margin_v for custom manual positioning
                if sub_overrides.get("margin_v") is not None:
                    template.setdefault("subtitle", {})["margin_v"] = int(sub_overrides["margin_v"])

                # Apply video overrides (face tracking, dynamic zoom)
                vid_overrides = style_overrides.get("video") or {}
                if vid_overrides:
                    template["video"] = {**(template.get("video") or {}), **vid_overrides}

            emit("render", 0.6, "Render klip...")
            out_path = config.OUTPUT_DIR / f"{parent.id}_clip{clip.idx + 1}.mp4"
            render_engine = str(
                (style_overrides or {}).get("render_engine")
                or (parent.settings or {}).get("render_engine")
                or settings.get("render_engine")
                or "ffmpeg"
            ).lower()
            motion_cfg = dict((style_overrides or {}).get("motion") or {})
            if not motion_cfg and (parent.settings or {}).get("motion"):
                motion_cfg = dict((parent.settings or {}).get("motion") or {})
            if render_engine == "remotion":
                from app.media import motion_director, remotion_renderer

                auto_direct = bool(motion_cfg.get("auto_direct", config.MOTION_AUTO_DIRECT))
                if auto_direct and not motion_cfg.get("scenes"):
                    emit("render", 0.45, "AI Motion Director menyusun adegan...")
                    if clip_segments:
                        dir_ranges = renderer.clamp_segment_ranges(clip_segments, info.duration)
                        dir_segs = (
                            renderer.rebase_segments(transcript.segments, dir_ranges)
                            if (dir_ranges and transcript.segments)
                            else transcript.segments
                        )
                        dir_start = 0.0
                        dir_end = (
                            sum(r["end_s"] - r["start_s"] for r in dir_ranges)
                            if dir_ranges
                            else max(0.5, float(clip.end_s - offset) - float(clip.start_s - offset))
                        )
                    else:
                        dir_segs = transcript.segments
                        dir_start = float(clip.start_s) - offset
                        dir_end = float(clip.end_s) - offset

                    words_ovr = (template or {}).get("subtitle", {}).get("words_override")
                    clip_words = remotion_renderer.extract_clip_words(
                        dir_segs,
                        dir_start,
                        dir_end,
                        words_override=words_ovr,
                    )
                    plan = motion_director.generate_motion_plan(
                        clip_words,
                        max(0.5, dir_end - dir_start),
                        hook_text=effective_hook,
                        topic=clip.topic or "",
                        mode=str(motion_cfg.get("mode") or "hybrid"),
                        llm=registry.get_llm(),
                        token=token,
                    )
                    motion_cfg["scenes"] = plan.scenes
                    motion_cfg["plan_source"] = plan.source
                    if style_overrides:
                        motion_ovr = dict(style_overrides.get("motion") or {})
                        motion_ovr["scenes"] = plan.scenes
                        motion_ovr["plan_source"] = plan.source
                        style_overrides["motion"] = motion_ovr

                emit("render", 0.6, "Render Claude Motion (Remotion)...")
                remotion_renderer.render_clip_remotion(
                    source,
                    transcript.segments,
                    start=clip.start_s - offset,
                    end=clip.end_s - offset,
                    out_path=out_path,
                    work_dir=work_dir,
                    hook_text=effective_hook,
                    topic=clip.topic,
                    template=template,
                    motion=motion_cfg,
                    info=info,
                    audio=style_overrides.get("audio") if style_overrides else None,
                    token=token,
                    clip_segments=clip_segments,
                )
            else:
                renderer.render_clip(
                    source, transcript.segments,
                    start=clip.start_s - offset, end=clip.end_s - offset,
                    out_path=out_path, work_dir=work_dir,
                    hook_text=effective_hook, info=info, template=template,
                    audio=style_overrides.get("audio") if style_overrides else None,
                    subtitle_mode=(template or {}).get("subtitle", {}).get("mode", "karaoke"),
                    token=token,
                    clip_segments=clip_segments,
                )
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

        storage.update_clip(clip.id, output_path=str(out_path), rendered=True,
                            status="rendered")
        # Persist the style actually used so "Ubah gaya" restores this state.
        if style_overrides:
            storage.update_clip(clip.id, style_overrides=style_overrides)
        emit("done", 1.0, "Klip selesai")
        storage.update_job(job.id, status=storage.JOB_DONE, stage="done", progress=1.0)
        if parent_job_id:
            events.publish(parent_job_id, {"type": "clip.rendered",
                                           "clip_id": clip.id,
                                           "download_url": f"/api/clips/{clip.id}/download"})
    except cancel_mod.JobCancelled:
        log.info("[render %s] CANCELED by user", job.id[:8])
        if clip_id:
            cur_clip = storage.get_clip(clip_id)
            restored = "rendered" if (cur_clip and cur_clip.rendered) else "candidate"
            storage.update_clip(clip_id, status=restored)
        storage.update_job(job.id, status=storage.JOB_CANCELED, stage="canceled",
                           message="Dibatalkan pengguna")
        if parent_job_id:
            events.publish(parent_job_id, {"type": "clip.canceled", "clip_id": clip_id,
                                           "message": "Dibatalkan pengguna"})
        raise
    except Exception as exc:  # noqa: BLE001
        log.exception("[render %s] FAILED: %s", job.id[:8], exc)
        if clip_id:
            storage.update_clip(clip_id, status="failed")
        storage.update_job(job.id, status=storage.JOB_FAILED, stage="failed",
                           error=str(exc))
        if parent_job_id:
            events.publish(parent_job_id, {"type": "clip.failed", "clip_id": clip_id,
                                           "message": str(exc)})


def _load_template(template_path: str) -> Optional[dict]:
    """Load the hook template for a job, falling back to the configured one."""
    import json
    for candidate in (template_path, str(config.TEMPLATE_PATH)):
        if not candidate:
            continue
        p = Path(candidate)
        if not p.is_absolute():
            p = config.REPO_ROOT / p
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                log.warning("Template rusak, dilewati: %s", p)
    return None


def process_job(job: storage.Job, progress: Optional[ProgressFn] = None) -> None:
    """Run the full pipeline for a claimed job. Updates storage + events."""

    events = registry.get_events()
    channel = job.id
    token = cancel_mod.get_token(job.id)

    def emit(stage: str, pct: float, message: str = "") -> None:
        token = cancel_mod.get_token(job.id)
        if token and token.cancelled():
            raise cancel_mod.JobCancelled(f"Job {job.id[:8]} dibatalkan pengguna")
        storage.update_job(job.id, stage=stage, progress=pct, message=message)
        events.publish(channel, {"type": "stage", "stage": stage,
                                 "progress": pct, "message": message})
        if progress:
            progress(stage, pct, message)
        log.info("[job %s] %s (%.0f%%) %s", job.id[:8], stage, pct * 100, message)

    work_dir = config.WORK_DIR / job.id
    work_dir.mkdir(parents=True, exist_ok=True)

    source = Path(job.source_path) if job.source_path else None
    info = None
    ingest_mode = "download"
    try:
        events.publish(channel, {"type": "job.started", "job_id": job.id})

        transcript = None
        if _fast_scan_enabled(job):
            emit("captions", 0.05, "Mengambil subtitle YouTube...")
            try:
                from app.ingest import youtube
                captions = youtube.fetch_youtube_captions(job.source_url, work_dir)
                cues = youtube.parse_vtt(captions or "")
                if cues:
                    transcript = youtube.captions_to_transcript(cues)
                    ingest_mode = "captions"
                    _mark_ingest_mode(job, "captions")
                    log.info("[job %s] fast scan: %d cue caption",
                             job.id[:8], len(cues))
                else:
                    log.warning("[job %s] caption kosong; fallback unduh penuh", job.id[:8])
            except Exception as exc:  # noqa: BLE001 — captions are best-effort
                log.warning("[job %s] fast scan gagal; fallback unduh penuh: %s",
                            job.id[:8], exc)

        if transcript is None:
            if job.source_type == "url":
                from app.ingest import urls as ingest_urls
                if not job.source_name or job.source_name == job.source_url or job.source_name.startswith("http") or not (job.settings or {}).get("channel_name"):
                    details = ingest_urls.fetch_video_details(job.source_url)
                    resolved = details.get("title")
                    author = details.get("author")
                    updates = {}
                    if resolved and (not job.source_name or job.source_name == job.source_url or job.source_name.startswith("http")):
                        job.source_name = resolved
                        updates["source_name"] = resolved
                    if author and not (job.settings or {}).get("channel_name"):
                        job.settings = dict(job.settings or {})
                        job.settings["channel_name"] = author
                        updates["settings"] = job.settings
                    if updates:
                        storage.update_job(job.id, **updates)

                if source is None or not source.is_file():
                    emit("download", 0.05, "Mengunduh sumber...")
                    downloaded = _download_source(job.source_url, work_dir)
                    perm_dest = config.UPLOAD_DIR / f"{job.id}_source{downloaded.suffix or '.mp4'}"
                    perm_dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(downloaded, perm_dest)
                    source = perm_dest
                    storage.update_job(job.id, source_path=str(perm_dest))

            if source is None or not source.is_file():
                raise PipelineError(f"File sumber tidak ditemukan: {source}")

            emit("probe", 0.12, "Membaca metadata video...")
            info = renderer.probe_video(source, token=token)

            emit("transcribe", 0.20, "Transkripsi audio Whisper...")
            transcriber = registry.get_transcriber()

            def _on_transcribe_progress(done_s: float, total_s: float) -> None:
                if total_s <= 0:
                    return
                frac = max(0.0, min(1.0, done_s / total_s))
                pct = 0.20 + 0.34 * frac
                emit(
                    "transcribe",
                    pct,
                    f"Transkripsi audio ({_fmt_mmss(done_s)} / {_fmt_mmss(total_s)})...",
                )

            transcript = _call_transcribe(
                transcriber, source, work_dir, token=token, on_progress=_on_transcribe_progress
            )
            if job.source_type == "url":
                _mark_ingest_mode(job, "download")

        profile = campaign_mod.load_profile(job.campaign_id)
        rules_text = analyzer.build_campaign_rules_text(profile.raw if profile else None)

        emit("analyze", 0.55, "Menganalisis momen viral...")
        llm = registry.get_llm()
        moments = analyzer.analyze(transcript, rules_text, llm=llm)
        if not moments:
            raise PipelineError("AI tidak menemukan momen klip yang layak")

        # Persist candidate clips (with verdicts) so the UI can show the catalog.
        clips: list[storage.Clip] = []
        for idx, m in enumerate(moments[: config.MAX_PROPOSED_CLIPS]):
            text = _segments_for_window(transcript.segments, m.start, m.end)
            verdicts = campaign_mod.evaluate(
                profile, start=m.start, end=m.end, text=text,
                caption=m.caption, risk_flags=m.risk_flags,
            )
            clips.append(storage.Clip(
                id=uuid.uuid4().hex, job_id=job.id, idx=idx,
                start_s=m.start, end_s=m.end, viral_score=m.viral_score,
                hook=m.hook, topic=m.topic, caption=m.caption, reason=m.reason,
                risk_flags=m.risk_flags,
                verdict=campaign_mod.worst_level(verdicts),
                verdict_msg=campaign_mod.summarize(verdicts),
            ))
        storage.replace_clips(job.id, clips)
        # Check if auto_render is requested (default False for 2short.ai style fast analysis)
        auto_render = bool((job.settings or {}).get("auto_render", True))
        # Captions mode never downloaded the video: finish with the catalog and
        # let each clip pull its own segment lazily on preview/render.
        if ingest_mode == "captions" or not auto_render:
            emit("done", 1.0, f"{len(clips)} momen viral siap diedit & dirender!")
            storage.update_job(job.id, status=storage.JOB_DONE, stage="done",
                               progress=1.0, message=f"{len(clips)} momen viral siap diedit & dirender!")
            events.publish(channel, {"type": "job.succeeded", "job_id": job.id})
            from app import audit
            audit.record("job.completed", subject=job.id,
                         detail={"clips": len(clips), "rendered": 0,
                                 "campaign_id": job.campaign_id}, actor="worker")
            return

        # Render the top N clips.
        if source is None or not source.is_file():
            raise PipelineError("File sumber video tidak ditemukan untuk render")
        from app import presets as presets_mod
        template = presets_mod.merge_into_template(
            _load_template(job.template_path) or {},
            (job.settings or {}).get("preset_id"),
        )
        to_render = clips[: config.MAX_CLIPS]
        total = max(1, len(to_render))
        for i, clip in enumerate(to_render):
            emit("render", 0.6 + 0.4 * (i / total),
                 f"Render klip {i + 1}/{total}...")
            out_name = f"{job.id}_clip{clip.idx + 1}.mp4"
            out_path = config.OUTPUT_DIR / out_name
            renderer.render_clip(
                source, transcript.segments,
                start=clip.start_s, end=clip.end_s,
                out_path=out_path, work_dir=work_dir,
                hook_text=clip.hook, info=info, template=template,
                subtitle_mode=(template or {}).get("subtitle", {}).get("mode", "karaoke"),
                token=token,
            )
            storage.update_clip(clip.id, output_path=str(out_path), rendered=True,
                                status="rendered")

        emit("done", 1.0, f"{len(to_render)} klip selesai")
        storage.update_job(job.id, status=storage.JOB_DONE, stage="done",
                           progress=1.0, message=f"{len(to_render)} klip selesai")
        events.publish(channel, {"type": "job.succeeded", "job_id": job.id})
        from app import audit
        audit.record("job.completed", subject=job.id,
                     detail={"clips": len(clips), "rendered": len(to_render),
                             "campaign_id": job.campaign_id}, actor="worker")

    except cancel_mod.JobCancelled:
        log.info("[job %s] Job dibatalkan pengguna", job.id[:8])
        storage.update_job(job.id, status=storage.JOB_CANCELED, stage="canceled",
                           message="Dibatalkan pengguna")
        events.publish(channel, {"type": "job.canceled", "job_id": job.id,
                                 "message": "Dibatalkan pengguna"})
        raise
    except Exception as exc:  # noqa: BLE001 — record any failure
        log.exception("[job %s] FAILED: %s", job.id[:8], exc)
        storage.update_job(job.id, status=storage.JOB_FAILED, stage="failed",
                           error=str(exc))
        events.publish(channel, {"type": "job.failed", "job_id": job.id,
                                 "message": str(exc)})
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _fast_scan_enabled(job: storage.Job) -> bool:
    """Captions-first ingest for YouTube URLs (opt-out via settings.fast_scan)."""
    if job.source_type != "url" or job.source_path or not job.source_url:
        return False
    if not (job.settings or {}).get("fast_scan", config.FAST_SCAN_DEFAULT):
        return False
    from app.ingest import urls
    return urls.is_youtube_url(job.source_url)


def _mark_ingest_mode(job: storage.Job, mode: str) -> None:
    settings = dict(job.settings or {})
    if settings.get("ingest_mode") == mode:
        return
    settings["ingest_mode"] = mode
    job.settings = settings
    storage.update_job(job.id, settings=settings)


def _download_source(url: str, work_dir: Path) -> Path:
    """Download a URL, dispatching to the right ingester by URL type."""
    from app.ingest import gdrive, urls, youtube

    kind = urls.classify(url)
    log.info("Ingesting URL as %s", kind)
    if kind == "youtube":
        return youtube.download_youtube(url, work_dir)
    if kind == "gdrive":
        return gdrive.download_gdrive(url, work_dir)
    return urls.download_url(url, work_dir)
