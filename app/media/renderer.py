"""Vertical clip rendering: ffmpeg crop/scale + burned ASS subtitles + hook overlay.

Phase 2 upgrades:
- Hook/badge is now a Pillow-rendered RGBA PNG overlaid by ffmpeg (multi-layer,
  box/stroke/shadow/emphasis), not drawtext — so the template is actually used.
- Robust font resolution: explicit path → bundled font → common system paths.
- Atomic output: write to `.part` then rename, so a crash never leaves a
  half-written mp4 looking like a real clip.

Subtitle modes: `karaoke` (word highlight) and `line`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from app import config
from app.errors import RenderError
from app.media.overlay import render_overlay
from app.media.transcriber import Segment, Word

log = logging.getLogger("spectre.render")

_WINDOWS_FONTS = [
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
]
_LINUX_FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/montserrat/Montserrat-ExtraBold.ttf",
]


@dataclass
class VideoInfo:
    duration: float
    width: int
    height: int
    has_audio: bool


# ---- Canvas / aspect ------------------------------------------------------
# Width stays 1080; height follows the target aspect. `config.TARGET_HEIGHT`
# remains the source of truth for the default 9:16 canvas (so env overrides and
# tests keep working).
ASPECT_RATIOS = {"9:16": (9, 16), "4:5": (4, 5), "1:1": (1, 1)}
DEFAULT_ASPECT = "9:16"
SUPPORTED_ASPECTS = tuple(ASPECT_RATIOS)


def resolve_canvas(aspect: Optional[str] = None, *,
                   width: Optional[int] = None) -> tuple[int, int]:
    """Map an aspect key to an even (width, height) canvas.

    `9:16` uses `config.TARGET_HEIGHT`; the other ratios derive their height
    from the width. Raises ValueError for an unsupported aspect.
    """
    key = str(aspect or DEFAULT_ASPECT)
    if key not in ASPECT_RATIOS:
        raise ValueError(
            f"aspect tidak didukung: {aspect!r} (pilih {', '.join(SUPPORTED_ASPECTS)})"
        )
    w = int(width if width is not None else config.TARGET_WIDTH)
    if key == DEFAULT_ASPECT:
        h = int(config.TARGET_HEIGHT)
    else:
        num, den = ASPECT_RATIOS[key]
        h = int(round(w * den / num))
    # libx264 + yuv420p needs even dimensions.
    return (w - w % 2, h - h % 2)


def probe_video(path: Path, *, token=None) -> VideoInfo:
    cmd = [
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    if token is not None:
        from app.cancel import run as _run
        token.check()
        proc = _run(cmd, token=token, timeout=60)
    else:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RenderError(f"ffprobe gagal: {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    duration = float(data.get("format", {}).get("duration", 0.0) or 0.0)
    vstream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    has_audio = any(s.get("codec_type") == "audio" for s in data.get("streams", []))
    if vstream is None:
        raise RenderError("Tidak ada video stream di file sumber")
    return VideoInfo(
        duration=duration,
        width=int(vstream.get("width", config.TARGET_WIDTH)),
        height=int(vstream.get("height", config.TARGET_HEIGHT)),
        has_audio=has_audio,
    )


# ---- BGM library ----------------------------------------------------------

BGM_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}


def list_bgm_tracks(bgm_dir: Optional[Path] = None) -> list[dict]:
    """List usable BGM files (alphabetical). Never raises: missing dir -> []."""
    directory = Path(bgm_dir) if bgm_dir is not None else config.BGM_DIR
    try:
        files = [p for p in directory.iterdir()
                 if p.is_file() and p.suffix.lower() in BGM_EXTENSIONS]
    except OSError:
        return []
    files.sort(key=lambda p: p.name.lower())
    tracks = []
    for p in files:
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        tracks.append({
            "id": p.name,
            "name": p.stem,
            "ext": p.suffix.lower().lstrip("."),
            "size": size,
        })
    return tracks


def resolve_bgm_track(track_id) -> Optional[Path]:
    """Resolve a track id (bare filename) to a file inside BGM_DIR, or None.

    Rejects path separators/traversal so a payload can never point outside the
    BGM folder.
    """
    if not track_id or not isinstance(track_id, str):
        return None
    name = Path(track_id).name
    if name != track_id or Path(name).suffix.lower() not in BGM_EXTENSIONS:
        return None
    candidate = config.BGM_DIR / name
    return candidate if candidate.is_file() else None


# ---- Font resolution ------------------------------------------------------

# Fonts bundled with the app (OFL). Absolute so resolution never depends on CWD.
_FONTS_DIR = Path(__file__).resolve().parent.parent / "web" / "static" / "fonts"

# Editor sends a font FAMILY NAME (+ optional weight); the renderer needs a real
# FILE. Without this map, changing the font in the UI has no effect (libass
# silently falls back). Each family lists candidate files per weight variant.
_FONT_FILE_MAP = {
    "arial": {
        "regular": ["C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
        "bold": ["C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
        "black": ["C:/Windows/Fonts/ariblk.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    },
    "arial black": {
        "black": ["C:/Windows/Fonts/ariblk.ttf", "C:/Windows/Fonts/arialbd.ttf"],
        "bold": ["C:/Windows/Fonts/arialbd.ttf"],
        "regular": ["C:/Windows/Fonts/arialbd.ttf"],
    },
    "impact": {
        "regular": ["C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/arialbd.ttf"],
        "bold": ["C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/arialbd.ttf"],
        "black": ["C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    },
    "segoe ui": {
        "regular": ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf"],
        "bold": ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf"],
        "black": ["C:/Windows/Fonts/seguibl.ttf", "C:/Windows/Fonts/segoeuib.ttf"],
    },
    "trebuchet ms": {
        "regular": ["C:/Windows/Fonts/trebuc.ttf", "C:/Windows/Fonts/arial.ttf"],
        "bold": ["C:/Windows/Fonts/trebucbd.ttf", "C:/Windows/Fonts/arialbd.ttf"],
        "black": ["C:/Windows/Fonts/trebucbd.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    },
    "tahoma": {
        "regular": ["C:/Windows/Fonts/tahoma.ttf", "C:/Windows/Fonts/arial.ttf"],
        "bold": ["C:/Windows/Fonts/tahomabd.ttf", "C:/Windows/Fonts/arialbd.ttf"],
        "black": ["C:/Windows/Fonts/tahomabd.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    },
    "verdana": {
        "regular": ["C:/Windows/Fonts/verdana.ttf", "C:/Windows/Fonts/arial.ttf"],
        "bold": ["C:/Windows/Fonts/verdanab.ttf", "C:/Windows/Fonts/arialbd.ttf"],
        "black": ["C:/Windows/Fonts/verdanab.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    },
    "calibri": {
        "regular": ["C:/Windows/Fonts/calibri.ttf", "C:/Windows/Fonts/arial.ttf"],
        "bold": ["C:/Windows/Fonts/calibrib.ttf", "C:/Windows/Fonts/arialbd.ttf"],
        "black": ["C:/Windows/Fonts/calibrib.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    },
    "montserrat": {
        "black": [str(_FONTS_DIR / "Montserrat-ExtraBold.ttf"), "assets/fonts/Montserrat-ExtraBold.ttf"],
        "bold": [str(_FONTS_DIR / "Montserrat-ExtraBold.ttf"), "assets/fonts/Montserrat-ExtraBold.ttf"],
        "regular": [str(_FONTS_DIR / "Montserrat-ExtraBold.ttf"), "assets/fonts/Montserrat-ExtraBold.ttf"],
    },
    "poppins": {
        "black": [str(_FONTS_DIR / "Poppins-Black.ttf")],
        "bold": [str(_FONTS_DIR / "Poppins-Black.ttf")],
        "regular": [str(_FONTS_DIR / "Poppins-Black.ttf")],
    },
    "anton": {
        "black": [str(_FONTS_DIR / "Anton-Regular.ttf")],
        "bold": [str(_FONTS_DIR / "Anton-Regular.ttf")],
        "regular": [str(_FONTS_DIR / "Anton-Regular.ttf")],
    },
    "bangers": {
        "black": [str(_FONTS_DIR / "Bangers-Regular.ttf")],
        "bold": [str(_FONTS_DIR / "Bangers-Regular.ttf")],
        "regular": [str(_FONTS_DIR / "Bangers-Regular.ttf")],
    },
    "inter": {
        "black": [str(_FONTS_DIR / "Inter-Bold.ttf")],
        "bold": [str(_FONTS_DIR / "Inter-Bold.ttf")],
        "regular": [str(_FONTS_DIR / "Inter-Bold.ttf")],
    },
    "plus jakarta sans": {
        "black": [str(_FONTS_DIR / "PlusJakartaSans-ExtraBold.ttf")],
        "bold": [str(_FONTS_DIR / "PlusJakartaSans-ExtraBold.ttf")],
        "regular": [str(_FONTS_DIR / "PlusJakartaSans-ExtraBold.ttf")],
    },
    "dejavu sans": {
        "regular": ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
        "bold": ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
        "black": ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    },
}

# Map weight tokens (used in a family name suffix or the font_weight field) to a
# variant key. 2short-style text is heavy, so "bold" is the default variant.
_WEIGHT_VARIANTS = {
    "black": "black", "heavy": "black", "extrabold": "black", "900": "black", "800": "black",
    "bold": "bold", "semibold": "bold", "700": "bold", "600": "bold",
    "regular": "regular", "normal": "regular", "400": "regular", "500": "regular",
    "300": "regular", "200": "regular", "100": "regular", "light": "regular",
}


def _resolve_font_by_name(font_name: Optional[str], font_weight=None) -> Optional[str]:
    """Map a font family name (+ optional weight) to an existing font file."""
    if not font_name:
        return None
    key = font_name.strip().lower()
    variant: Optional[str] = None
    parts = key.split()
    if parts and parts[-1] in _WEIGHT_VARIANTS:
        variant = _WEIGHT_VARIANTS[parts[-1]]
        key = " ".join(parts[:-1])
    if variant is None and font_weight is not None:
        variant = _WEIGHT_VARIANTS.get(str(font_weight).strip().lower())
    variants = _FONT_FILE_MAP.get(key)
    if not variants:
        return None
    # Prefer the requested weight, then bold, then regular, then black.
    for v in (variant or "bold", "bold", "regular", "black"):
        for path in variants.get(v, []):
            p = Path(path) if Path(path).is_absolute() else (config.REPO_ROOT / path)
            if p.is_file():
                return str(p)
    return None


def resolve_font_path(explicit: Optional[str] = None,
                      font_name: Optional[str] = None,
                      font_weight=None) -> Optional[str]:
    """Return the first existing font path.

    Order: explicit path -> name-mapped file (honors the user's font choice and
    weight) -> configured default -> bundled -> common system fonts.
    """
    candidates = [
        explicit,
        _resolve_font_by_name(font_name, font_weight),
        config.SUBTITLE_FONT_PATH,
        str(_FONTS_DIR / "Montserrat-ExtraBold.ttf"),
        str(config.REPO_ROOT / "assets" / "fonts" / "Montserrat-ExtraBold.ttf"),
        *_WINDOWS_FONTS,
        *_LINUX_FONTS,
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    return None


def _internal_font_name(font_path: Optional[str]) -> Optional[str]:
    """Read the real family name from a TTF/OTF file (nameID 1).

    libass matches fonts by this internal name, so writing it into the ASS
    Style guarantees the exact file is used (avoids silent fallback).
    """
    if not font_path or not Path(font_path).is_file():
        return None
    try:
        from PIL import ImageFont
        font = ImageFont.truetype(font_path, 20)
        name = font.getname()  # (family, style)
        if name and name[0]:
            family = name[0]
            style = (name[1] or "").lower()
            # libass resolves "Family Style" or "Family Bold"; combine sensibly.
            if "bold" in style and "bold" not in family.lower():
                return f"{family} Bold"
            return family
    except Exception:  # noqa: BLE001 — best effort
        return None
    return None


# ---- ASS subtitles --------------------------------------------------------

def _ass_timestamp(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:d}:{m:02d}:{s:05.2f}"


def _clean_sub_text(text: str) -> str:
    """Sanitize transcript text so it doesn't accidentally inject ASS tags."""
    return (text.replace("{", "")
            .replace("}", "")
            .replace("\\", "")
            .replace("\n", "\\N"))


# Kept for backward compatibility
_ass_escape = _clean_sub_text


def _hex_to_ass_bgr(color: str) -> str:
    color = str(color).lstrip("#")
    if len(color) != 6:
        return "&H00FFFFFF"
    r, g, b = color[0:2], color[2:4], color[4:6]
    return f"&H00{b}{g}{r}".upper()


_HEX6_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


def _hex_to_ass_bgr6(color) -> Optional[str]:
    """`#RRGGBB` -> ASS `&HBBGGRR&` (no alpha byte), or None when malformed.

    Used for per-word colour overrides. libass treats `&HBBGGRR&` as opaque.
    """
    m = _HEX6_RE.match(str(color or ""))
    if not m:
        return None
    c = m.group(1)
    return f"&H{c[4:6]}{c[2:4]}{c[0:2]}&".upper()


def _split_color_alpha(spec) -> tuple:
    """Split "#RRGGBB@0.55" / "#RRGGBB" into (hex, opacity|None)."""
    spec = str(spec or "")
    if "@" in spec:
        color, _, alpha = spec.rpartition("@")
        try:
            return (color or "#000000"), float(alpha)
        except ValueError:
            return spec, None
    return spec, None


def _hex_to_ass(color: str, opacity=None) -> str:
    """ASS colour; when opacity (0..1, 1=opaque) is given, override the AA channel."""
    base = _hex_to_ass_bgr(color)
    if opacity is None:
        return base
    a = max(0, min(255, round((1.0 - float(opacity)) * 255)))
    # base is "&HAABBGGRR"; replace the leading AA byte, keep BBGGRR.
    return f"&H{a:02X}{base[4:]}".upper()


def _group_words_by_splitting(words: list, splitting: str = "20letters", words_per_phrase: int = 4) -> list[list]:
    """Group words into phrases according to 2short.ai character length or word count."""
    sp = str(splitting).lower().replace(" ", "")
    if sp in ("oneword", "1word", "single"):
        max_chars = 0
        max_words = 1
    elif "10" in sp:
        max_chars = 10
        max_words = 6
    elif "15" in sp:
        max_chars = 15
        max_words = 7
    elif "20" in sp:
        max_chars = 20
        max_words = 8
    elif "25" in sp:
        max_chars = 25
        max_words = 9
    elif "30" in sp:
        max_chars = 30
        max_words = 10
    elif sp == "none":
        max_chars = 48
        max_words = 12
    else:
        max_chars = 22
        max_words = words_per_phrase or 4

    groups = []
    cur = []
    cur_len = 0
    for w in words:
        txt = (getattr(w, "text", "") or "").strip()
        cur.append(w)
        cur_len += len(txt) + 1
        ends_punct = txt.endswith((".", "!", "?", ":", ";"))
        if ends_punct or len(cur) >= max_words or (max_chars > 0 and cur_len >= max_chars):
            groups.append(cur)
            cur = []
            cur_len = 0
    if cur:
        groups.append(cur)
    return groups


def build_ass(
    segments: list[Segment],
    *,
    clip_start: float,
    clip_end: float,
    mode: str = "karaoke",
    font_name: Optional[str] = None,
    font_size: int = 74,
    primary_color: str = "#FFFFFF",
    highlight_color: str = "#00FF66",
    outline_color: str = "#000000",
    outline_w: int = 5,
    shadow: int = 2,
    margin_v: int = 420,
    margin_l: int = 60,
    margin_r: int = 60,
    alignment: int = 2,
    words_per_phrase: int = 4,
    text_transform: str = "upper",
    box: bool = False,
    box_color: str = "",
    box_padding: int = -1,
    subtitles_enabled: bool = True,
    splitting: str = "20letters",
    highlight_type: str = "current",
    transition: str = "word_bounce",
    bounce_intensity: float = 1.0,
    word_reveal: bool = False,
    words_override: Optional[list] = None,
    aspect: Optional[str] = None,
) -> str:
    font_name = font_name or config.SUBTITLE_FONT_NAME
    # PlayRes follows the render aspect; width stays 1080, so margins/font sizes
    # stay in the same pixel space. margin_v is clamped to the canvas height.
    play_w, play_h = resolve_canvas(aspect)
    # Per-word edits from the editor: `words_override` is a list of
    # {i, text?, highlight?, color?} keyed by the 0-based word index WITHIN the
    # clip window (same order as GET /api/clips/{id}/transcript). Timing is
    # never touched. A word's explicit `color` wins over `highlight`; the latter
    # uses the subtitle accent colour (`highlight_color`, fallback #FFD400).
    _hl_ass = _hex_to_ass_bgr6(highlight_color or "#FFD400")
    _overrides: dict[int, dict] = {}
    if words_override:
        for entry in words_override:
            if not isinstance(entry, dict):
                continue
            try:
                idx = int(entry["i"])
            except (KeyError, TypeError, ValueError):
                continue
            if idx < 0:
                continue
            spec: dict = {}
            if isinstance(entry.get("text"), str):
                spec["text"] = entry["text"]
            if entry.get("highlight") is True and _hl_ass:
                spec["color"] = _hl_ass
            if isinstance(entry.get("color"), str):
                explicit = _hex_to_ass_bgr6(entry["color"])
                if explicit:
                    spec["color"] = explicit
            if spec:
                _overrides[idx] = spec
    _overrides_by_word: dict[int, dict] = {}
    if _overrides:
        _i = 0
        for _seg in segments:
            if _seg.end <= clip_start or _seg.start >= clip_end:
                continue
            for _w in _seg.words:
                if _w.end <= clip_start or _w.start >= clip_end:
                    continue
                if _i in _overrides:
                    _overrides_by_word[id(_w)] = _overrides[_i]
                _i += 1

    _default_ass = _hex_to_ass_bgr(primary_color)

    def _word_text(w) -> str:
        spec = _overrides_by_word.get(id(w))
        if spec and "text" in spec:
            return spec["text"]
        return getattr(w, "text", "")

    def _decorate(w, cleaned: str) -> str:
        """Wrap a cleaned word in an ASS colour override, then restore default."""
        spec = _overrides_by_word.get(id(w))
        color = spec.get("color") if spec else None
        return f"{{\\c{color}}}{cleaned}{{\\c{_default_ass}}}" if color else cleaned

    def _seg_has_override(seg) -> bool:
        return any(id(w) in _overrides_by_word for w in (seg.words or [])
                   if w.end > clip_start and w.start < clip_end)

    def xf(t: str) -> str:
        return t.upper() if text_transform == "upper" else t
    # BorderStyle 3 = opaque box behind text. libass fills that box with
    # OutlineColour, so the user's box colour goes into OutlineColour and the
    # Outline size becomes the box padding.
    border_style = 3 if box else 1
    if box:
        fill_hex, fill_alpha = _split_color_alpha(box_color or outline_color)
        outline_ass = _hex_to_ass(fill_hex, fill_alpha)
        outline_n = box_padding if box_padding is not None and box_padding >= 0 else outline_w
    else:
        outline_ass = _hex_to_ass_bgr(outline_color)
        outline_n = outline_w
    # Manual horizontal placement: clamp so a bad payload can never push the
    # subtitle off-canvas or produce an invalid ASS style.
    margin_l = max(0, min(1080, int(margin_l)))
    margin_r = max(0, min(1080, int(margin_r)))
    margin_v = max(0, min(play_h, int(margin_v)))
    alignment = max(1, min(9, int(alignment)))
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {play_w}
PlayResY: {play_h}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{font_size},{_hex_to_ass_bgr(primary_color)},&H000000FF,{outline_ass},&H64000000,-1,0,0,0,100,100,0,0,{border_style},{outline_n},{shadow},{alignment},{margin_l},{margin_r},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    if not subtitles_enabled:
        return header

    events: list[str] = []

    def emit(start: float, end: float, text: str, *, raw: bool = False) -> None:
        if end <= start:
            end = start + 0.05
        payload = text if raw else _clean_sub_text(xf(text))
        events.append(
            f"Dialogue: 0,{_ass_timestamp(start)},{_ass_timestamp(end)},Default,,0,0,0,,{payload}"
        )

    for seg in segments:
        if seg.end <= clip_start or seg.start >= clip_end:
            continue
        # Fallback: karaoke needs per-word timings; if a segment has none, emit
        # the plain line instead of silently producing no subtitle at all.
        if mode == "karaoke" and seg.words:
            groups = _group_words_by_splitting(seg.words, splitting=splitting, words_per_phrase=words_per_phrase)
            for phrase in groups:
                _emit_karaoke(emit, phrase, clip_start, highlight_color, primary_color, xf,
                              highlight_type=highlight_type, transition=transition,
                              bounce_intensity=bounce_intensity,
                              word_reveal=word_reveal, text_for=_word_text,
                              decorate=_decorate)
        elif seg.text and seg.text.strip():
            start = max(seg.start, clip_start) - clip_start
            end = min(seg.end, clip_end) - clip_start
            if mode != "karaoke" and seg.words and _seg_has_override(seg):
                # Line mode still honors per-word edits when present: rebuild the
                # line from its words so a highlight/colour lands on the target.
                body = " ".join(
                    _decorate(w, xf(_clean_sub_text(_word_text(w))))
                    for w in seg.words
                    if w.end > clip_start and w.start < clip_end
                )
                emit(start, end, body, raw=True)
            else:
                emit(start, end, seg.text)

    # Never ship an ASS with zero events (subtitles would silently not appear).
    if not events:
        log.warning("Tidak ada subtitle untuk window %.1f-%.1fs (segmen kosong?)",
                    clip_start, clip_end)

    return header + "\n".join(events) + "\n"


def _emit_karaoke(emit, phrase, clip_start: float, highlight: str, primary: str, xf=None,
                  highlight_type: str = "current", transition: str = "word_bounce",
                  bounce_intensity: float = 1.0,
                  word_reveal: bool = False, text_for=None, decorate=None) -> None:
    hi = _hex_to_ass_bgr(highlight)
    pr = _hex_to_ass_bgr(primary)
    xf = xf or (lambda t: t)
    text_for = text_for or (lambda w: w.text)
    decorate = decorate or (lambda w, cleaned: cleaned)
    n = len(phrase)

    def _t(w) -> str:
        # Clean + transform the word, then apply any per-word colour override.
        return decorate(w, xf(_clean_sub_text(text_for(w))))

    t_mode = str(transition or "none").lower()
    bi = max(0.0, min(2.0, float(bounce_intensity)))
    is_line = t_mode.startswith("sub")
    # Line-level transitions scale the whole phrase: the tag is emitted once at
    # the start of the line and applies until it is reset at the end.
    line_prefix = line_reset = ""
    if bi <= 0.01 or t_mode == "none":
        anim_pop = anim_reset = ""
    elif is_line:
        s = round(100 + 12 * bi)
        if "slide" in t_mode:
            line_prefix = f"{{\\fscy{s}\\t(0,160,\\fscy100)}}"
            line_reset = r"{\fscy100}"
        else:
            line_prefix = f"{{\\fscx{s}\\fscy{s}\\t(0,180,\\fscx100\\fscy100)}}"
            line_reset = r"{\fscx100\fscy100}"
        anim_pop = anim_reset = ""
    elif "bounce" in t_mode:
        s1 = round(100 + 14 * bi)
        s2 = round(100 + 28 * bi)
        anim_pop = f"{{\\fscx{s1}\\fscy{s1}\\t(0,80,\\fscx{s2}\\fscy{s2})\\t(80,180,\\fscx100\\fscy100)}}"
        anim_reset = r"{\fscx100\fscy100}"
    elif "pop" in t_mode:
        s2 = round(100 + 32 * bi)
        anim_pop = f"{{\\fscx{s2}\\fscy{s2}\\t(0,140,\\fscx100\\fscy100)}}"
        anim_reset = r"{\fscx100\fscy100}"
    elif "slide" in t_mode:
        sx = round(100 - 8 * bi)
        sy = round(100 + 22 * bi)
        anim_pop = f"{{\\fscx{sx}\\fscy{sy}\\t(0,150,\\fscx100\\fscy100)}}"
        anim_reset = r"{\fscx100\fscy100}"
    else:
        # "none" must not animate at all.
        anim_pop = anim_reset = ""

    hl_mode = str(highlight_type or "current").lower()
    anim_tags = anim_pop[1:-1] if anim_pop else ""

    for i, word in enumerate(phrase):
        w_start = max(word.start, clip_start) - clip_start
        next_start = phrase[i + 1].start if i + 1 < n else word.end
        w_end = next_start - clip_start
        if w_end <= w_start:
            w_end = w_start + 0.15

        active_raw = _t(word)

        if hl_mode == "none":
            # No highlight colour; only the active word may animate.
            parts = []
            for j, w in enumerate(phrase):
                if word_reveal and j > i:
                    continue
                w_txt = _t(w)
                if j == i and anim_pop:
                    parts.append(f"{anim_pop}{w_txt}{anim_reset}")
                else:
                    parts.append(w_txt)
            body = " ".join(parts)

        elif hl_mode == "upto":
            # Every word up to (and including) the active one is highlighted.
            parts = []
            for j, w in enumerate(phrase):
                if word_reveal and j > i:
                    continue
                w_txt = _t(w)
                if j < i:
                    parts.append(f"{{\\c{hi}}}{w_txt}{{\\c{pr}}}")
                elif j == i:
                    parts.append(f"{anim_pop}{{\\c{hi}}}{w_txt}{anim_reset}{{\\c{pr}}}")
                else:
                    parts.append(f"{{\\c{pr}}}{w_txt}")
            body = " ".join(parts)

        elif hl_mode == "background":
            # Filled pill behind the active word: widen its outline and paint the
            # outline (3rd colour) with the highlight. \r restores the style, and
            # line_prefix is re-applied so a line-level transition keeps running.
            parts = []
            for j, w in enumerate(phrase):
                if word_reveal and j > i:
                    continue
                w_txt = _t(w)
                if j == i:
                    pill = f"{{\\bord24\\3c{hi}\\shad0{anim_tags}}}"
                    parts.append(f"{pill}{w_txt}{{\\r}}{line_prefix}")
                else:
                    parts.append(w_txt)
            body = " ".join(parts)

        else:  # "current"
            before = " ".join(_t(w) for w in phrase[:i])
            active = f"{anim_pop}{{\\c{hi}}}{active_raw}{anim_reset}{{\\c{pr}}}"
            if word_reveal:
                body = (before + " " if before else "") + active
            else:
                after = " ".join(_t(w) for w in phrase[i + 1:])
                body = (before + " " if before else "") + active + (" " + after if after else "")

        line = (line_prefix + body + line_reset) if is_line else body
        emit(w_start, w_end, line, raw=True)


# ---- Filter chain ---------------------------------------------------------

def build_audio_filter(
    *,
    has_source_audio: bool,
    bgm_index: int,
    bgm_volume: float = 0.18,
    duck: bool = False,
    loudnorm: str = "",
) -> str:
    """Build the audio side of `-filter_complex`, ending in `[aout]`.

    `bgm_index` is the ffmpeg input index of the (looped) BGM file; the caller
    maps `[aout]`. Pure string builder so it is unit-testable without ffmpeg.

    - duck=False: plain `amix` of voice + BGM at `bgm_volume`.
    - duck=True: `sidechaincompress` ducks the BGM under the voice, then amix.
    - no source audio: BGM only (bounded by `-shortest` on the output).
    """
    vol = max(0.0, min(1.0, float(bgm_volume)))
    src = f"[{bgm_index}:a]"
    final = "[amixed]" if loudnorm else "[aout]"
    if has_source_audio and duck:
        graph = (
            f"{src}volume={vol:g}[bg];"
            f"[bg][0:a]sidechaincompress=threshold=0.05:ratio=8:attack=5:release=250[bgd];"
            f"[0:a][bgd]amix=inputs=2:duration=first:dropout_transition=0{final}"
        )
    elif has_source_audio:
        graph = (
            f"{src}volume={vol:g}[bg];"
            f"[0:a][bg]amix=inputs=2:duration=first:dropout_transition=0{final}"
        )
    else:
        graph = f"{src}volume={vol:g}{final}"
    if loudnorm:
        graph += f";[amixed]{loudnorm}[aout]"
    return graph


def _build_motion_zoompan(
    preset: str, intensity: float, duration: float, tw: int, th: int,
) -> str:
    """Build an FPS-normalized FFmpeg zoompan expression for kinetic camera motion."""
    frames = max(1, int(duration * 30))
    amp = max(0.25, min(2.5, float(intensity)))
    x_expr = "iw/2-(iw/zoom/2)"
    y_expr = "ih/2-(ih/zoom/2)"

    if preset == "ken_burns":
        delta = 0.14 * amp
        z = f"min(1.0+{delta:.4f}*on/{frames},{1.0 + delta:.4f})"
    elif preset == "pulse":
        base_z = 1.0 + 0.02 * amp
        swing = 0.10 * amp
        z = f"{base_z:.4f}+{swing:.4f}*(0.5-0.5*cos(2*PI*on/120))"
    elif preset == "drift":
        z = f"{1.0 + 0.12 * amp:.4f}"
        span = max(90, frames)
        x_expr = f"(iw-iw/zoom)*(0.5+0.42*sin(2*PI*on/{span}))"
        y_expr = f"(ih-ih/zoom)*(0.5+0.25*cos(2*PI*on/{span}))"
    else:  # "punch_in"
        punch = 0.12 * amp
        kick = 0.05 * amp
        z = f"1.0+{punch:.4f}*min(1,on/18)+{kick:.4f}*(0.5-0.5*cos(2*PI*on/180))"

    return (
        f"[base]fps=30,zoompan=z='{z}':d=1:x='{x_expr}':y='{y_expr}'"
        f":s={tw}x{th}:fps=30,trim=duration={duration:.3f},setpts=PTS-STARTPTS[vz]"
    )


def build_filter_chain(
    info: VideoInfo,
    ass_filename: str,
    *,
    overlay_index: Optional[int] = None,
    watermark_index: Optional[int] = None,
    watermark_cfg: Optional[dict] = None,
    display_seconds: float = 3.0,
    duration: float = 0.0,
    dynamic_zoom: bool = False,
    motion_preset: Optional[str] = None,
    motion_intensity: float = 1.0,
    hook_animation: str = "pop",
    progress_bar: str = "none",
    progress_bar_color: str = "#00FF66",
    face_center_expr: Optional[str] = None,
    background_blur: int = 20,
    layout_mode: str = "portrait",
    pan_x: Optional[float] = None,
    aspect: Optional[str] = None,
) -> str:
    tw, th = resolve_canvas(aspect)
    is_vertical = info.height >= info.width
    mode = layout_mode if layout_mode in ("background", "landscape", "portrait", "split") else "portrait"

    if mode == "landscape":
        # Whole source frame at its native ratio, letterboxed on a black
        # canvas of the target size (no crop, no background fill).
        base = (
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=decrease,"
            f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[base]"
        )
    elif mode == "background":
        # Blurred full-bleed copy of the source behind the whole frame.
        blur = f",boxblur={int(background_blur)}:2" if background_blur and background_blur > 0 else ""
        base = (
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=increase,"
            f"crop={tw}:{th}{blur},eq=brightness=-0.08[bg];"
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[base]"
        )
    elif mode == "split" and not is_vertical:
        # Two-speaker up/down split: left half -> top, right half -> bottom,
        # each scaled to fill a full-width band half the target height, then
        # stacked into the target canvas.
        half = th // 2
        base = (
            f"[0:v]crop=iw/2:ih:0:0,scale={tw}:{half},setsar=1[top];"
            f"[0:v]crop=iw/2:ih:iw/2:0,scale={tw}:{half},setsar=1[bot];"
            f"[top][bot]vstack=inputs=2[base]"
        )
    elif is_vertical:
        base = (
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=increase,"
            f"crop={tw}:{th},setsar=1[base]"
        )
    elif face_center_expr:
        # Face-tracking reframe: scale the source to full target height (so a
        # tw-wide vertical window always fits), then slide that window
        # horizontally to follow the speaker's face. crop x =
        # center_ratio * (scaled_width - tw).
        crop_x = f"({face_center_expr})*(iw-{tw})"
        base = (
            f"[0:v]scale=-2:{th},setsar=1[scl];"
            f"[scl]crop={tw}:{th}:x='{crop_x}':y=0[base]"
        )
    elif pan_x is not None:
        # Manual horizontal pan: -1 = left edge, 0 = center, +1 = right edge.
        ratio = (max(-1.0, min(1.0, float(pan_x))) + 1.0) / 2.0
        crop_x = f"{ratio:.4f}*(iw-{tw})"
        base = (
            f"[0:v]scale=-2:{th},setsar=1[scl];"
            f"[scl]crop={tw}:{th}:x='{crop_x}':y=0[base]"
        )
    else:
        base = (
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=increase,"
            f"crop={tw}:{th},setsar=1[base]"
        )

    # Kinetic camera motion (zoompan works on the already-sized [base] stream).
    effective_motion = (
        str(motion_preset).lower()
        if motion_preset is not None
        else ("punch_in" if dynamic_zoom else "none")
    )
    if effective_motion not in ("none", "punch_in", "ken_burns", "pulse", "drift"):
        effective_motion = "punch_in" if dynamic_zoom else "none"
    if effective_motion != "none" and duration > 0:
        zoom_expr = _build_motion_zoompan(effective_motion, motion_intensity, duration, tw, th)
        chain = f"{base};{zoom_expr};[vz]subtitles={ass_filename}[vsub]"
    else:
        chain = f"{base};[base]subtitles={ass_filename}[vsub]"

    curr_v = "vsub"
    if overlay_index is not None:
        h_anim = str(hook_animation or "pop").lower()
        ds = max(0.35, float(display_seconds))
        fade_out_st = max(0.35, ds - 0.35)
        if h_anim == "none":
            ov_filter = f"[{overlay_index}:v]format=rgba[ov]"
            ov_xy = "x=0:y=0"
        else:
            ov_filter = (
                f"[{overlay_index}:v]format=rgba,"
                f"fade=t=in:st=0:d=0.30:alpha=1,"
                f"fade=t=out:st={fade_out_st:.2f}:d=0.35:alpha=1[ov]"
            )
            if h_anim == "slide_up":
                ov_xy = "x=0:y='if(lt(t,0.35),70*pow(1-t/0.35,2),0)'"
            elif h_anim == "slide_down":
                ov_xy = "x=0:y='if(lt(t,0.35),-70*pow(1-t/0.35,2),0)'"
            elif h_anim == "pop":
                ov_xy = "x=0:y='if(lt(t,0.28),-24*pow(1-t/0.28,2)*cos(10*t),0)'"
            else:  # "fade"
                ov_xy = "x=0:y=0"
        chain += (
            f";{ov_filter};"
            f"[{curr_v}][ov]overlay={ov_xy}:enable='between(t,0,{ds:.2f})'[v_ov]"
        )
        curr_v = "v_ov"

    if watermark_index is not None and watermark_cfg:
        wm_type = str(watermark_cfg.get("type") or "image").lower()
        pos = watermark_cfg.get("position", "tr")
        w_px = max(20, min(600, int(watermark_cfg.get("width", 120))))
        opacity = max(0.05, min(1.0, float(watermark_cfg.get("opacity", 0.8))))
        margin = max(0, min(300, int(watermark_cfg.get("margin", 36))))
        if pos == "tl":
            x_expr, y_expr = str(margin), str(margin)
        elif pos == "bl":
            x_expr, y_expr = str(margin), f"H-h-{margin}"
        elif pos == "br":
            x_expr, y_expr = f"W-w-{margin}", f"H-h-{margin}"
        else:  # "tr" default
            x_expr, y_expr = f"W-w-{margin}", str(margin)
        if wm_type == "text":
            chain += (
                f";[{watermark_index}:v]format=rgba,"
                f"colorchannelmixer=aa={opacity:.2f}[wm];"
                f"[{curr_v}][wm]overlay={x_expr}:{y_expr}[v_wm]"
            )
        else:
            chain += (
                f";[{watermark_index}:v]scale={w_px}:-1,format=rgba,"
                f"colorchannelmixer=aa={opacity:.2f}[wm];"
                f"[{curr_v}][wm]overlay={x_expr}:{y_expr}[v_wm]"
            )
        curr_v = "v_wm"

    pb_pos = str(progress_bar or "none").lower()
    if pb_pos in ("top", "bottom") and duration > 0:
        pb_hex = re.sub(r"[^0-9a-fA-F]", "", str(progress_bar_color or ""))
        if len(pb_hex) != 6:
            pb_hex = "00FF66"
        bar_h = 10
        y_pb = 0 if pb_pos == "top" else (th - bar_h)
        chain += (
            f";[{curr_v}]drawbox=x=0:y={y_pb}:w={tw}:h={bar_h}:color=black@0.35:t=fill[v_pbg];"
            f"color=c=0x{pb_hex}:s={tw}x{bar_h}:r=30:d={duration:.3f},format=rgba[pbar];"
            f"[v_pbg][pbar]overlay=x='-w+w*min(1,t/{duration:.3f})':y={y_pb}:shortest=1[v_pb]"
        )
        curr_v = "v_pb"

    chain += f";[{curr_v}]null[v]"
    return chain


def _prepare_watermark(watermark_cfg: dict, work_dir: Path) -> Optional[Path]:
    wm_type = str(watermark_cfg.get("type") or "image").lower()
    work_dir.mkdir(parents=True, exist_ok=True)
    wm_file = work_dir / "watermark.png"
    if wm_type == "text":
        text = str(watermark_cfg.get("text") or "").strip()[:80]
        if not text:
            return None
        from PIL import Image, ImageDraw
        from app.media.overlay import _load_font, parse_color

        font_size = max(14, min(160, int(watermark_cfg.get("font_size") or 36)))
        font_path = resolve_font_path(
            None, watermark_cfg.get("font_name") or "Montserrat", 700
        )
        font = _load_font(font_path, font_size)
        color = parse_color(watermark_cfg.get("color") or "#FFFFFF")

        dummy = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
        dummy_draw = ImageDraw.Draw(dummy)
        bbox = dummy_draw.textbbox((0, 0), text, font=font)
        tw = max(1, bbox[2] - bbox[0])
        th = max(1, bbox[3] - bbox[1])
        pad = 10
        img = Image.new("RGBA", (tw + pad * 2 + 4, th + pad * 2 + 4), (0, 0, 0, 0))
        ox = pad - bbox[0]
        oy = pad - bbox[1]
        draw = ImageDraw.Draw(img)
        draw.text((ox + 2, oy + 2), text, font=font, fill=(0, 0, 0, 150))
        draw.text((ox, oy), text, font=font, fill=color)
        img.save(wm_file, format="PNG")
        return wm_file

    raw = watermark_cfg.get("image_data") or watermark_cfg.get("image_path")
    if not raw:
        return None
    if str(raw).startswith("data:"):
        import base64
        _, b64 = str(raw).split(",", 1) if "," in str(raw) else ("", str(raw))
        wm_file.write_bytes(base64.b64decode(b64))
        return wm_file
    p = Path(raw)
    if p.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        log.warning("Watermark image_path ditolak (ekstensi tidak diizinkan): %s", raw)
        return None
    try:
        resolved = p.resolve()
        allowed_roots = (config.DATA_DIR.resolve(), (config.REPO_ROOT / "assets").resolve())
        if not any(resolved.is_relative_to(root) for root in allowed_roots):
            log.warning("Watermark image_path ditolak (di luar direktori yang diizinkan): %s", raw)
            return None
    except OSError:
        return None
    if resolved.is_file():
        shutil.copyfile(resolved, wm_file)
        return wm_file
    return None


def _overlay_config(template: Optional[dict], hook_text: str) -> Optional[dict]:
    """Build the overlay config dict from a template + hook text."""
    if not hook_text and not template:
        return None
    hook = (template or {}).get("hook", {}) if template else {}
    cfg = {
        "text": hook_text or hook.get("sample_text", ""),
        "font_size": int(hook.get("font_size", 64)),
        "font_color": hook.get("font_color", "#FFFFFF"),
        "highlight_color": hook.get("highlight_color", "#00FF66"),
        "box": bool(hook.get("box", True)),
        "box_color": hook.get("box_color", "#000000@0.55"),
        "box_radius": int(hook.get("box_radius", 18)),
        "box_border_w": int(hook.get("box_border_w", 18)),
        "stroke_w": int(hook.get("stroke_w", 0)),
        "stroke_color": hook.get("stroke_color", "#000000"),
        "shadow_x": int(hook.get("shadow_x", 0)),
        "shadow_y": int(hook.get("shadow_y", 0)),
        "shadow_color": hook.get("shadow_color", "#000000@0.6"),
        "x": hook.get("x", "(w-text_w)/2"),
        "y": hook.get("y", "h*0.12"),
        "letter_spacing": int(hook.get("letter_spacing", 0)),
        "rotate": float(hook.get("rotate", 0.0)),
        "max_line_chars": int(hook.get("max_line_chars", 20)),
        "max_lines": int(hook.get("max_lines", 3)),
        "font_path": resolve_font_path(hook.get("font_path"), hook.get("font_name"),
                                       hook.get("font_weight")),
    }
    return cfg


def _clamp_pan_x(value) -> Optional[float]:
    """Normalize a manual pan value to [-1, 1]; None/NaN-ish input -> None."""
    if value is None:
        return None
    try:
        return max(-1.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return None


def clamp_segment_ranges(ranges: Optional[list[dict]], duration: float) -> list[dict]:
    """Clamp [{start_s, end_s}] ranges to [0, duration]; drop empty/invalid ones.

    Out-of-range segments are clamped instead of raising so a bad edit never
    crashes a render (the API validates harder at the boundary).
    """
    out: list[dict] = []
    for r in ranges or []:
        try:
            s = max(0.0, float(r["start_s"]))
            e = float(r["end_s"])
        except (KeyError, TypeError, ValueError):
            continue
        if duration and duration > 0:
            s = min(s, duration)
            e = min(e, duration)
        if e - s >= 0.05:
            out.append({"start_s": s, "end_s": e})
    return out


def rebase_segments(transcript: list[Segment], ranges: list[dict]) -> list[Segment]:
    """Remap transcript segments/words from source time to a joined timeline.

    `ranges` are ordered source-time windows (as joined by the concat step); each
    window's words are shifted by the cumulative duration of the windows before
    it. Word order (hence `words_override.i`) is preserved.
    """
    out: list[Segment] = []
    offset = 0.0
    for r in ranges:
        rs, re_ = r["start_s"], r["end_s"]
        for seg in transcript:
            if seg.end <= rs or seg.start >= re_:
                continue
            words = []
            for w in (seg.words or []):
                if w.end <= rs or w.start >= re_:
                    continue
                words.append(Word(
                    max(0.0, w.start - rs) + offset,
                    max(0.0, min(w.end, re_) - rs) + offset,
                    getattr(w, "text", ""),
                ))
            out.append(Segment(
                start=max(0.0, seg.start - rs) + offset,
                end=max(0.0, min(seg.end, re_) - rs) + offset,
                text=seg.text,
                words=words,
            ))
        offset += (re_ - rs)
    return out


def _concat_segment_ranges(source: Path, ranges: list[dict], work_dir: Path,
                           info: VideoInfo, *, token=None) -> Path:
    """Trim each range from `source` and join them (in order) into one file.

    Single ffmpeg pass: one `-ss/-t` input per range plus a `concat` filter.
    Streams are normalised (scale/pad/sar/fps) so differing seek points still
    concatenate cleanly. Audio is joined too when the source has it.
    """
    n = len(ranges)
    # libx264 + yuv420p needs even dimensions.
    w = info.width - (info.width % 2)
    h = info.height - (info.height % 2)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    for r in ranges:
        cmd += ["-ss", f"{r['start_s']:.3f}",
                "-t", f"{r['end_s'] - r['start_s']:.3f}", "-i", str(source)]
    parts: list[str] = []
    for i in range(n):
        parts.append(
            f"[{i}:v]setpts=PTS-STARTPTS,scale={w}:{h}:"
            f"force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30[v{i}]"
        )
        if info.has_audio:
            parts.append(f"[{i}:a]asetpts=PTS-STARTPTS[a{i}]")
    if info.has_audio:
        concat_in = "".join(f"[v{i}][a{i}]" for i in range(n))
        parts.append(f"{concat_in}concat=n={n}:v=1:a=1[vout][aout]")
    else:
        concat_in = "".join(f"[v{i}]" for i in range(n))
        parts.append(f"{concat_in}concat=n={n}:v=1:a=0[vout]")

    out = work_dir / "combined_source.mp4"
    cmd += ["-filter_complex", ";".join(parts), "-map", "[vout]"]
    if info.has_audio:
        cmd += ["-map", "[aout]"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p"]
    if info.has_audio:
        cmd += ["-c:a", "aac", "-b:a", "192k"]
    cmd += ["-f", "mp4", str(out)]

    if token is not None:
        from app.cancel import run as _run
        proc = _run(cmd, token=token, timeout=1200)
    else:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1200)
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        raise RenderError(f"Gagal menggabungkan segmen klip: {proc.stderr.strip()[-500:]}")
    return out


def render_clip(
    source: Path,
    segments: list[Segment],
    *,
    start: float,
    end: float,
    out_path: Path,
    work_dir: Path,
    hook_text: str = "",
    subtitle_mode: str = "karaoke",
    template: Optional[dict] = None,
    info: Optional[VideoInfo] = None,
    audio: Optional[dict] = None,
    token=None,
    clip_segments: Optional[list[dict]] = None,
) -> Path:
    if token is not None:
        token.check()
    # Multi-segment clip: cut each range out of the source, join them in order,
    # then run the existing single-span pipeline over that combined file. The
    # transcript is rebased to the joined timeline so subtitles stay aligned.
    face_tracking_disabled = False
    if clip_segments:
        info = info or probe_video(source, token=token)
        ranges = clamp_segment_ranges(clip_segments, info.duration)
        if ranges:
            source = _concat_segment_ranges(source, ranges, work_dir, info, token=token)
            if segments:
                segments = rebase_segments(segments, ranges)
            start = 0.0
            end = sum(r["end_s"] - r["start_s"] for r in ranges)
            info = None  # re-probe the combined file
            face_tracking_disabled = True
    info = info or probe_video(source, token=token)
    duration = max(0.5, end - start)
    sub_cfg = (template or {}).get("subtitle", {}) if template else {}
    vid_cfg = (template or {}).get("video", {}) if template else {}
    # Canvas aspect (9:16 default, 4:5 IG feed, 1:1 square). Bad values are
    # rejected at the API boundary; here a stray value fails the render loudly.
    aspect = vid_cfg.get("aspect")
    target_w, target_h = resolve_canvas(aspect)

    # Subtitles (ASS) + font resolution. The user's font CHOICE (font_name) is
    # honored by mapping it to a real font file; fontsdir is then derived from
    # that file so libass can always resolve it.
    sub_font_name = sub_cfg.get("font_name", config.SUBTITLE_FONT_NAME)
    font_path = resolve_font_path(sub_cfg.get("font_path"), sub_font_name,
                                  sub_cfg.get("font_weight"))
    fontsdir = str(Path(font_path).parent) if font_path else None
    # Use the resolved file's real internal family name for the ASS Style so
    # libass matches the exact file (falls back to the configured name).
    ass_font_name = _internal_font_name(font_path) if font_path else sub_font_name
    ass_path = work_dir / f"clip_{start:.0f}_{end:.0f}.ass"
    subtitles_enabled = bool(sub_cfg.get("subtitles_enabled", sub_cfg.get("enabled", True)))
    ass_doc = build_ass(
        segments, clip_start=start, clip_end=end, mode=subtitle_mode,
        font_name=ass_font_name,
        font_size=int(sub_cfg.get("font_size", 74)),
        primary_color=sub_cfg.get("font_color", "#FFFFFF"),
        highlight_color=sub_cfg.get("highlight_color", "#00FF66"),
        outline_color=sub_cfg.get("outline_color", "#000000"),
        outline_w=int(sub_cfg.get("outline_w", 5)),
        shadow=int(sub_cfg.get("shadow", 2)),
        margin_v=int(sub_cfg.get("margin_v", 420)),
        margin_l=int(sub_cfg.get("margin_l", 60)),
        margin_r=int(sub_cfg.get("margin_r", 60)),
        alignment=int(sub_cfg.get("alignment", 2)),
        words_per_phrase=int(sub_cfg.get("words_per_phrase", 4)),
        text_transform=sub_cfg.get("text_transform", "upper"),
        box=bool(sub_cfg.get("box", False)),
        box_color=str(sub_cfg.get("box_color", "") or ""),
        box_padding=int(sub_cfg.get("box_padding", -1)),
        subtitles_enabled=subtitles_enabled,
        splitting=str(sub_cfg.get("splitting", "20letters")),
        highlight_type=str(sub_cfg.get("highlight_type", "current")),
        transition=str(sub_cfg.get("transition", "word_bounce")),
        bounce_intensity=float(1.0 if sub_cfg.get("bounce_intensity") is None else sub_cfg.get("bounce_intensity")),
        word_reveal=bool(sub_cfg.get("word_reveal", False)),
        words_override=sub_cfg.get("words_override"),
        aspect=aspect,
    )
    ass_path.write_text(ass_doc, encoding="utf-8")

    # Hook overlay PNG (Pillow).
    overlay_path: Optional[Path] = None
    overlay_cfg = _overlay_config(template, hook_text)
    if overlay_cfg and overlay_cfg.get("text"):
        try:
            png = render_overlay(overlay_cfg, canvas=(target_w, target_h))
            overlay_path = work_dir / f"hook_{start:.0f}_{end:.0f}.png"
            overlay_path.write_bytes(png)
        except Exception as exc:  # noqa: BLE001 — never fail a render for the hook
            log.warning("Hook overlay gagal dirender, dilewati: %s", exc)
            overlay_path = None

    ass_filter_path = str(ass_path).replace("\\", "/").replace(":", "\\:")
    sub_expr = f"'{ass_filter_path}'"
    if fontsdir:
        fd = fontsdir.replace("\\", "/").replace(":", "\\:")
        sub_expr += f":fontsdir='{fd}'"

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(source)]
    overlay_index: Optional[int] = None
    curr_input_idx = 1
    if overlay_path is not None:
        # A single PNG looped as a still image. The input MUST be bounded
        # (`-t` on the image input) or ffmpeg keeps looping forever and the
        # graph hangs when combined with +faststart.
        cmd += ["-loop", "1", "-t", f"{duration:.3f}", "-i", str(overlay_path)]
        overlay_index = curr_input_idx
        curr_input_idx += 1

    watermark_index: Optional[int] = None
    watermark_cfg = vid_cfg.get("watermark")
    if watermark_cfg and watermark_cfg.get("enabled"):
        try:
            wm_file = _prepare_watermark(watermark_cfg, work_dir)
            if wm_file and wm_file.is_file():
                cmd += ["-loop", "1", "-t", f"{duration:.3f}", "-i", str(wm_file)]
                watermark_index = curr_input_idx
                curr_input_idx += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("Watermark gagal disiapkan: %s", exc)

    # Optional background music. A missing/unresolvable track is a warning, not
    # a failure: the clip renders without BGM rather than aborting.
    audio_cfg = audio or {}
    bgm_index: Optional[int] = None
    bgm_track = audio_cfg.get("bgm_track")
    if bgm_track:
        bgm_path = resolve_bgm_track(bgm_track)
        if bgm_path is None:
            log.warning("BGM '%s' tidak ditemukan, render tanpa BGM", bgm_track)
        else:
            # Loop short BGM so it covers the whole clip; -shortest bounds it.
            cmd += ["-stream_loop", "-1", "-i", str(bgm_path)]
            bgm_index = curr_input_idx
            curr_input_idx += 1

    # Face-tracking reframe (horizontal sources, portrait crop only).
    face_center_expr: Optional[str] = None
    layout_mode = str(vid_cfg.get("layout_mode", "portrait"))
    if (layout_mode == "portrait" and not (info.height >= info.width)
            and not face_tracking_disabled
            and bool(vid_cfg.get("face_tracking", False))):
        try:
            from app.media.facetrack import track_faces
            ft = track_faces(source, start, end, work_dir / "ft")
            face_center_expr = ft.ffmpeg_center_expr()
            if face_center_expr:
                log.info("Face tracking aktif untuk klip %.0f-%.0fs", start, end)
        except Exception as exc:  # noqa: BLE001
            log.warning("Face tracking gagal, fallback ke crop tengah: %s", exc)

    # Manual horizontal pan (portrait crop only). Clamp to [-1, 1]; face
    # tracking owns the crop window when active, so pan is ignored then.
    pan_x = _clamp_pan_x(vid_cfg.get("pan_x"))
    if face_center_expr or layout_mode != "portrait":
        pan_x = None

    hook_cfg = (template or {}).get("hook", {}) if template else {}
    filter_chain = build_filter_chain(
        info, sub_expr, overlay_index=overlay_index,
        watermark_index=watermark_index,
        watermark_cfg=watermark_cfg if (watermark_index is not None) else None,
        display_seconds=float(hook_cfg.get("display_seconds", 3)),
        duration=duration,
        dynamic_zoom=bool(vid_cfg.get("dynamic_zoom", False)),
        motion_preset=vid_cfg.get("motion_preset"),
        motion_intensity=float(vid_cfg.get("motion_intensity", 1.0)),
        hook_animation=str(hook_cfg.get("animation", "pop")),
        progress_bar=str(vid_cfg.get("progress_bar", "none")),
        progress_bar_color=str(vid_cfg.get("progress_bar_color") or sub_cfg.get("highlight_color") or "#00FF66"),
        face_center_expr=face_center_expr,
        background_blur=int(vid_cfg.get("background_blur", 20)),
        layout_mode=layout_mode,
        pan_x=pan_x,
        aspect=aspect,
    )

    if bgm_index is not None:
        bgm_volume = audio_cfg.get("bgm_volume", config.BGM_DEFAULT_VOLUME)
        try:
            bgm_volume = max(0.0, min(1.0, float(bgm_volume)))
        except (TypeError, ValueError):
            bgm_volume = config.BGM_DEFAULT_VOLUME
        filter_chain += ";" + build_audio_filter(
            has_source_audio=info.has_audio,
            bgm_index=bgm_index,
            bgm_volume=bgm_volume,
            duck=bool(audio_cfg.get("bgm_duck", False)),
            loudnorm=config.AUDIO_LOUDNORM_FILTER,
        )

    cmd += ["-filter_complex", filter_chain, "-map", "[v]"]
    if bgm_index is not None:
        cmd += ["-map", "[aout]"]
    elif info.has_audio:
        if config.AUDIO_LOUDNORM_FILTER:
            cmd += ["-filter:a", config.AUDIO_LOUDNORM_FILTER]
        cmd += ["-map", "0:a?"]
    cmd += [
        "-c:v", "libx264", "-preset", config.X264_PRESET, "-crf", config.X264_CRF,
        "-maxrate", config.X264_MAXRATE, "-bufsize", config.X264_BUFSIZE,
        "-pix_fmt", "yuv420p",
    ]
    if info.has_audio or bgm_index is not None:
        cmd += ["-c:a", "aac", "-b:a", "128k"]
    if bgm_index is not None:
        # The looped BGM would otherwise run forever; bound output to the video.
        cmd += ["-shortest"]
    cmd += ["-threads", str(config.FFMPEG_THREADS)]

    # Atomic output: render to a .part file, then move it into place. The
    # +faststart movflag requires a seekable final container, so we apply it
    # in a fast remux pass AFTER the atomic rename instead of during the
    # (slow) encode — this also keeps the encode from hanging on the moved
    # moov atom while the .part file is still open.
    part_path = out_path.with_suffix(out_path.suffix + ".part")
    cmd += ["-f", "mp4", str(part_path)]

    log.info("Rendering clip %.1f-%.1fs -> %s", start, end, out_path.name)
    try:
        if token is not None:
            from app.cancel import run as _run
            proc = _run(cmd, token=token, timeout=1200)
        else:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1200)
        if proc.returncode != 0:
            raise RenderError(f"ffmpeg render gagal: {proc.stderr.strip()[-500:]}")
        if not part_path.exists() or part_path.stat().st_size == 0:
            raise RenderError("Render menghasilkan file kosong")
        os.replace(part_path, out_path)
    finally:
        if part_path.exists():
            part_path.unlink(missing_ok=True)

    _apply_faststart(out_path, token=token)
    return out_path


def _apply_faststart(path: Path, *, token=None) -> None:
    """Move the moov atom to the front (fast remux, copy only). Best-effort."""
    if token is not None and token.cancelled():
        return
    tmp = path.with_suffix(path.suffix + ".fs")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-i", str(path), "-c", "copy", "-movflags", "+faststart", "-f", "mp4", str(tmp)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if proc.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            os.replace(tmp, path)
    except (subprocess.SubprocessError, OSError) as exc:
        log.warning("faststart remux dilewati: %s", exc)
    finally:
        tmp.unlink(missing_ok=True)


# ---- Silence detection (trim leading/trailing dead air) -------------------

_SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9.]+)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9.]+)")


def parse_silence_spans(stderr: str, *, window_start: float, window_end: float) -> list[tuple[float, float]]:
    """Parse ffmpeg silencedetect output into (start, end) spans on the FILE
    timeline. Timestamps are relative to the `-ss` window start, so we add
    `window_start`. A dangling silence_start is closed at `window_end`."""
    spans: list[tuple[float, float]] = []
    pending: Optional[float] = None
    length = max(0.0, window_end - window_start)
    for line in (stderr or "").splitlines():
        m_start = _SILENCE_START_RE.search(line)
        if m_start:
            pending = float(m_start.group(1))
            continue
        m_end = _SILENCE_END_RE.search(line)
        if m_end and pending is not None:
            spans.append((window_start + pending, window_start + float(m_end.group(1))))
            pending = None
    if pending is not None:
        spans.append((window_start + pending, window_start + length))
    return spans


def detect_silence(
    path: Path,
    window_start: float,
    window_end: float,
    *,
    noise: str = "-35dB",
    min_d: float = 0.35,
    token=None,
) -> list[tuple[float, float]]:
    """Run ffmpeg silencedetect on [window_start, window_end] of `path`.

    Returns spans on the file timeline. Raises RenderError on ffmpeg failure
    so callers can fall back cleanly.
    """
    length = max(0.0, window_end - window_start)
    if length <= 0:
        return []
    cmd = [
        "ffmpeg", "-hide_banner", "-nostats", "-loglevel", "info",
        "-ss", f"{window_start:.3f}", "-t", f"{length:.3f}", "-i", str(path),
        "-af", f"silencedetect=noise={noise}:d={min_d}", "-f", "null", "-",
    ]
    if token is not None:
        from app.cancel import run as _run
        proc = _run(cmd, token=token, timeout=120)
    else:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RenderError(f"silencedetect gagal: {proc.stderr.strip()[-300:]}")
    return parse_silence_spans(proc.stderr, window_start=window_start,
                               window_end=window_end)


def _voiced_bounds(
    file_start: float, file_end: float, spans: list[tuple[float, float]],
) -> Optional[tuple[float, float]]:
    """First and last non-silent instants inside [file_start, file_end].

    None when the whole window is silent.
    """
    clipped = sorted(
        (max(file_start, s), min(file_end, e))
        for s, e in spans if e > file_start and s < file_end
    )
    pos = file_start
    for s, e in clipped:
        if e <= pos:
            continue
        if s > pos:
            break
        pos = max(pos, e)
    voice_start = pos

    pos = file_end
    for s, e in reversed(clipped):
        if s >= pos:
            continue
        if e < pos:
            break
        pos = min(pos, s)
    voice_end = pos

    if voice_start >= file_end or voice_end <= file_start:
        return None
    return voice_start, voice_end


def compute_silence_trim(
    file_start: float, file_end: float,
    spans: list[tuple[float, float]],
    *, margin: float = 0.05, min_duration: float = 3.0,
) -> tuple[float, float, bool, str]:
    """Compute new (start, end) by trimming leading/trailing silence.

    Only trims INWARD (never extends), keeps `margin` seconds of silence on
    each kept edge, and refuses a result shorter than `min_duration`.
    Returns (new_start, new_end, applied, reason).
    """
    bounds = _voiced_bounds(file_start, file_end, spans)
    if bounds is None:
        return file_start, file_end, False, "no_silence"
    voice_start, voice_end = bounds
    new_start = max(file_start, voice_start - margin)
    new_end = min(file_end, voice_end + margin)
    if new_end - new_start < min_duration:
        return file_start, file_end, False, "duration_too_short"
    if new_start - file_start <= 1e-3 and file_end - new_end <= 1e-3:
        return file_start, file_end, False, "no_silence"
    return new_start, new_end, True, "ok"
