"""YouTube ingestion — transcript-first, download only when needed.

For the MVP pipeline we download the whole (bounded-height) video, but this
module also exposes caption fetching so a future optimization can analyze
captions without downloading. Cookie handling is shared and per-run isolated.
"""

from __future__ import annotations

import html
import logging
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from app import config
from app.errors import IngestError

log = logging.getLogger("spectre.youtube")


def _cookie_path() -> Optional[Path]:
    p = config.DATA_DIR / "cookies_shared.txt"
    return p if p.is_file() and p.stat().st_size > 50 else None


def download_youtube(url: str, out_dir: Path, *, max_height: int = 1080,
                     token=None) -> Path:
    if token is not None:
        token.check()
    try:
        import yt_dlp
    except ImportError as exc:
        raise IngestError("yt-dlp tidak terinstall. Jalankan: pip install yt-dlp") from exc

    out_dir.mkdir(parents=True, exist_ok=True)
    # Per-run cookie copy so concurrent downloads don't clobber a shared file.
    cookie_tmp: Optional[Path] = None
    cookie = _cookie_path()
    if cookie is not None:
        cookie_tmp = out_dir / "cookies_ytdlp.txt"
        shutil.copy2(cookie, cookie_tmp)

    opts = {
        "outtmpl": str(out_dir / "source.%(ext)s"),
        "format": f"bv*[height<={max_height}]+ba/b[height<={max_height}]/b",
        "merge_output_format": "mp4",
        "quiet": True,
        "noprogress": True,
        # Fail fast instead of hanging forever on a stalled connection.
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
    }
    if cookie_tmp is not None:
        opts["cookiefile"] = str(cookie_tmp)

    log.info("Downloading YouTube %s", url[:60])
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
            ydl.download([url])
    except Exception as exc:  # noqa: BLE001
        msg = str(exc).lower()
        if "sign in" in msg or "bot" in msg or "cookies" in msg:
            raise IngestError(
                "YouTube minta verifikasi. Upload cookies (menu /cookies) lalu coba lagi."
            ) from exc
        raise IngestError(f"Download YouTube gagal: {exc}") from exc
    finally:
        if cookie_tmp is not None:
            cookie_tmp.unlink(missing_ok=True)

    candidates = [p for p in out_dir.glob("source.*")
                  if p.suffix.lower() in config.SUPPORTED_EXTENSIONS
                  or p.suffix.lower() == ".mp4"]
    if not candidates:
        raise IngestError("Download YouTube selesai tapi file tidak ditemukan")
    if token is not None:
        token.check()
    return candidates[0]


def fetch_youtube_captions(url: str, out_dir: Path) -> Optional[str]:
    """Best-effort caption fetch (VTT text). Returns None when unavailable."""
    try:
        import yt_dlp
    except ImportError:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    opts = {
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": ["id", "en"],
        "subtitlesformat": "vtt",
        "outtmpl": str(out_dir / "cap.%(ext)s"),
        "quiet": True,
        "noprogress": True,
    }
    cookie = _cookie_path()
    if cookie is not None:
        opts["cookiefile"] = str(cookie)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
            ydl.download([url])
    except Exception as exc:  # noqa: BLE001
        log.warning("Caption fetch gagal: %s", exc)
        return None
    vtts = list(out_dir.glob("cap*.vtt"))
    if not vtts:
        return None
    return vtts[0].read_text(encoding="utf-8", errors="ignore")


# ---- Caption parsing / pseudo-word transcript ------------------------------

_TS = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})"
_TIMING_RE = re.compile(rf"^\s*{_TS}\s*-->\s*{_TS}")
_TAG_RE = re.compile(r"<[^>]*>")


def _ts(groups: tuple) -> float:
    hours = int(groups[0]) if groups[0] else 0
    return hours * 3600 + int(groups[1]) * 60 + int(groups[2]) + int(groups[3]) / 1000.0


def parse_vtt(text: str) -> list[dict]:
    """Parse VTT into cue dicts ``{start, end, text}`` (tags stripped)."""
    if not text:
        return []
    normalised = text.replace("\r\n", "\n").replace("\r", "\n")
    cues: list[dict] = []
    for block in re.split(r"\n\s*\n", normalised):
        lines = [line for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        timing_idx = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing_idx is None:
            continue
        match = _TIMING_RE.match(lines[timing_idx])
        if not match:
            continue
        start = _ts(match.groups()[:4])
        end = _ts(match.groups()[4:])
        body = _TAG_RE.sub("", " ".join(lines[timing_idx + 1:]))
        body = re.sub(r"\s+", " ", html.unescape(body)).strip()
        if body and end > start:
            cues.append({"start": start, "end": end, "text": body})
    return cues


def captions_to_transcript(cues: list[dict]):
    """Turn VTT cues into a Transcript with evenly-spread pseudo-word timings.

    Whisper-style `Segment.words` lets the rest of the pipeline (analyzer,
    subtitle preview, ASS render) work unchanged without an audio download.
    """
    from app.media.transcriber import Segment, Transcript, Word

    segments: list[Segment] = []
    for cue in cues:
        text = str(cue.get("text", "")).strip()
        if not text:
            continue
        start = float(cue.get("start", 0.0))
        end = float(cue.get("end", start))
        if end <= start:
            end = start + 0.05
        tokens = text.split()
        span = (end - start) / max(1, len(tokens))
        words = [
            Word(start + span * i, start + span * (i + 1), token)
            for i, token in enumerate(tokens)
        ]
        segments.append(Segment(start, end, text, words))

    duration = segments[-1].end if segments else 0.0
    return Transcript(language="captions", duration=duration, segments=segments)


def download_youtube_segment(url: str, clip_id: str, start: float, end: float,
                             *, out_dir: Path, max_height: int = 1080) -> Path:
    """Download only ``[start, end]`` (seconds) of a YouTube video via yt-dlp.

    ``--force-keyframes-at-cuts`` keeps the cut seekable; the result is a small
    MP4 named ``{clip_id}.mp4`` so preview/render can treat it as a source.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{clip_id}.mp4"
    cmd = [
        sys.executable, "-m", "yt_dlp",
        "--no-playlist", "--quiet", "--no-progress",
        "--download-sections", f"*{max(0.0, start):.3f}-{max(0.0, end):.3f}",
        "--force-keyframes-at-cuts",
        "-f", f"bv*[height<={max_height}]+ba/b[height<={max_height}]/b",
        "--merge-output-format", "mp4",
        "-o", str(out_dir / f"{clip_id}.%(ext)s"),
    ]
    cookie = _cookie_path()
    if cookie is not None:
        cmd += ["--cookies", str(cookie)]
    cmd.append(url)

    log.info("Downloading YouTube segment %s [%.1f-%.1f]", clip_id[:8], start, end)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired as exc:
        raise IngestError("Download segmen YouTube timeout") from exc
    if proc.returncode != 0:
        raise IngestError(f"Download segmen YouTube gagal: {proc.stderr.strip()[-300:]}")

    candidates = [
        p for p in out_dir.glob(f"{clip_id}.*")
        if p.suffix.lower() in config.SUPPORTED_EXTENSIONS or p.suffix.lower() == ".mp4"
    ]
    if not candidates:
        raise IngestError("Download segmen YouTube selesai tapi file tidak ditemukan")
    downloaded = candidates[0]
    if downloaded != target:
        downloaded.replace(target)
    return target


def normalize_channel_url(url_or_handle: str) -> str:
    """Normalize @handle, channel ID, or channel URL to canonical /videos URL."""
    s = (url_or_handle or "").strip()
    if not s:
        raise ValueError("URL atau handle channel tidak boleh kosong")
    if not s.startswith("http://") and not s.startswith("https://"):
        if s.startswith("@"):
            s = f"https://www.youtube.com/{s}"
        elif s.startswith("UC") and len(s) == 24:
            s = f"https://www.youtube.com/channel/{s}"
        else:
            s = f"https://www.youtube.com/@{s.lstrip('/')}"
    base = s.split("?")[0].split("#")[0].rstrip("/")
    if not base.endswith("/videos"):
        base += "/videos"
    return base


def search_youtube_channels(query: str, *, max_results: int = 5) -> list[dict[str, Any]]:
    """Search YouTube for channels matching query via yt-dlp flat extraction."""
    q = (query or "").strip()
    if not q:
        return []
    import urllib.parse
    encoded = urllib.parse.quote_plus(q)
    search_url = f"https://www.youtube.com/results?search_query={encoded}&sp=EgIQAg%253D%253D"
    try:
        import yt_dlp
    except ImportError as exc:
        raise IngestError("yt-dlp tidak terinstall") from exc

    opts = {
        "extract_flat": True,
        "playlistend": max_results,
        "quiet": True,
        "no_warnings": True,
    }
    cookie = _cookie_path()
    if cookie is not None:
        opts["cookiefile"] = str(cookie)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
            res = ydl.extract_info(search_url, download=False)
    except Exception as exc:
        raise IngestError(f"Gagal mencari channel YouTube: {exc}") from exc

    results: list[dict[str, Any]] = []
    for e in (res.get("entries") or []):
        cid = e.get("id")
        if not cid:
            continue
        raw_title = str(e.get("title") or e.get("channel") or "Channel")
        title = re.sub(r"\s*-\s*Videos$", "", raw_title, flags=re.IGNORECASE).strip() or "Channel"
        url = e.get("url") or f"https://www.youtube.com/channel/{cid}"
        avatar = ""
        thumbs = e.get("thumbnails") or []
        if thumbs:
            avatar = str(thumbs[-1].get("url") or "")
            if avatar.startswith("//"):
                avatar = "https:" + avatar
        results.append({
            "id": cid,
            "title": title,
            "url": url,
            "avatar": avatar,
        })
    return results


def _format_duration_str(dur: Any) -> str:
    if not dur or not isinstance(dur, (int, float)) or dur <= 0:
        return ""
    d = int(dur)
    if d < 3600:
        return f"{d // 60}:{d % 60:02d}"
    return f"{d // 3600}:{(d % 3600) // 60:02d}:{d % 60:02d}"


def search_youtube_videos(query: str, *, max_results: int = 12) -> list[dict[str, Any]]:
    """Search YouTube for videos matching free-form query via yt-dlp ytsearch."""
    q = (query or "").strip()
    if not q:
        return []
    limit = max(1, min(int(max_results or 12), 24))
    try:
        import yt_dlp
    except ImportError as exc:
        raise IngestError("yt-dlp tidak terinstall") from exc

    opts: dict[str, Any] = {
        "extract_flat": True,
        "quiet": True,
        "no_warnings": True,
    }
    cookie = _cookie_path()
    if cookie is not None:
        opts["cookiefile"] = str(cookie)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
            res = ydl.extract_info(f"ytsearch{limit}:{q}", download=False)
    except Exception as exc:
        raise IngestError(f"Gagal mencari video YouTube: {exc}") from exc

    results: list[dict[str, Any]] = []
    for e in ((res or {}).get("entries") or []):
        vid_id = e.get("id")
        if not vid_id:
            continue
        vid_str = str(vid_id)
        title = str(e.get("title") or f"Video {vid_str}")
        raw_url = str(e.get("url") or "")
        url = raw_url if raw_url.startswith(("http://", "https://")) else f"https://www.youtube.com/watch?v={vid_str}"
        dur = e.get("duration")
        dur_str = _format_duration_str(dur)
        thumbs = e.get("thumbnails") or []
        thumb = ""
        if thumbs:
            thumb = str(thumbs[-1].get("url") or "")
            if thumb.startswith("//"):
                thumb = "https:" + thumb
        if not thumb:
            thumb = f"https://i.ytimg.com/vi/{vid_str}/hqdefault.jpg"
        channel = str(e.get("channel") or e.get("uploader") or "YouTube")
        channel_url = str(e.get("channel_url") or e.get("uploader_url") or "")
        view_count = e.get("view_count")
        results.append({
            "id": vid_str,
            "title": title,
            "url": url,
            "thumbnail": thumb,
            "channel": channel,
            "channel_url": channel_url,
            "duration": dur,
            "duration_str": dur_str,
            "view_count": view_count,
        })
    return results


def fetch_channel_info(url_or_handle: str, *, max_videos: int = 10) -> dict[str, Any]:
    """Fetch channel metadata and its latest uploaded videos via yt-dlp."""
    s = (url_or_handle or "").strip()
    if not s:
        raise IngestError("URL atau nama channel tidak boleh kosong")

    # If it contains spaces or doesn't look like a direct handle/URL/UC ID, search YouTube first
    is_direct = (
        s.startswith("http://")
        or s.startswith("https://")
        or s.startswith("@")
        or (s.startswith("UC") and len(s) == 24 and " " not in s)
    )

    if not is_direct:
        found = search_youtube_channels(s, max_results=1)
        if not found:
            raise IngestError(f"Channel YouTube tidak ditemukan untuk pencarian '{s}'")
        target_url = normalize_channel_url(found[0]["url"])
    else:
        target_url = normalize_channel_url(s)

    try:
        import yt_dlp
    except ImportError as exc:
        raise IngestError("yt-dlp tidak terinstall") from exc

    opts = {
        "extract_flat": True,
        "playlistend": max_videos,
        "quiet": True,
        "no_warnings": True,
    }
    cookie = _cookie_path()
    if cookie is not None:
        opts["cookiefile"] = str(cookie)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
            info = ydl.extract_info(target_url, download=False)
    except Exception as exc:
        # If direct handle attempt failed and it wasn't a search yet, try search as fallback
        if is_direct and not s.startswith("http"):
            clean_q = s.lstrip("@").strip()
            found = search_youtube_channels(clean_q, max_results=1)
            if found:
                try:
                    fallback_url = normalize_channel_url(found[0]["url"])
                    with yt_dlp.YoutubeDL(opts) as ydl:  # type: ignore[arg-type]
                        info = ydl.extract_info(fallback_url, download=False)
                except Exception:
                    raise IngestError(f"Gagal mengambil data channel YouTube: {exc}") from exc
            else:
                raise IngestError(f"Gagal mengambil data channel YouTube: {exc}") from exc
        else:
            raise IngestError(f"Gagal mengambil data channel YouTube: {exc}") from exc

    if not info:
        raise IngestError("Channel YouTube tidak ditemukan")

    channel_id = str(info.get("id") or info.get("channel_id") or "")
    raw_title = str(info.get("channel") or info.get("title") or "")
    title = re.sub(r"\s*-\s*Videos$", "", raw_title, flags=re.IGNORECASE).strip() or "Channel YouTube"

    thumbs_list = info.get("thumbnails") or []
    avatar = None
    for t in thumbs_list:
        if isinstance(t, dict):
            w, h = t.get("width"), t.get("height")
            if w and h and w == h:
                avatar = t.get("url")
                break
    if not avatar and thumbs_list and isinstance(thumbs_list[-1], dict):
        avatar = thumbs_list[-1].get("url")

    canonical_url = f"https://www.youtube.com/channel/{channel_id}" if channel_id else target_url.replace("/videos", "")

    videos = []
    for e in (info.get("entries") or []):
        vid_id = e.get("id")
        if not vid_id:
            continue
        v_title = e.get("title") or f"Video {vid_id}"
        v_url = e.get("url") or f"https://www.youtube.com/watch?v={vid_id}"
        dur = e.get("duration")
        dur_str = ""
        if dur and dur > 0:
            d = int(dur)
            dur_str = f"{d // 60}:{d % 60:02d}" if d < 3600 else f"{d // 3600}:{(d % 3600) // 60:02d}:{d % 60:02d}"

        thumb = None
        thumbs = e.get("thumbnails") or []
        if thumbs:
            thumb = thumbs[-1].get("url")
        if not thumb:
            thumb = f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"

        videos.append({
            "id": vid_id,
            "title": v_title,
            "url": v_url,
            "thumbnail": thumb,
            "duration": dur,
            "duration_str": dur_str,
        })

    return {
        "id": channel_id or re.sub(r"\W+", "_", title.lower())[:24],
        "title": title,
        "url": canonical_url,
        "avatar": avatar,
        "subscriber_count": info.get("channel_follower_count"),
        "videos": videos,
    }

