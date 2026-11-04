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
from typing import Optional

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
