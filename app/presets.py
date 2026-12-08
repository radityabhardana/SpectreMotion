"""Built-in hook presets + per-name template loading.

Presets are plain dicts merged over the default template. Named lookup is
path-traversal safe: names are slugified and must resolve inside the
hook_templates directory.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from pathlib import Path
from typing import Optional

from app import config
from app.errors import ValidationError

log = logging.getLogger("spectre.presets")

TEMPLATES_DIR = config.REPO_ROOT / "templates"
_NAME_RE = re.compile(r"[^a-z0-9_-]")

DEFAULT_HOOK_TEMPLATE = {
    "name": "Default Hook",
    "hook": {
        "font_size": 64, "font_color": "#FFFFFF", "highlight_color": "#00FF66",
        "box": True, "box_color": "#000000@0.55", "box_radius": 18,
        "box_border_w": 18, "stroke_w": 0, "stroke_color": "#000000",
        "shadow_x": 0, "shadow_y": 0, "shadow_color": "#000000@0.6",
        "x": "(w-text_w)/2", "y": "h*0.12", "display_seconds": 3,
        "max_line_chars": 20, "max_lines": 3, "letter_spacing": 0, "rotate": 0,
    },
    "subtitle": {
        "mode": "karaoke", "font_name": "DejaVu Sans Bold", "font_size": 74,
        "font_color": "#FFFFFF", "highlight_color": "#00FF66",
        "outline_color": "#000000", "margin_v": 420, "words_per_phrase": 4,
    },
    "video": {"background_blur": 20, "overlay_enabled": True, "width": 1080, "face_tracking": True, "dynamic_zoom": True},
}

# 5 built-in presets (parity with the reference project).
PRESETS: dict[str, dict] = {
    "super_simple": {
        "name": "Super Simple",
        "subtitle": {"font_name": "Poppins", "font_size": 75, "font_color": "#FFFFFF",
                     "highlight_color": "#FFFFFF", "outline_w": 5, "outline_color": "#000000",
                     "words_per_phrase": 3, "margin_v": 420, "text_transform": "upper"},
    },
    "simple_boxy": {
        "name": "Simple Boxy",
        "subtitle": {"font_name": "Poppins", "font_size": 75, "font_color": "#FFFFFF",
                     "highlight_color": "#0169EE", "outline_w": 0, "box": True,
                     "words_per_phrase": 3, "margin_v": 420, "text_transform": "upper"},
    },
    "subtitles": {
        "name": "Subtitles",
        "subtitle": {"font_name": "Poppins", "font_size": 75, "font_color": "#FFFFFF",
                     "highlight_color": "#00E5FF", "outline_w": 4, "outline_color": "#000000",
                     "words_per_phrase": 3, "margin_v": 420, "text_transform": "upper"},
    },
    "spoken": {
        "name": "Spoken Green",
        "subtitle": {"font_name": "Poppins", "font_size": 75, "font_color": "#FFFFFF",
                     "highlight_color": "#00FF88", "outline_w": 5, "outline_color": "#000000",
                     "words_per_phrase": 3, "margin_v": 420, "text_transform": "upper"},
    },
    "they_are_spoken": {
        "name": "They Are Spoken",
        "subtitle": {"font_name": "Poppins", "font_size": 75, "font_color": "#FFFFFF",
                     "highlight_color": "#0169EE", "outline_w": 0,
                     "words_per_phrase": 3, "margin_v": 420, "text_transform": "upper"},
    },
    "capcut": {
        "name": "CapCut Modern",
        "hook": {"font_color": "#FFFFFF", "highlight_color": "#00FF66",
                 "box_color": "#141824@0.80", "box_radius": 24, "box_border_w": 24},
        "subtitle": {"highlight_color": "#00FF66", "margin_v": 420},
    },
    "hormozi": {
        "name": "Alex Hormozi",
        "hook": {"font_size": 84, "highlight_color": "#FFE600",
                 "box_color": "#0A0A0A@0.92", "box_radius": 16, "box_border_w": 26,
                 "stroke_w": 3, "stroke_color": "#000000"},
        "subtitle": {"font_size": 76, "highlight_color": "#FFE600",
                     "words_per_phrase": 3, "margin_v": 420},
    },
    "cinematic": {
        "name": "Cinematic",
        "hook": {"font_size": 76, "highlight_color": "#F5C518",
                 "box_color": "#080C14@0.88", "box_radius": 6, "letter_spacing": 2},
        "subtitle": {"font_size": 72, "highlight_color": "#F5C518", "margin_v": 380},
    },
    "minimal": {
        "name": "Minimal",
        "hook": {"font_size": 84, "highlight_color": "#FFFFFF", "box": False},
        "subtitle": {"highlight_color": "#FFFFFF", "margin_v": 400},
    },
    "neon_badge": {
        "name": "Cyber Neon",
        "hook": {"highlight_color": "#00E5FF", "box_color": "#050814@0.92",
                 "box_radius": 20, "box_border_w": 24},
        "subtitle": {"highlight_color": "#00E5FF", "margin_v": 420},
    },
    # --- Variety pack: visually distinct families/colours (OFL bundled fonts) ---
    "bangers_pop": {
        "name": "Bangers Pop",
        "hook": {"font_name": "Bangers", "font_size": 98, "highlight_color": "#FF3CAC",
                 "box": False, "stroke_w": 4, "stroke_color": "#000000",
                 "letter_spacing": 1, "rotate": -3, "max_lines": 2},
        "subtitle": {"font_name": "Bangers", "font_size": 88, "highlight_color": "#FF3CAC",
                     "outline_w": 6, "outline_color": "#000000", "words_per_phrase": 2,
                     "margin_v": 520, "text_transform": "upper"},
    },
    "anton_tight": {
        "name": "Anton Tight",
        "hook": {"font_name": "Anton", "font_size": 94, "highlight_color": "#FFD400",
                 "box_color": "#101010@0.90", "box_radius": 4, "box_border_w": 14,
                 "stroke_w": 0, "letter_spacing": 0, "max_lines": 2},
        "subtitle": {"font_name": "Anton", "font_size": 82, "highlight_color": "#FFD400",
                     "outline_w": 0, "box": True, "box_color": "#000000@0.78",
                     "words_per_phrase": 5, "margin_v": 470, "text_transform": "upper"},
    },
    "inter_clean": {
        "name": "Inter Clean",
        "hook": {"font_name": "Inter", "font_size": 68, "font_color": "#111111",
                 "highlight_color": "#3B82F6", "box": True,
                 "box_color": "#FFFFFF@0.95", "box_radius": 10, "box_border_w": 14,
                 "stroke_w": 0, "letter_spacing": 0, "max_lines": 3},
        "subtitle": {"font_name": "Inter", "font_size": 70, "highlight_color": "#3B82F6",
                     "outline_w": 4, "outline_color": "#0A0A0A", "shadow": 1,
                     "words_per_phrase": 4, "margin_v": 380, "text_transform": "none"},
    },
    "jakarta_punch": {
        "name": "Jakarta Punch",
        "hook": {"font_name": "Plus Jakarta Sans", "font_size": 88,
                 "highlight_color": "#FF6B2C", "box_color": "#1A0A00@0.85",
                 "box_radius": 22, "box_border_w": 22, "stroke_w": 2,
                 "stroke_color": "#000000", "max_lines": 2},
        "subtitle": {"font_name": "Plus Jakarta Sans", "font_size": 78,
                     "highlight_color": "#FF6B2C", "outline_w": 4,
                     "outline_color": "#000000", "words_per_phrase": 4,
                     "margin_v": 440, "text_transform": "upper"},
        "video": {"pan_x": 0.25},
    },
    "neon_outline": {
        "name": "Neon Outline",
        "hook": {"font_name": "Montserrat", "font_size": 82, "highlight_color": "#C77DFF",
                 "box": False, "stroke_w": 5, "stroke_color": "#00E5FF",
                 "letter_spacing": 2, "shadow": 0, "max_lines": 2},
        "subtitle": {"font_name": "Montserrat", "font_size": 84, "highlight_color": "#C77DFF",
                     "outline_w": 7, "outline_color": "#00E5FF", "words_per_phrase": 3,
                     "margin_v": 430, "text_transform": "upper"},
    },
    "cinematic_gold": {
        "name": "Cinematic Gold",
        "hook": {"font_name": "Montserrat", "font_size": 74, "highlight_color": "#D4AF37",
                 "box": True, "box_color": "#05070D@0.90", "box_radius": 2,
                 "box_border_w": 10, "stroke_w": 2, "stroke_color": "#000000",
                 "letter_spacing": 3, "max_lines": 3},
        "subtitle": {"font_name": "Montserrat", "font_size": 72, "highlight_color": "#D4AF37",
                     "outline_w": 3, "outline_color": "#0B0B0B", "words_per_phrase": 4,
                     "margin_v": 360, "text_transform": "none"},
    },
    "blur_backdrop": {
        "name": "Blur Backdrop",
        "hook": {"font_name": "Plus Jakarta Sans", "font_size": 80,
                 "highlight_color": "#39FF14", "box_color": "#000000@0.80",
                 "box_radius": 14, "box_border_w": 18, "letter_spacing": 0,
                 "max_lines": 2},
        "subtitle": {"font_name": "Plus Jakarta Sans", "font_size": 76,
                     "highlight_color": "#39FF14", "outline_w": 3,
                     "outline_color": "#000000", "box": True, "box_color": "#000000@0.70",
                     "words_per_phrase": 4, "margin_v": 410, "text_transform": "upper"},
        "video": {"layout_mode": "background", "background_blur": 40},
    },
}


# Render-payload v2 key names (mirrors app/pipeline.py + _validate_style_overrides
# in app/web.py). Only these are forwarded so a 1-click Brand Kit is always valid.
_STYLE_KEYS = {
    "hook": {
        "font_size", "font_color", "highlight_color", "font_name", "box",
        "box_color", "box_opacity", "box_radius", "box_border_w", "stroke_w",
        "stroke_color", "shadow", "shadow_color", "letter_spacing", "rotate",
        "max_lines", "y_percent", "display_seconds",
    },
    "subtitle": {
        "subtitles_enabled", "mode", "font_name", "font_weight", "font_size",
        "font_color", "highlight_color", "highlight_type", "transition",
        "splitting", "words_per_phrase", "word_reveal", "outline_color",
        "outline_w", "shadow", "text_transform", "box", "box_color",
        "box_opacity", "margin_v",
    },
    "video": {
        "layout_mode", "face_tracking", "dynamic_zoom", "background_blur", "pan_x",
    },
}


def style_overrides_for(preset_id: str) -> dict:
    """A preset's differences-from-default as a render-payload v2 style_overrides.

    Additive and safe to POST straight to /api/clips/{id}/render: only keys the
    v2 pipeline understands are forwarded (unknown/legacy ones are dropped).
    """
    preset = PRESETS.get(preset_id) or {}
    out: dict[str, dict] = {"hook": {}, "subtitle": {}, "video": {}}
    for group, allowed in _STYLE_KEYS.items():
        for key, value in (preset.get(group) or {}).items():
            if key in allowed:
                out[group][key] = value
    return out


def _slug(name: str) -> str:
    raw = str(name).strip()
    # Reject path-like input outright rather than silently slugifying it: a
    # caller passing '../..' or '/etc/passwd' is a bug or an attack, not a name.
    if not raw or ".." in raw or "/" in raw or "\\" in raw:
        raise ValidationError(f"nama preset tidak valid: {name!r}")
    slug = _NAME_RE.sub("-", raw.lower())
    slug = re.sub(r"-{2,}", "-", slug).strip("-_")
    if not slug or slug in {".", ".."}:
        raise ValidationError(f"nama preset tidak valid: {name!r}")
    return slug


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def list_presets() -> list[dict]:
    return [
        {"id": pid, "name": preset.get("name", pid), "style_overrides": style_overrides_for(pid)}
        for pid, preset in PRESETS.items()
    ]


def get_preset(preset_id: str) -> Optional[dict]:
    base = PRESETS.get(preset_id)
    return deep_merge(DEFAULT_HOOK_TEMPLATE, base) if base else None


def merge_into_template(template: dict, preset_id: Optional[str]) -> dict:
    """Deep-merge a preset's style over `template`, returning a NEW dict.

    Empty / "default" / unknown ids give back a copy of `template` unchanged.
    A preset that defines no `hook` of its own never clobbers the template's
    hook section (same rule the render path always used).
    """
    out = copy.deepcopy(template) if isinstance(template, dict) else {}
    if not preset_id or preset_id == "default":
        return out
    preset_data = get_preset(preset_id)
    if not preset_data:
        return out
    if not (PRESETS.get(preset_id) or {}).get("hook"):
        preset_data.pop("hook", None)
    return deep_merge(out, preset_data)


def named_template_path(name: str) -> Path:
    """Resolve a preset name to a file path inside templates/, safely."""
    slug = _slug(name)
    candidate = (TEMPLATES_DIR / f"{slug}.json").resolve()
    root = TEMPLATES_DIR.resolve()
    import os
    if os.path.commonpath([str(root), str(candidate)]) != str(root):
        raise ValidationError("nama template keluar dari direktori")
    return candidate


def load_named_template(name: str) -> Optional[dict]:
    path = named_template_path(name)
    if not path.is_file():
        return get_preset(name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return get_preset(name)
    return deep_merge(DEFAULT_HOOK_TEMPLATE, data)


def active_template() -> dict:
    """Load the configured active template merged over defaults."""
    path = config.TEMPLATE_PATH
    if path and Path(path).is_file():
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return deep_merge(DEFAULT_HOOK_TEMPLATE, data)
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("Template aktif rusak: %s", exc)
    return copy.deepcopy(DEFAULT_HOOK_TEMPLATE)


def save_active_template(data: dict) -> None:
    path = config.TEMPLATE_PATH
    if not Path(path).is_absolute():
        path = config.REPO_ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


# ---- Claude Motion (Remotion) theme presets -------------------------------

MOTION_PRESETS: dict[str, dict] = {
    "claude_editorial": {
        "id": "claude_editorial",
        "name": "Claude Editorial",
        "description": "Dokumenter obsidian bersih dengan tipografi serif editorial hangat dan aksen champagne.",
        "default_mode": "hybrid",
        "palette": {"bg": "#09090B", "surface": "#121216", "text": "#F5F5F4", "accent": "#F0CF8E"},
        "is_dark": True,
    },
    "darkroom_tech": {
        "id": "darkroom_tech",
        "name": "Darkroom Tech",
        "description": "HUD obsidian gelap dengan PiP pojok, waveform live, grid titik, dan modul kaca beraksen cyan-indigo.",
        "default_mode": "hybrid",
        "palette": {"bg": "#07080F", "surface": "#0F1322", "text": "#F5F7FF", "accent": "#38BDF8"},
        "is_dark": True,
    },
    "paper_brutalist": {
        "id": "paper_brutalist",
        "name": "Paper Brutalist",
        "description": "Poster cetak Swiss dengan border hitam 4px, shadow keras, font Anton raksasa & stiker kuning-vermilion.",
        "default_mode": "hybrid",
        "palette": {"bg": "#F2EDE0", "surface": "#FFFFFF", "text": "#111111", "accent": "#E8421B"},
        "is_dark": False,
    },
    "clean_saas": {
        "id": "clean_saas",
        "name": "Clean SaaS",
        "description": "Kartu bento putih ala Apple di atas latar blur cerah dengan caption kapsul putih & pil biru indigo.",
        "default_mode": "hybrid",
        "palette": {"bg": "#F8FAFC", "surface": "#FFFFFF", "text": "#0F172A", "accent": "#4F46E5"},
        "is_dark": False,
    },
    "midnight_gold": {
        "id": "midnight_gold",
        "name": "Midnight Gold",
        "description": "Film dokumenter layar lebar dengan letterbox sinematik, latar pembicara redup & serif emas hangat.",
        "default_mode": "hybrid",
        "palette": {"bg": "#07080B", "surface": "#10131C", "text": "#F6F1E7", "accent": "#E0B15A"},
        "is_dark": True,
    },
}


def list_motion_presets() -> list[dict]:
    return [copy.deepcopy(p) for p in MOTION_PRESETS.values()]


def get_motion_preset(theme_id: str) -> Optional[dict]:
    p = MOTION_PRESETS.get(theme_id)
    return copy.deepcopy(p) if p else None

