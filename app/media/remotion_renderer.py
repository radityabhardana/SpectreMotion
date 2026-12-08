"""Remotion renderer bridge: Claude Motion hybrid talking-head + cutaway MP4 rendering.

Splits responsibilities cleanly:
- FFmpeg preprocesses the exact clip span (cut / multi-segment concat / portrait
  face-track crop / BGM mix + loudnorm) into a short lightweight media file.
- Remotion renders the `ClaudeMotionShort` composition (kinetic hook,
  word-synced kinetic captions, and full-screen cutaway / floating overlay
  motion cards) with `--public-dir` serving the preprocessed media.
- Output is written atomically via `.part.mp4` -> rename -> faststart remux,
  with full `CancelToken` cooperative cancellation.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

from app import config
from app.errors import RenderError
from app.media import renderer
from app.media.transcriber import Segment

log = logging.getLogger("spectre.remotion")

MOTION_MODES = ("hybrid", "talking_overlay", "faceless")
MOTION_THEMES = (
    "claude_editorial",
    "darkroom_tech",
    "paper_brutalist",
    "clean_saas",
    "midnight_gold",
)
MOTION_BEAT_TYPES = ("stat", "chart", "callout", "list", "kinetic_quote")
MOTION_BEAT_LAYOUTS = ("cutaway", "overlay")
MOTION_SCENE_TYPES = (
    "kinetic_slam",
    "split_flow",
    "cursor_ui",
    "contrast_strike",
    "data_orbit",
    "speaker_punch",
)
SPEAKER_LAYOUTS = (
    "hidden",
    "medallion",
    "split_top",
    "pip_tr",
    "fullscreen_punch",
)
SCENE_TRANSITIONS = ("morph", "wipe", "push")

_STOPWORDS = frozenset({
    "yang", "dan", "di", "ke", "dari", "untuk", "dengan", "selama", "karena",
    "pada", "atau", "kalau", "tapi", "tetapi", "sebagai", "agar", "supaya",
    "saat", "ketika", "lu", "lo", "gua", "gue", "aku", "kamu", "itu", "ini",
    "akan", "udah", "sudah", "bisa", "adalah", "the", "a", "an", "to", "of",
    "in", "for", "and", "or", "that", "with", "when", "is", "are", "you", "it",
})

_CONTRAST_TRIGGER_RE = re.compile(
    r"\b(bohong|bohongin|salah|gagal|takut|ragu|malas|bukan|jangan|berhenti|"
    r"stop|never|wrong|fail|lie|lying|fake|fear|quit|instead)\b",
    re.IGNORECASE,
)

_STAT_NUMBER_RE = re.compile(
    r"(?P<prefix>Rp\.?\s*|\$)?(?P<num>\d+(?:[.,]\d+)?)\s*(?P<suffix>%|x|kali|juta|jt|miliar|milyar|ribu|rb|k|m|b|tahun|hari|menit|jam|detik)?",
    re.IGNORECASE,
)


def resolve_remotion_cli(remotion_dir: Optional[Path] = None) -> Optional[list[str]]:
    """Return an argv prefix to invoke Remotion CLI directly via Node (no .cmd wrapper).

    Running `[node, remotion-cli.js]` directly ensures `CancelToken.terminate()`
    cleanly terminates the render process on Windows instead of only killing a
    wrapper `cmd.exe`.
    """
    rdir = Path(remotion_dir) if remotion_dir is not None else config.REMOTION_DIR
    cli_pkg = rdir / "node_modules" / "@remotion" / "cli" / "package.json"
    node_bin = shutil.which("node")

    if node_bin and cli_pkg.is_file():
        try:
            meta = json.loads(cli_pkg.read_text(encoding="utf-8"))
            bin_entry = meta.get("bin")
            rel_js = None
            if isinstance(bin_entry, str):
                rel_js = bin_entry
            elif isinstance(bin_entry, dict):
                rel_js = bin_entry.get("remotion") or next(iter(bin_entry.values()), None)
            if rel_js:
                cli_js = (cli_pkg.parent / rel_js).resolve()
                if cli_js.is_file():
                    return [node_bin, str(cli_js)]
        except (OSError, json.JSONDecodeError):
            pass

    direct_js = rdir / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
    if node_bin and direct_js.is_file():
        return [node_bin, str(direct_js)]

    for cand in ("remotion.cmd", "remotion"):
        local_bin = rdir / "node_modules" / ".bin" / cand
        if local_bin.is_file():
            return [str(local_bin)]
    return None


def is_remotion_available(remotion_dir: Optional[Path] = None) -> tuple[bool, str]:
    rdir = Path(remotion_dir) if remotion_dir is not None else config.REMOTION_DIR
    if not (rdir / "package.json").is_file():
        return False, f"Folder Remotion tidak ditemukan di {rdir}"
    if not shutil.which("node"):
        return False, "Node.js tidak ditemukan di PATH"
    if resolve_remotion_cli(rdir) is None:
        return False, "Dependensi Remotion belum terpasang (jalankan npm install di folder remotion/)"
    return True, "ready"


def extract_clip_words(
    segments: list[Segment],
    clip_start: float,
    clip_end: float,
    *,
    words_override: Optional[list[dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Extract clip-relative word timings [{text, start, end, highlight?, color?}]."""
    duration = max(0.1, float(clip_end) - float(clip_start))
    raw_words: list[dict[str, Any]] = []

    for seg in segments or []:
        if seg.end <= clip_start or seg.start >= clip_end:
            continue
        if seg.words:
            for w in seg.words:
                if w.end <= clip_start or w.start >= clip_end:
                    continue
                txt = (w.text or "").strip()
                if not txt:
                    continue
                ws = max(0.0, float(w.start) - clip_start)
                we = min(duration, float(w.end) - clip_start)
                if we <= ws + 0.03:
                    we = min(duration, ws + 0.08)
                raw_words.append({"text": txt, "start": round(ws, 3), "end": round(we, 3)})
        else:
            tokens = [t.strip() for t in (seg.text or "").split() if t.strip()]
            if not tokens:
                continue
            s0 = max(clip_start, float(seg.start))
            s1 = min(clip_end, float(seg.end))
            span = max(0.1, s1 - s0)
            step = span / len(tokens)
            for idx, tok in enumerate(tokens):
                ws = max(0.0, (s0 + idx * step) - clip_start)
                we = min(duration, (s0 + (idx + 1) * step) - clip_start)
                if we <= ws + 0.03:
                    we = min(duration, ws + 0.08)
                raw_words.append({"text": tok, "start": round(ws, 3), "end": round(we, 3)})

    if words_override:
        ovr_map = {
            int(e["i"]): e
            for e in words_override
            if isinstance(e, dict) and isinstance(e.get("i"), int) and not isinstance(e.get("i"), bool)
        }
        patched: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_words):
            ovr = ovr_map.get(idx)
            if not ovr:
                patched.append(item)
                continue
            out = dict(item)
            if "text" in ovr:
                new_text = str(ovr["text"]).strip()
                if not new_text:
                    continue  # explicit deletion
                out["text"] = new_text
            if ovr.get("highlight"):
                out["highlight"] = True
            if ovr.get("color"):
                out["color"] = str(ovr["color"])
            patched.append(out)
        return patched

    return raw_words


def _group_sentences(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group clip-relative words into natural spoken sentences for beat placement."""
    if not words:
        return []
    sentences: list[dict[str, Any]] = []
    buf: list[dict[str, Any]] = []
    for w in words:
        if buf:
            gap = w["start"] - buf[-1]["end"]
            ended = bool(re.search(r"[.!?。！？]$", buf[-1]["text"]))
            if ended or gap > 0.65 or len(buf) >= 24:
                sentences.append({
                    "start": buf[0]["start"],
                    "end": buf[-1]["end"],
                    "text": " ".join(x["text"] for x in buf),
                    "word_count": len(buf),
                })
                buf = []
        buf.append(w)
    if buf:
        sentences.append({
            "start": buf[0]["start"],
            "end": buf[-1]["end"],
            "text": " ".join(x["text"] for x in buf),
            "word_count": len(buf),
        })
    return sentences


def _extract_stat_from_sentence(text: str) -> Optional[dict[str, Any]]:
    """Detect a compelling number/percentage/currency mention for a StatCard."""
    for m in _STAT_NUMBER_RE.finditer(text):
        num_str = m.group("num")
        prefix = (m.group("prefix") or "").strip()
        suffix = (m.group("suffix") or "").strip()
        try:
            val = float(num_str.replace(",", "."))
        except ValueError:
            continue
        # Avoid trivial bare numbers like "1" unless paired with prefix/suffix
        if not prefix and not suffix and val < 10:
            continue
        if prefix and not prefix.endswith(" ") and prefix.lower().startswith("rp"):
            prefix = "Rp "
        if suffix and suffix.lower() in ("juta", "jt", "miliar", "milyar", "ribu", "rb", "tahun", "hari", "menit", "jam", "detik", "kali"):
            suffix = " " + suffix
        return {
            "numeric_value": val,
            "value_prefix": prefix,
            "value_suffix": suffix,
            "value": f"{prefix}{num_str}{suffix}".strip(),
        }
    return None


_DANGLING_TAIL_WORDS = frozenset({
    "yang", "dan", "di", "ke", "dari", "untuk", "dengan", "selama", "karena",
    "pada", "atau", "kalau", "tapi", "tetapi", "sebagai", "agar", "supaya",
    "terhadap", "tentang", "melalui", "kepada", "sama", "buat", "akan", "saat",
    "the", "a", "an", "to", "of", "in", "for", "and", "or", "that", "with",
    "about", "toward", "towards", "into", "from",
})


def _short_title(text: str, max_words: int = 10) -> str:
    tokens = [t for t in text.strip().split() if t]
    if len(tokens) <= max_words:
        return " ".join(tokens)
    sliced = tokens[:max_words]
    while len(sliced) > 4 and sliced[-1].rstrip(",;:.").lower() in _DANGLING_TAIL_WORDS:
        sliced.pop()
    return " ".join(sliced).rstrip(",;:") + "…"


def build_default_beats(
    words: list[dict[str, Any]],
    duration: float,
    *,
    hook_text: str = "",
    topic: str = "",
    mode: str = "hybrid",
    hook_duration_s: float = 3.0,
    max_beats: int = 3,
) -> list[dict[str, Any]]:
    """Deterministic fallback storyboard builder when LLM motion_plan isn't provided.

    Produces clean, non-overlapping motion beats after the hook window so hybrid
    renders immediately showcase Talking-Head -> Full-Screen Cutaway -> Overlay
    pacing without requiring a live LLM call.
    """
    dur = max(1.0, float(duration))
    if dur < 5.0:
        return []

    safe_start = min(dur - 2.0, max(2.2, float(hook_duration_s) + 0.35))
    safe_end = max(safe_start + 1.5, dur - 0.6)
    sentences = _group_sentences(words)

    def _layout_for(idx: int) -> str:
        if mode == "talking_overlay":
            return "overlay"
        if mode == "faceless":
            return "cutaway"
        # Hybrid: alternate cutaway (hero full-screen) and floating overlay
        return "cutaway" if idx % 2 == 0 else "overlay"

    candidates = [
        s for s in sentences
        if s["end"] > safe_start + 0.6 and s["start"] < safe_end - 0.8 and s["word_count"] >= 3
    ]

    beats: list[dict[str, Any]] = []
    used_spans: list[tuple[float, float]] = []

    def _overlaps(s: float, e: float, pad: float = 1.0) -> bool:
        return any(not (e + pad <= us or s >= ue + pad) for us, ue in used_spans)

    # 1. Prioritize any numeric/stat mention in the transcript
    for sent in candidates:
        if len(beats) >= max_beats:
            break
        stat = _extract_stat_from_sentence(sent["text"])
        if not stat:
            continue
        bs = max(safe_start, sent["start"])
        be = min(safe_end, max(bs + 2.6, min(sent["end"] + 0.4, bs + 4.2)))
        if be - bs < 1.8 or _overlaps(bs, be):
            continue
        beats.append({
            "id": f"auto-stat-{len(beats) + 1}",
            "type": "stat",
            "layout": _layout_for(len(beats)),
            "start_s": round(bs, 2),
            "end_s": round(be, 2),
            "eyebrow": (topic or "KEY NUMBER").upper()[:24],
            "title": _short_title(sent["text"], 9),
            "value": stat["value"],
            "numeric_value": stat["numeric_value"],
            "value_prefix": stat["value_prefix"],
            "value_suffix": stat["value_suffix"],
        })
        used_spans.append((bs, be))
        break

    # 2. Pick high-signal callout/quote sentences evenly across remaining timeline
    target_count = 1 if dur < 14 else (2 if dur < 28 else min(max_beats, 3))
    ranked = sorted(
        candidates,
        key=lambda s: (abs(s["word_count"] - 8), -s["start"]),
    )
    for sent in ranked:
        if len(beats) >= target_count:
            break
        bs = max(safe_start, sent["start"])
        be = min(safe_end, max(bs + 2.6, min(sent["end"] + 0.35, bs + 4.2)))
        if be - bs < 1.8 or _overlaps(bs, be):
            continue
        beats.append({
            "id": f"auto-callout-{len(beats) + 1}",
            "type": "callout",
            "layout": _layout_for(len(beats)),
            "start_s": round(bs, 2),
            "end_s": round(be, 2),
            "eyebrow": "KEY INSIGHT" if len(beats) == 0 else "TAKEAWAY",
            "title": _short_title(sent["text"], 11),
            "subtitle": topic if topic and len(beats) == 0 else "",
        })
        used_spans.append((bs, be))

    # 3. Guarantee at least 1 cutaway beat if clip is long enough and transcript was sparse
    if not beats and safe_end - safe_start >= 2.0:
        bs = round(safe_start + 0.2, 2)
        be = round(min(safe_end, bs + 3.0), 2)
        beats.append({
            "id": "auto-callout-1",
            "type": "callout",
            "layout": _layout_for(0),
            "start_s": bs,
            "end_s": be,
            "eyebrow": (topic or "KEY INSIGHT").upper()[:24],
            "title": _short_title(hook_text or topic or "Highlight Utama", 10),
        })

    beats.sort(key=lambda b: b["start_s"])
    return beats


def sanitize_beats(raw_beats: Any, duration: float, *, mode: str = "hybrid") -> list[dict[str, Any]]:
    """Clamp and normalize user/LLM-supplied motion beats into Remotion-safe dicts."""
    if not isinstance(raw_beats, list):
        return []
    dur = max(0.5, float(duration))
    out: list[dict[str, Any]] = []
    for idx, b in enumerate(raw_beats[:12]):
        if not isinstance(b, dict):
            continue
        btype = str(b.get("type") or "callout").lower()
        if btype not in MOTION_BEAT_TYPES:
            btype = "callout"
        layout = str(b.get("layout") or ("overlay" if mode == "talking_overlay" else "cutaway")).lower()
        if layout not in MOTION_BEAT_LAYOUTS:
            layout = "cutaway"
        try:
            s = max(0.0, min(dur - 0.4, float(b.get("start_s", 0.0))))
            e = max(s + 0.5, min(dur, float(b.get("end_s", s + 3.0))))
        except (TypeError, ValueError):
            continue
        title = str(b.get("title") or "").strip()[:160]
        if not title and btype not in ("stat", "chart", "list"):
            continue
        item: dict[str, Any] = {
            "id": str(b.get("id") or f"beat-{idx + 1}"),
            "type": btype,
            "layout": layout,
            "start_s": round(s, 3),
            "end_s": round(e, 3),
            "title": title,
        }
        if b.get("eyebrow"):
            item["eyebrow"] = str(b["eyebrow"]).strip()[:40]
        if b.get("subtitle"):
            item["subtitle"] = str(b["subtitle"]).strip()[:180]
        if b.get("value") is not None:
            item["value"] = str(b["value"]).strip()[:32]
        if b.get("numeric_value") is not None:
            try:
                item["numeric_value"] = float(b["numeric_value"])
            except (TypeError, ValueError):
                pass
        if b.get("value_prefix") is not None:
            item["value_prefix"] = str(b["value_prefix"])[:12]
        if b.get("value_suffix") is not None:
            item["value_suffix"] = str(b["value_suffix"])[:16]
        if isinstance(b.get("items"), list):
            clean_items = [str(x).strip()[:90] for x in b["items"] if str(x).strip()][:5]
            if clean_items:
                item["items"] = clean_items
        if isinstance(b.get("bars"), list):
            clean_bars = []
            for bar in b["bars"][:5]:
                if not isinstance(bar, dict):
                    continue
                lbl = str(bar.get("label") or "").strip()[:36]
                try:
                    val = float(bar.get("value", 0))
                except (TypeError, ValueError):
                    continue
                if lbl:
                    clean_bars.append({
                        "label": lbl,
                        "value": val,
                        "unit": str(bar.get("unit") or "")[:10],
                        "accent": bool(bar.get("accent", False)),
                    })
            if clean_bars:
                item["bars"] = clean_bars
        out.append(item)
    out.sort(key=lambda x: x["start_s"])
    return out


def _strip_emphasis_markers(text: str) -> tuple[str, str]:
    """Return clean text plus explicitly marked emphasis word (if `*word*` / `[word]` exists)."""
    marked = ""
    tokens: list[str] = []
    for tok in (text or "").strip().split():
        if len(tok) >= 3 and (
            (tok.startswith("*") and tok.endswith("*"))
            or (tok.startswith("[") and tok.endswith("]"))
        ):
            clean = tok[1:-1]
            if not marked:
                marked = clean
            tokens.append(clean)
        else:
            tokens.append(tok)
    return " ".join(tokens), marked


def _clause_to_short_step(text: str, *, max_words: int = 5) -> str:
    """Distill a spoken clause into a crisp 3-5 word step label without leading connectors."""
    tokens = [t.strip() for t in re.split(r"\s+", (text or "").strip()) if t.strip()]
    lead_skip = {
        "dan", "ketika", "karena", "lalu", "terus", "nanti", "maka", "jadi",
        "yang", "so", "and", "then", "because", "when", "if", "that",
    }
    while len(tokens) > 3 and tokens[0].rstrip(",;:.").lower() in lead_skip:
        tokens.pop(0)
    if len(tokens) > max_words:
        tokens = tokens[:max_words]
    while len(tokens) > 2 and tokens[-1].rstrip(",;:.").lower() in _DANGLING_TAIL_WORDS:
        tokens.pop()
    clean = " ".join(tokens).rstrip(",;:.")
    if not clean:
        return ""
    return clean[0].upper() + clean[1:]


def _build_kinetic_lines(
    hook_text: str,
    topic: str,
    sentences: list[dict[str, Any]],
) -> tuple[list[str], str, str]:
    """Split a hook or opening sentence into 2-3 balanced giant typography lines + highlight word."""
    clean_hook, marked = _strip_emphasis_markers(hook_text)
    raw = clean_hook or (sentences[0]["text"] if sentences else "") or topic or "Highlight Utama"
    tokens = [t for t in raw.strip().split() if t]
    if not tokens:
        return ["Fokus Utama"], "", ""

    # If the hook is long (>7 words), keep the punchiest core clause <=7 words for giant lines
    # and move the topic/context into subline so lines never shrink or overflow.
    if len(tokens) > 7:
        pivot_idx = None
        for idx, tok in enumerate(tokens[2:], start=2):
            if tok.lower().rstrip(",;:.") in ("saat", "ketika", "karena", "bukan", "tapi", "when", "because", "not"):
                pivot_idx = idx
                break
        if pivot_idx and 3 <= pivot_idx <= 5 and len(tokens) - pivot_idx <= 5:
            core_tokens = tokens
            # Keep compact by slicing up to 7 words or splitting around pivot cleanly
            line_tokens = core_tokens[:7]
            if len(line_tokens) > 6 and line_tokens[-1].lower() in _DANGLING_TAIL_WORDS:
                line_tokens.pop()
        else:
            line_tokens = tokens[:7]
            while len(line_tokens) > 4 and line_tokens[-1].lower() in _DANGLING_TAIL_WORDS:
                line_tokens.pop()
    else:
        line_tokens = tokens

    # Distribute into 2 or 3 crisp balanced lines (~2-3 words each)
    n = len(line_tokens)
    if n <= 3:
        lines = [" ".join(line_tokens)]
    elif n <= 6:
        mid = (n + 1) // 2
        lines = [" ".join(line_tokens[:mid]), " ".join(line_tokens[mid:])]
    else:
        c1 = max(2, n // 3)
        c2 = max(c1 + 2, (2 * n) // 3)
        lines = [
            " ".join(line_tokens[:c1]),
            " ".join(line_tokens[c1:c2]),
            " ".join(line_tokens[c2:]),
        ]
    lines = [ln.strip() for ln in lines if ln.strip()]

    highlight = marked
    if not highlight:
        # Prefer punchy noun/verb from the last half that isn't a stopword
        candidates = [
            t.strip(".,!?:;\"'")
            for t in reversed(line_tokens)
            if len(t.strip(".,!?:;\"'")) >= 4
            and t.strip(".,!?:;\"'").lower() not in _STOPWORDS
        ]
        highlight = candidates[0] if candidates else line_tokens[-1].strip(".,!?:;\"'")

    subline = topic.strip() if topic and topic.strip().lower() != clean_hook.lower() else ""
    if not subline and sentences and len(sentences) > 1:
        subline = _short_title(sentences[1]["text"], 8)
    return lines, highlight, subline


def _trim_words_to_limit(text: str, max_chars: int = 24) -> str:
    """Shorten uppercase tags/eyebrows at word boundaries so words never clip mid-token."""
    words = [w for w in (text or "").strip().split() if w]
    if not words:
        return ""
    acc: list[str] = []
    for w in words:
        cand = " ".join(acc + [w])
        if acc and len(cand) > max_chars:
            break
        acc.append(w)
    res = " ".join(acc) if acc else words[0][:max_chars]
    return res[:max_chars].strip()


def _extract_clauses(sentences: list[dict[str, Any]], raw_words: list[dict[str, Any]]) -> list[str]:
    """Collect clean spoken clauses ordered across the clip timeline."""
    raw_chunks: list[str] = []
    for s in sentences:
        parts = [p.strip() for p in re.split(r"[.!?,;]+", s["text"]) if len(p.strip().split()) >= 2]
        raw_chunks.extend(parts if parts else [s["text"].strip()])
    if not raw_chunks and raw_words:
        txt = " ".join(w["text"] for w in raw_words)
        raw_chunks = [p.strip() for p in re.split(r"[.!?,;]+", txt) if p.strip()]

    clauses: list[str] = []
    for chunk in raw_chunks:
        toks = chunk.split()
        if len(toks) >= 9:
            split_done = False
            for idx in range(3, len(toks) - 2):
                if toks[idx].lower() in ("yang", "karena", "sehingga", "tapi", "because", "which"):
                    left = " ".join(toks[:idx]).strip()
                    right = " ".join(toks[idx + 1:]).strip()
                    if len(left.split()) >= 3 and len(right.split()) >= 3:
                        clauses.extend([left, right])
                        split_done = True
                        break
            if split_done:
                continue
        clauses.append(chunk)
    return [c for c in clauses if c]


def _extract_contrast_pair(
    raw_words: list[dict[str, Any]],
    clauses: list[str],
    hook_clean: str,
    topic: str,
) -> tuple[str, str, bool]:
    """Build natural editorial BEFORE (strike) -> AFTER (reveal) pair from speech.

    Returns `(strike_text, reveal_text, has_explicit_contrast)`. Uses natural
    editorial casing (never shouting ALL-CAPS).
    """
    strike_phrase = ""
    reveal_phrase = ""
    has_explicit_contrast = False

    full_text = " ".join(w.get("text", "") for w in raw_words if w.get("text")).strip()
    search_sources = [full_text] + list(reversed(clauses)) if full_text else list(reversed(clauses))
    for src in search_sources:
        matches = list(_CONTRAST_TRIGGER_RE.finditer(src))
        if matches:
            has_explicit_contrast = True
            m = matches[-1]
            tail = re.split(r"[.!?,;]+", src[m.start():])[0].strip()
            tokens = tail.split()[:5]
            while len(tokens) > 2 and tokens[-1].rstrip(",;:.").lower() in _DANGLING_TAIL_WORDS:
                tokens.pop()
            strike_phrase = " ".join(tokens).lower()
            break

    if not strike_phrase:
        if clauses:
            first_step = _clause_to_short_step(clauses[0], max_words=5)
            strike_phrase = f"hanya {first_step.lower()}" if first_step else "ragu tanpa bukti"
        else:
            strike_phrase = "jalan di tempat tanpa eksekusi"

    # Prefer core predicate when hook contains a temporal/causal pivot
    reveal_src = hook_clean or (clauses[-1] if clauses else topic or "tepati janji ke diri sendiri")
    rtoks = reveal_src.split()
    if len(rtoks) > 6:
        pivot = next(
            (i for i, t in enumerate(rtoks) if t.lower() in ("saat", "ketika", "karena", "when", "by")),
            -1,
        )
        if pivot >= 1 and len(rtoks) - (pivot + 1) >= 3:
            cand = _clause_to_short_step(" ".join(rtoks[pivot + 1:]), max_words=7)
            reveal_phrase = cand[0].lower() + cand[1:] if cand else ""
    if not reveal_phrase:
        cand = _clause_to_short_step(reveal_src, max_words=7)
        reveal_phrase = cand[0].lower() + cand[1:] if cand else "tepati janji ke diri sendiri"

    if strike_phrase == reveal_phrase and topic:
        reveal_phrase = topic.strip().lower()[:48]

    return strike_phrase[:52], reveal_phrase[:58], has_explicit_contrast


def build_default_scenes(
    words: list[dict[str, Any]],
    duration: float,
    *,
    hook_text: str = "",
    topic: str = "",
    mode: str = "hybrid",
) -> list[dict[str, Any]]:
    """Build a calm, minimalist editorial Claude Motion storyboard across [0, duration].

    Alternates cleanly between unobstructed speaker moments (~2.5-4.0s) and
    spacious raw-canvas editorial cutaways (2-3 scenes for ~8-12s clips;
    4-5 scenes for longer clips) without UI cards, pills, or visual clutter.
    """
    dur = max(1.0, float(duration))
    sentences = _group_sentences(words)
    clauses = _extract_clauses(sentences, words)
    hook_clean, _ = _strip_emphasis_markers(hook_text)
    topic_clean = (topic or "").strip()
    is_faceless = mode == "faceless"

    def _spk(layout: str) -> str:
        if is_faceless:
            return "hidden"
        if mode == "talking_overlay" and layout == "hidden":
            return "pip_tr"
        return layout

    def _scene_type(desired: str) -> str:
        if is_faceless and desired == "speaker_punch":
            return "kinetic_slam"
        return desired

    slam_lines, slam_hi, slam_sub = _build_kinetic_lines(hook_text, topic_clean, sentences)

    positive_clauses = [c for c in clauses if not _CONTRAST_TRIGGER_RE.search(c)]
    node_pool = positive_clauses if len(positive_clauses) >= 3 else clauses
    flow_nodes: list[dict[str, Any]] = []
    if len(node_pool) >= 3:
        picks = [node_pool[0], node_pool[len(node_pool) // 2], node_pool[-1]]
    elif len(node_pool) == 2:
        picks = [node_pool[0], node_pool[1], hook_clean or topic_clean or "Hasil nyata terbentuk"]
    else:
        base = hook_clean or topic_clean or "Langkah konsisten"
        picks = ["Mulai dari hal kecil", base, "Bukti diri terbentuk"]

    for idx, p in enumerate(picks[:3]):
        lbl = _clause_to_short_step(p, max_words=6) or f"Tahap {idx + 1}"
        flow_nodes.append({
            "badge": f"0{idx + 1}",
            "label": lbl,
            "detail": "",
            "accent": idx == 2,
        })

    # Detect numeric stat scene if present in transcript
    stat_scene_data: Optional[dict[str, Any]] = None
    for sent in sentences:
        stat = _extract_stat_from_sentence(sent["text"])
        if stat:
            stat_val = stat["numeric_value"]
            stat_scene_data = {
                "title": _clause_to_short_step(sent["text"], max_words=8) or "Angka utama",
                "metric_value": stat_val,
                "metric_prefix": stat["value_prefix"],
                "metric_suffix": stat["value_suffix"],
                "metric_display": stat["value"],
                "subline": _short_title(sent["text"], 11),
            }
            break

    strike_text, reveal_text, has_contrast = _extract_contrast_pair(
        words, clauses, hook_clean, topic_clean
    )
    tail_words = [w["text"].strip(".,!?:;\"'") for w in words[-4:]] if words else []
    punch_word = next(
        (tw for tw in reversed(tail_words) if len(tw) >= 4 and tw.lower() not in _STOPWORDS),
        "",
    )

    contrast_cutaway = {
        "type": "contrast_strike",
        "speaker_layout": _spk("hidden"),
        "transition": "morph",
        "strike_text": strike_text,
        "reveal_text": reveal_text,
        "highlight_word": slam_hi,
        "subline": slam_sub,
    }
    slam_cutaway = {
        "type": "kinetic_slam",
        "speaker_layout": _spk("hidden"),
        "transition": "morph",
        "lines": slam_lines,
        "highlight_word": slam_hi,
        "subline": slam_sub,
    }
    stat_cutaway = (
        {
            "type": "data_orbit",
            "speaker_layout": _spk("hidden"),
            "transition": "morph",
            **stat_scene_data,
        }
        if stat_scene_data
        else None
    )

    # Choose the single cleanest primary cutaway archetype
    primary_cutaway = stat_cutaway or (contrast_cutaway if has_contrast else slam_cutaway)

    if dur < 5.5:
        specs: list[tuple[float, dict[str, Any]]] = [
            (0.55, {
                "type": _scene_type("speaker_punch"),
                "speaker_layout": _spk("fullscreen_punch"),
                "transition": "morph",
                "lines": slam_lines,
                "highlight_word": slam_hi,
            }),
            (0.45, primary_cutaway),
        ]
    elif dur < 14.0:
        # 3 calm editorial scenes (~2.5-4.5s each): Speaker -> Minimalist Cutaway -> Speaker Punchline
        specs = [
            (0.33, {
                "type": _scene_type("speaker_punch"),
                "speaker_layout": _spk("fullscreen_punch"),
                "transition": "morph",
                "lines": slam_lines,
                "highlight_word": slam_hi,
            }),
            (0.40, primary_cutaway),
            (0.27, {
                "type": _scene_type("speaker_punch"),
                "speaker_layout": _spk("fullscreen_punch"),
                "transition": "morph",
                "lines": [reveal_text],
                "highlight_word": slam_hi,
                "punch_word": punch_word or slam_hi,
            }),
        ]
    else:
        # 5 calm alternating editorial scenes (~3.0-5.0s each) for longer clips
        secondary_cutaway = (
            contrast_cutaway
            if (has_contrast and primary_cutaway is not contrast_cutaway)
            else {
                "type": "split_flow",
                "speaker_layout": _spk("hidden"),
                "transition": "morph",
                "title": topic_clean or "Alur perubahan nyata",
                "nodes": flow_nodes,
            }
        )
        specs = [
            (0.20, {
                "type": _scene_type("speaker_punch"),
                "speaker_layout": _spk("fullscreen_punch"),
                "transition": "morph",
                "lines": slam_lines,
                "highlight_word": slam_hi,
            }),
            (0.22, primary_cutaway),
            (0.18, {
                "type": _scene_type("speaker_punch"),
                "speaker_layout": _spk("fullscreen_punch"),
                "transition": "morph",
                "lines": slam_lines,
                "highlight_word": slam_hi,
            }),
            (0.22, secondary_cutaway),
            (0.18, {
                "type": _scene_type("speaker_punch"),
                "speaker_layout": _spk("fullscreen_punch"),
                "transition": "morph",
                "lines": [reveal_text],
                "highlight_word": slam_hi,
                "punch_word": punch_word or slam_hi,
            }),
        ]

    scenes: list[dict[str, Any]] = []
    cursor_s = 0.0
    for idx, (weight, payload) in enumerate(specs):
        is_last = idx == len(specs) - 1
        end_s = dur if is_last else min(dur - 0.3, round(cursor_s + dur * weight, 3))
        if end_s <= cursor_s + 0.4:
            continue
        scenes.append({
            "id": f"scene-{idx + 1}",
            **payload,
            "start_s": round(cursor_s, 3),
            "end_s": round(end_s, 3),
        })
        cursor_s = end_s

    if scenes:
        scenes[0]["start_s"] = 0.0
        scenes[-1]["end_s"] = round(dur, 3)
    return scenes


def sanitize_scenes(raw_scenes: Any, duration: float, *, mode: str = "hybrid") -> list[dict[str, Any]]:
    """Normalize LLM or user-supplied v2 `scenes[]` into Remotion-safe choreographed dicts."""
    if not isinstance(raw_scenes, list):
        return []
    dur = max(0.5, float(duration))
    is_faceless = mode == "faceless"
    out: list[dict[str, Any]] = []

    for idx, s in enumerate(raw_scenes[:24]):
        if not isinstance(s, dict):
            continue
        stype = str(s.get("type") or "kinetic_slam").lower()
        if stype not in MOTION_SCENE_TYPES:
            stype = "kinetic_slam"
        if is_faceless and stype == "speaker_punch":
            stype = "kinetic_slam"

        spk = str(s.get("speaker_layout") or ("hidden" if is_faceless else "pip_tr")).lower()
        if spk not in SPEAKER_LAYOUTS:
            spk = "hidden" if is_faceless else "pip_tr"
        if is_faceless:
            spk = "hidden"
        elif mode == "talking_overlay" and spk == "hidden":
            spk = "pip_tr"

        trans = str(s.get("transition") or "morph").lower()
        if trans not in SCENE_TRANSITIONS:
            trans = "morph"

        try:
            start_s = max(0.0, min(dur - 0.3, float(s.get("start_s", 0.0))))
            end_s = max(start_s + 0.4, min(dur, float(s.get("end_s", start_s + 2.0))))
        except (TypeError, ValueError):
            continue

        item: dict[str, Any] = {
            "id": str(s.get("id") or f"scene-{idx + 1}"),
            "type": stype,
            "start_s": round(start_s, 3),
            "end_s": round(end_s, 3),
            "speaker_layout": spk,
            "transition": trans,
        }
        for key, max_len in (
            ("eyebrow", 42),
            ("highlight_word", 36),
            ("subline", 140),
            ("title", 120),
            ("window_title", 48),
            ("meter_label", 32),
            ("strike_label", 28),
            ("strike_text", 72),
            ("reveal_label", 28),
            ("reveal_text", 84),
            ("metric_prefix", 12),
            ("metric_suffix", 16),
            ("metric_display", 24),
            ("punch_word", 32),
        ):
            if s.get(key) is not None:
                item[key] = str(s[key]).strip()[:max_len]

        if isinstance(s.get("lines"), list):
            clean_lines = [str(x).strip()[:48] for x in s["lines"] if str(x).strip()][:4]
            if clean_lines:
                item["lines"] = clean_lines

        if isinstance(s.get("nodes"), list):
            clean_nodes = []
            for n_idx, node in enumerate(s["nodes"][:4]):
                if not isinstance(node, dict):
                    continue
                lbl = str(node.get("label") or "").strip()[:48]
                if lbl:
                    clean_nodes.append({
                        "badge": str(node.get("badge") or f"0{n_idx + 1}")[:8],
                        "label": lbl,
                        "detail": str(node.get("detail") or "").strip()[:72],
                        "accent": bool(node.get("accent", False)),
                    })
            if clean_nodes:
                item["nodes"] = clean_nodes

        if isinstance(s.get("checklist"), list):
            clean_chk = []
            for chk in s["checklist"][:4]:
                if not isinstance(chk, dict):
                    continue
                lbl = str(chk.get("label") or "").strip()[:56]
                if lbl:
                    clean_chk.append({
                        "label": lbl,
                        "sublabel": str(chk.get("sublabel") or "").strip()[:64],
                        "checked": bool(chk.get("checked", False)),
                    })
            if clean_chk:
                item["checklist"] = clean_chk

        for num_key in ("meter_from", "meter_to", "metric_value"):
            if s.get(num_key) is not None:
                try:
                    item[num_key] = float(s[num_key])
                except (TypeError, ValueError):
                    pass

        if isinstance(s.get("bars"), list):
            clean_bars = []
            for bar in s["bars"][:5]:
                if not isinstance(bar, dict):
                    continue
                lbl = str(bar.get("label") or "").strip()[:36]
                try:
                    val = float(bar.get("value", 0))
                except (TypeError, ValueError):
                    continue
                if lbl:
                    clean_bars.append({
                        "label": lbl,
                        "value": val,
                        "unit": str(bar.get("unit") or "")[:10],
                        "accent": bool(bar.get("accent", False)),
                    })
            if clean_bars:
                item["bars"] = clean_bars

        out.append(item)

    out.sort(key=lambda x: x["start_s"])
    return out


def _build_base_video_filter(
    info: renderer.VideoInfo,
    tw: int,
    th: int,
    *,
    layout_mode: str = "portrait",
    face_center_expr: Optional[str] = None,
    pan_x: Optional[float] = None,
    background_blur: int = 20,
) -> str:
    is_vertical = info.height >= info.width
    mode = layout_mode if layout_mode in ("background", "landscape", "portrait", "split") else "portrait"

    if mode == "landscape":
        return (
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=decrease,"
            f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[v]"
        )
    if mode == "background":
        blur = f",boxblur={int(background_blur)}:2" if background_blur and background_blur > 0 else ""
        return (
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=increase,"
            f"crop={tw}:{th}{blur},eq=brightness=-0.08[bg];"
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v]"
        )
    if mode == "split" and not is_vertical:
        half = th // 2
        return (
            f"[0:v]crop=iw/2:ih:0:0,scale={tw}:{half},setsar=1[top];"
            f"[0:v]crop=iw/2:ih:iw/2:0,scale={tw}:{half},setsar=1[bot];"
            f"[top][bot]vstack=inputs=2[v]"
        )
    if is_vertical:
        return (
            f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=increase,"
            f"crop={tw}:{th},setsar=1[v]"
        )
    if face_center_expr:
        crop_x = f"({face_center_expr})*(iw-{tw})"
        return f"[0:v]scale=-2:{th},setsar=1[scl];[scl]crop={tw}:{th}:x='{crop_x}':y=0[v]"
    if pan_x is not None:
        ratio = (max(-1.0, min(1.0, float(pan_x))) + 1.0) / 2.0
        crop_x = f"{ratio:.4f}*(iw-{tw})"
        return f"[0:v]scale=-2:{th},setsar=1[scl];[scl]crop={tw}:{th}:x='{crop_x}':y=0[v]"
    return (
        f"[0:v]scale={tw}:{th}:force_original_aspect_ratio=increase,"
        f"crop={tw}:{th},setsar=1[v]"
    )


def prepare_clip_media(
    source: Path,
    *,
    start: float,
    end: float,
    public_dir: Path,
    work_dir: Path,
    info: renderer.VideoInfo,
    target_w: int,
    target_h: int,
    fps: int = 30,
    face_tracking: bool = True,
    pan_x: Optional[float] = None,
    layout_mode: str = "portrait",
    background_blur: int = 20,
    audio: Optional[dict] = None,
    faceless: bool = False,
    token=None,
) -> tuple[str, float, bool]:
    """Preprocess the clip window via FFmpeg into `public_dir` for fast Remotion intake."""
    public_dir.mkdir(parents=True, exist_ok=True)
    duration = max(0.5, float(end) - float(start))

    audio_cfg = audio or {}
    bgm_track = audio_cfg.get("bgm_track")
    bgm_path = renderer.resolve_bgm_track(bgm_track) if bgm_track else None
    has_audio = bool(info.has_audio or bgm_path is not None)

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(source),
    ]
    bgm_index: Optional[int] = None
    if bgm_path is not None:
        cmd += ["-stream_loop", "-1", "-i", str(bgm_path)]
        bgm_index = 1

    bgm_volume = audio_cfg.get("bgm_volume", config.BGM_DEFAULT_VOLUME)
    try:
        bgm_volume = max(0.0, min(1.0, float(bgm_volume)))
    except (TypeError, ValueError):
        bgm_volume = config.BGM_DEFAULT_VOLUME
    bgm_duck = bool(audio_cfg.get("bgm_duck", False))

    if faceless:
        if not has_audio:
            return "", duration, False
        out_name = "clip.m4a"
        out_file = public_dir / out_name
        if bgm_index is not None:
            af = renderer.build_audio_filter(
                has_source_audio=info.has_audio,
                bgm_index=bgm_index,
                bgm_volume=bgm_volume,
                duck=bgm_duck,
                loudnorm=config.AUDIO_LOUDNORM_FILTER,
            )
            cmd += ["-filter_complex", af, "-map", "[aout]", "-vn", "-c:a", "aac", "-b:a", "128k", "-shortest", str(out_file)]
        else:
            if config.AUDIO_LOUDNORM_FILTER:
                cmd += ["-filter:a", config.AUDIO_LOUDNORM_FILTER]
            cmd += ["-vn", "-map", "0:a?", "-c:a", "aac", "-b:a", "128k", str(out_file)]
    else:
        face_center_expr: Optional[str] = None
        if (
            layout_mode == "portrait"
            and not (info.height >= info.width)
            and face_tracking
        ):
            try:
                from app.media.facetrack import track_faces
                ft = track_faces(source, start, end, work_dir / "ft")
                face_center_expr = ft.ffmpeg_center_expr()
            except Exception as exc:  # noqa: BLE001
                log.warning("Face tracking gagal untuk Remotion preprocess, fallback tengah: %s", exc)

        eff_pan = renderer._clamp_pan_x(pan_x)
        if face_center_expr or layout_mode != "portrait":
            eff_pan = None

        vf = _build_base_video_filter(
            info, target_w, target_h,
            layout_mode=layout_mode,
            face_center_expr=face_center_expr,
            pan_x=eff_pan,
            background_blur=background_blur,
        )
        out_name = "clip.mp4"
        out_file = public_dir / out_name
        if bgm_index is not None:
            af = renderer.build_audio_filter(
                has_source_audio=info.has_audio,
                bgm_index=bgm_index,
                bgm_volume=bgm_volume,
                duck=bgm_duck,
                loudnorm=config.AUDIO_LOUDNORM_FILTER,
            )
            cmd += ["-filter_complex", f"{vf};{af}", "-map", "[v]", "-map", "[aout]"]
        else:
            cmd += ["-filter_complex", vf, "-map", "[v]"]
            if info.has_audio:
                if config.AUDIO_LOUDNORM_FILTER:
                    cmd += ["-filter:a", config.AUDIO_LOUDNORM_FILTER]
                cmd += ["-map", "0:a?"]

        cmd += [
            "-r", str(fps),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-pix_fmt", "yuv420p",
        ]
        if has_audio:
            cmd += ["-c:a", "aac", "-b:a", "128k"]
        if bgm_index is not None:
            cmd += ["-shortest"]
        cmd += ["-movflags", "+faststart", "-threads", str(config.FFMPEG_THREADS), str(out_file)]

    if token is not None:
        from app.cancel import run as _run
        token.check()
        proc = _run(cmd, token=token, timeout=600)
    else:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)

    if proc.returncode != 0 or not out_file.is_file() or out_file.stat().st_size == 0:
        raise RenderError(f"FFmpeg preprocess Remotion gagal: {(proc.stderr or '').strip()[-500:]}")
    return out_name, duration, has_audio


def render_clip_remotion(
    source: Path,
    segments: list[Segment],
    *,
    start: float,
    end: float,
    out_path: Path,
    work_dir: Path,
    hook_text: str = "",
    topic: str = "",
    template: Optional[dict] = None,
    motion: Optional[dict] = None,
    info: Optional[renderer.VideoInfo] = None,
    audio: Optional[dict] = None,
    token=None,
    clip_segments: Optional[list[dict]] = None,
) -> Path:
    """Render a vertical/square short via Remotion `ClaudeMotionShort` composition."""
    if token is not None:
        token.check()

    cli_cmd = resolve_remotion_cli()
    if cli_cmd is None:
        _, reason = is_remotion_available()
        raise RenderError(f"Remotion belum siap: {reason}")

    face_tracking_disabled = False
    if clip_segments:
        info = info or renderer.probe_video(source, token=token)
        ranges = renderer.clamp_segment_ranges(clip_segments, info.duration)
        if ranges:
            source = renderer._concat_segment_ranges(source, ranges, work_dir, info, token=token)
            if segments:
                segments = renderer.rebase_segments(segments, ranges)
            start = 0.0
            end = sum(r["end_s"] - r["start_s"] for r in ranges)
            info = None
            face_tracking_disabled = True

    info = info or renderer.probe_video(source, token=token)
    sub_cfg = (template or {}).get("subtitle", {}) if template else {}
    vid_cfg = (template or {}).get("video", {}) if template else {}
    hook_cfg = (template or {}).get("hook", {}) if template else {}
    motion_cfg = dict(motion or {})

    mode = str(motion_cfg.get("mode") or "hybrid").lower()
    if mode not in MOTION_MODES:
        mode = "hybrid"
    theme = str(motion_cfg.get("theme") or "claude_editorial").lower()
    if theme not in MOTION_THEMES:
        theme = "claude_editorial"

    aspect = vid_cfg.get("aspect")
    target_w, target_h = renderer.resolve_canvas(aspect)
    fps = max(15, min(60, int(config.REMOTION_FPS or 30)))

    work_dir.mkdir(parents=True, exist_ok=True)
    public_dir = work_dir / "public"
    media_file, duration, has_audio = prepare_clip_media(
        source,
        start=start,
        end=end,
        public_dir=public_dir,
        work_dir=work_dir,
        info=info,
        target_w=target_w,
        target_h=target_h,
        fps=fps,
        face_tracking=(not face_tracking_disabled) and bool(vid_cfg.get("face_tracking", True)),
        pan_x=vid_cfg.get("pan_x"),
        layout_mode=str(vid_cfg.get("layout_mode", "portrait")),
        background_blur=int(vid_cfg.get("background_blur", 20)),
        audio=audio,
        faceless=(mode == "faceless"),
        token=token,
    )

    words = extract_clip_words(
        segments,
        start,
        end,
        words_override=sub_cfg.get("words_override"),
    )

    show_hook = bool(motion_cfg.get("show_hook", True)) and bool((hook_text or "").strip())
    show_captions = bool(
        motion_cfg.get(
            "show_captions",
            sub_cfg.get("subtitles_enabled", sub_cfg.get("enabled", True)),
        )
    )
    hook_duration_s = float(
        motion_cfg.get("hook_duration_s")
        or hook_cfg.get("display_seconds")
        or 3.0
    )
    hook_duration_s = max(0.8, min(duration * 0.6, hook_duration_s))

    raw_beats = motion_cfg.get("beats")
    if isinstance(raw_beats, list) and len(raw_beats) > 0:
        beats = sanitize_beats(raw_beats, duration, mode=mode)
    elif motion_cfg.get("beats") == []:
        beats = []
    else:
        beats = build_default_beats(
            words,
            duration,
            hook_text=hook_text,
            topic=topic,
            mode=mode,
            hook_duration_s=hook_duration_s,
        )

    raw_scenes = motion_cfg.get("scenes")
    if isinstance(raw_scenes, list) and len(raw_scenes) > 0:
        scenes = sanitize_scenes(raw_scenes, duration, mode=mode)
    elif motion_cfg.get("scenes") == []:
        scenes = []
    else:
        scenes = build_default_scenes(
            words,
            duration,
            hook_text=hook_text,
            topic=topic,
            mode=mode,
        )

    wm_raw = vid_cfg.get("watermark") if isinstance(vid_cfg.get("watermark"), dict) else None
    watermark = None
    if wm_raw and wm_raw.get("enabled") and wm_raw.get("text"):
        watermark = {
            "enabled": True,
            "text": str(wm_raw.get("text"))[:80],
            "position": str(wm_raw.get("position") or "tr"),
            "opacity": float(wm_raw.get("opacity", 0.72)),
        }

    duration_frames = max(fps, int(round(duration * fps)))
    props = {
        "width": target_w,
        "height": target_h,
        "fps": fps,
        "durationInFrames": duration_frames,
        "mode": mode,
        "theme": theme,
        "hookText": (hook_text or "").strip(),
        "hookDurationS": round(hook_duration_s, 2),
        "showHook": show_hook,
        "showCaptions": show_captions,
        "topic": (topic or "").strip(),
        "mediaFile": media_file or None,
        "hasAudio": has_audio,
        "words": words,
        "scenes": scenes,
        "beats": beats,
        "watermark": watermark,
    }

    props_path = work_dir / "props.json"
    props_path.write_text(json.dumps(props, ensure_ascii=False, indent=2), encoding="utf-8")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Keep `.mp4` suffix on the atomic temp file so Remotion validates container type.
    part_path = out_path.with_name(f"{out_path.stem}.part{out_path.suffix}")
    cmd = [
        *cli_cmd,
        "render",
        "src/index.ts",
        "ClaudeMotionShort",
        str(part_path.resolve()),
        "--props",
        str(props_path.resolve()),
        "--public-dir",
        str(public_dir.resolve()),
        "--codec",
        "h264",
        "--pixel-format",
        "yuv420p",
        "--concurrency",
        str(max(1, int(config.REMOTION_CONCURRENCY or 2))),
        "--overwrite",
    ]

    log.info(
        "Rendering Remotion clip (mode=%s, theme=%s, %.1fs, %d beats) -> %s",
        mode, theme, duration, len(beats), out_path.name,
    )
    try:
        if token is not None:
            from app.cancel import run as _run
            proc = _run(
                cmd,
                token=token,
                timeout=config.REMOTION_TIMEOUT_S,
                cwd=str(config.REMOTION_DIR),
            )
        else:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=config.REMOTION_TIMEOUT_S,
                cwd=str(config.REMOTION_DIR),
            )
        if proc.returncode != 0:
            err_tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-800:]
            raise RenderError(f"Remotion render gagal (rc={proc.returncode}): {err_tail}")
        if not part_path.exists() or part_path.stat().st_size == 0:
            raise RenderError("Remotion menghasilkan file kosong")
        os.replace(part_path, out_path)
    finally:
        if part_path.exists():
            part_path.unlink(missing_ok=True)

    renderer._apply_faststart(out_path, token=token)
    return out_path
