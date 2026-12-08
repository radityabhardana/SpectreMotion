"""AI Motion Director: LLM-assisted Minimalist Editorial storyboard generation.

Transforms Whisper word-level timings, hook, and topic into calm, phrase-timed
Claude Motion `scenes[]` JSON suitable for Remotion's `ClaudeMotionShort`.
Always validates, enforces gapless `[0.0, duration]` continuity, normalizes
tone/casing, and falls back seamlessly to `remotion_renderer.build_default_scenes`
when the LLM endpoint is unavailable or returns invalid output.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Optional

from app import config
from app.errors import AnalyzerError
from app.media import analyzer, remotion_renderer

log = logging.getLogger("spectre.motion_director")

SYSTEM_PROMPT = (
    "You are an elite minimalist editorial motion director for vertical short videos "
    "(Anthropic / Apple keynote aesthetic: calm, breathable, zero clutter, natural "
    "sentence case, never ALL-CAPS shouting). "
    "Given timestamped spoken words, hook, and topic, choreograph a gapless sequence "
    "of scenes matching the speaker's exact cadence. "
    "Reply with STRICT JSON only: {\"scenes\": [...]}, no markdown fences or prose."
)

USER_PROMPT_TEMPLATE = """Direct a Minimalist Editorial Claude Motion storyboard for this {duration:.2f}s clip.

MODE: {mode}
HOOK: {hook_text}
TOPIC: {topic}

PACING RULES (strict):
- Cover the ENTIRE timeline gaplessly from 0.0 to {duration:.2f} seconds.
- scene[0].start_s MUST be 0.0, each next scene start_s MUST equal previous end_s, and last scene end_s MUST equal {duration:.2f}.
- Scene duration rhythm:
  * duration < 5.5s: 2 calm scenes.
  * 5.5s <= duration < 14.0s: 2-3 calm scenes (~2.5-4.5s each), alternating speaker <-> 1 clean cutaway.
  * duration >= 14.0s: 4-6 calm scenes (~3.0-5.0s each), alternating speaker <-> clean cutaways.
- In "hybrid" mode, sync cutaways to enter right when key insight/contrast phrases start.
- In "faceless" mode, ALWAYS set "speaker_layout": "hidden" and NEVER use "speaker_punch".
- Write ALL copy in the transcript's language (clean editorial Indonesian or English without filler words).
- NEVER write ALL-CAPS shouting sentences (keep short uppercase acronyms <=4 chars like AI/ROI only).

ALLOWED SCENE TYPES & EXACT SHAPES:
1. "speaker_punch" (clean unobstructed speaker video + boxless lower-third caption):
   {{"id": "s1", "type": "speaker_punch", "start_s": 0.0, "end_s": 2.8, "speaker_layout": "fullscreen_punch", "transition": "morph", "punch_word": "janji"}}
2. "contrast_strike" (use for myths, bad habits, or before->after mindset shift):
   {{"id": "s2", "type": "contrast_strike", "start_s": 2.8, "end_s": 6.2, "speaker_layout": "hidden", "transition": "morph", "strike_text": "bohongin diri sendiri", "reveal_text": "menepati janji ke diri sendiri", "highlight_word": "janji", "subline": "Optional short insight"}}
3. "data_orbit" (use ONLY when a concrete number/percentage/metric is spoken):
   {{"id": "s2", "type": "data_orbit", "start_s": 2.8, "end_s": 6.2, "speaker_layout": "hidden", "transition": "morph", "metric_value": 90, "metric_prefix": "", "metric_suffix": "%", "metric_display": "90%", "title": "Short editorial headline", "subline": "Optional context"}}
4. "kinetic_slam" (standalone punchy statement directly on matte paper):
   {{"id": "s2", "type": "kinetic_slam", "start_s": 2.8, "end_s": 6.2, "speaker_layout": "hidden", "transition": "morph", "lines": ["Short line 1", "Short line 2", "Punchline word"], "highlight_word": "word", "subline": "Optional short note"}}
5. "split_flow" (use ONLY when speaker describes 2-3 sequential steps or cause -> effect):
   {{"id": "s2", "type": "split_flow", "start_s": 2.8, "end_s": 6.2, "speaker_layout": "hidden", "transition": "morph", "title": "Short section title", "nodes": [{{"badge": "01", "label": "Step 1"}}, {{"badge": "02", "label": "Step 2"}}, {{"badge": "03", "label": "Outcome", "accent": true}}]}}

TIMESTAMPED SPEECH:
{transcript_lines}
"""

_HAS_LETTER_RE = re.compile(r"[A-Za-z]")
_KEEP_UPPER_ACRONYMS = frozenset({
    "AI", "API", "BGM", "CEO", "CFO", "CTA", "FPS", "GDP", "HR",
    "ID", "IT", "KPI", "LLM", "PDF", "ROI", "SEO", "TV", "UI", "UK", "US", "UX",
})


@dataclass
class MotionPlanResult:
    """Result returned by the AI Motion Director (or deterministic fallback)."""

    scenes: list[dict[str, Any]]
    source: str  # "llm" | "fallback"
    model: str
    warning: str = ""


def _soften_shouting_caps(text: str) -> str:
    """Convert shouting ALL-CAPS sentences (>12 chars) into natural sentence case."""
    clean = (text or "").strip()
    if len(clean) <= 12 or not _HAS_LETTER_RE.search(clean):
        return clean
    alpha = [ch for ch in clean if ch.isalpha()]
    if len(alpha) >= 8 and all(ch.isupper() for ch in alpha):
        words = []
        for tok in clean.split():
            bare = re.sub(r"[^A-Za-z0-9]", "", tok)
            if bare in _KEEP_UPPER_ACRONYMS:
                words.append(tok)
            else:
                words.append(tok.lower())
        joined = " ".join(words)
        return joined[0].upper() + joined[1:] if joined else clean
    return clean


def _format_timed_transcript(
    words: list[dict[str, Any]],
    duration: float,
    hook_text: str,
    topic: str,
) -> str:
    """Render Whisper word timings into compact timestamped phrases for the LLM prompt."""
    sentences = remotion_renderer._group_sentences(words)
    if sentences:
        lines = [f"[{s['start']:.2f}-{s['end']:.2f}] {s['text']}" for s in sentences]
        return "\n".join(lines)[:6000]
    fallback = hook_text.strip() or topic.strip() or "Highlight utama pembicara."
    return f"[0.00-{duration:.2f}] {fallback}"


def _resolve_llm(llm=None) -> tuple[Any, str]:
    """Return `(llm_client, model_name)` preferring explicit client or MOTION_LLM_MODEL."""
    if llm is not None:
        return llm, str(getattr(llm, "model", None) or config.LLM_MODEL or "custom")
    if config.LLM_DRIVER == "openai" and config.MOTION_LLM_MODEL:
        from app.adapters.llm_openai import OpenAICompatLLM

        client = OpenAICompatLLM(model=config.MOTION_LLM_MODEL)
        return client, client.model
    from app.adapters import registry

    client = registry.get_llm()
    return client, str(getattr(client, "model", None) or config.LLM_MODEL or config.LLM_DRIVER)


def _scene_has_required_content(scene: dict[str, Any]) -> bool:
    """Verify archetype-specific required fields exist before letting Remotion render it."""
    stype = scene.get("type")
    if stype == "speaker_punch":
        return True
    if stype == "contrast_strike":
        return bool((scene.get("strike_text") or "").strip() and (scene.get("reveal_text") or "").strip())
    if stype == "kinetic_slam":
        if scene.get("lines"):
            return True
        if (scene.get("title") or "").strip():
            scene["lines"] = [scene["title"].strip()]
            return True
        return False
    if stype == "data_orbit":
        return scene.get("metric_value") is not None or bool((scene.get("metric_display") or "").strip())
    if stype == "split_flow":
        return isinstance(scene.get("nodes"), list) and len(scene["nodes"]) >= 2
    if stype == "cursor_ui":
        return isinstance(scene.get("checklist"), list) and len(scene["checklist"]) >= 2
    return False


def _extract_scenes_payload(raw_content: str) -> Any:
    """Parse strict or markdown-fenced JSON object `{"scenes": [...]}` or top-level array `[...]`."""
    text = (raw_content or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    first_obj = text.find("{")
    first_arr = text.find("[")
    if first_arr != -1 and (first_obj == -1 or first_arr < first_obj):
        last_arr = text.rfind("]")
        if last_arr > first_arr:
            return json.loads(text[first_arr : last_arr + 1])
    return analyzer._extract_json(text)


def _normalize_directed_scenes(
    raw_scenes: Any,
    duration: float,
    *,
    mode: str = "hybrid",
) -> list[dict[str, Any]]:
    """Sanitize LLM output, soften shouting caps, verify archetypes, and close all gaps."""
    dur = max(1.0, float(duration))
    sanitized = remotion_renderer.sanitize_scenes(raw_scenes, dur, mode=mode)
    valid: list[dict[str, Any]] = []

    for scene in sanitized:
        for txt_key in ("strike_text", "reveal_text", "title", "subline"):
            if scene.get(txt_key):
                scene[txt_key] = _soften_shouting_caps(scene[txt_key])
        if isinstance(scene.get("lines"), list):
            scene["lines"] = [_soften_shouting_caps(ln) for ln in scene["lines"] if _soften_shouting_caps(ln)]
        if not _scene_has_required_content(scene):
            continue
        # Preserve minimalist editorial speaker framing on cutaway archetypes in hybrid mode
        if mode == "hybrid" and scene["type"] != "speaker_punch":
            if scene.get("speaker_layout") not in ("hidden", "split_top", "pip_tr", "medallion"):
                scene["speaker_layout"] = "hidden"
        valid.append(scene)

    if not valid:
        return []

    valid.sort(key=lambda s: float(s["start_s"]))
    # Enforce gapless [0.0, dur] sequence without overlapping or microscopic <0.7s fragments
    merged: list[dict[str, Any]] = []
    for scene in valid:
        if not merged:
            scene["start_s"] = 0.0
            scene["end_s"] = round(min(dur, max(0.8, float(scene["end_s"]))), 3)
            merged.append(scene)
            continue

        prev_end = float(merged[-1]["end_s"])
        cand_end = round(min(dur, float(scene["end_s"])), 3)
        if cand_end - prev_end < 0.7:
            # Drop ultra-short overlapping fragment cleanly
            continue
        scene["start_s"] = round(prev_end, 3)
        scene["end_s"] = cand_end
        merged.append(scene)

    if not merged:
        return []

    merged[0]["start_s"] = 0.0
    merged[-1]["end_s"] = round(dur, 3)
    if merged[-1]["end_s"] - merged[-1]["start_s"] < 0.5 and len(merged) >= 2:
        merged.pop()
        merged[-1]["end_s"] = round(dur, 3)

    # Quality gate: long enough clips in hybrid mode should keep at least 2 scenes + 1 cutaway
    if dur >= 5.5 and len(merged) < 2:
        return []
    if mode == "hybrid" and not any(s["type"] != "speaker_punch" for s in merged):
        return []

    return merged


def generate_motion_plan(
    words: list[dict[str, Any]],
    duration: float,
    *,
    hook_text: str = "",
    topic: str = "",
    mode: str = "hybrid",
    llm=None,
    token=None,
    use_llm: bool = True,
) -> MotionPlanResult:
    """Generate a Claude Motion `scenes[]` plan via LLM with deterministic fallback."""
    if token is not None:
        token.check()

    dur = max(1.0, float(duration))
    eff_mode = mode if mode in remotion_renderer.MOTION_MODES else "hybrid"

    def _fallback(reason: str = "") -> MotionPlanResult:
        scenes = remotion_renderer.build_default_scenes(
            words,
            dur,
            hook_text=hook_text,
            topic=topic,
            mode=eff_mode,
        )
        return MotionPlanResult(
            scenes=scenes,
            source="fallback",
            model="deterministic",
            warning=reason[:240] if reason else "",
        )

    if not use_llm:
        return _fallback()

    model_name = "deterministic"
    try:
        llm_client, model_name = _resolve_llm(llm)
        transcript_lines = _format_timed_transcript(words, dur, hook_text, topic)
        prompt = USER_PROMPT_TEMPLATE.format(
            duration=dur,
            mode=eff_mode,
            hook_text=(hook_text or "").strip() or "(none)",
            topic=(topic or "").strip() or "(general)",
            transcript_lines=transcript_lines,
        )
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]
        if token is not None:
            token.check()
        raw_content = llm_client.chat(messages, json_mode=True)
        if token is not None:
            token.check()

        parsed = _extract_scenes_payload(raw_content)
        if isinstance(parsed, dict):
            raw_scenes = parsed.get("scenes")
        elif isinstance(parsed, list):
            raw_scenes = parsed
        else:
            raw_scenes = None

        normalized = _normalize_directed_scenes(raw_scenes, dur, mode=eff_mode)
        if not normalized:
            raise ValueError("LLM tidak menghasilkan storyboard `scenes[]` yang memenuhi syarat")

        log.info(
            "AI Motion Director (%s) generated %d scenes for %.1fs clip (mode=%s)",
            model_name, len(normalized), dur, eff_mode,
        )
        return MotionPlanResult(
            scenes=normalized,
            source="llm",
            model=model_name,
        )
    except Exception as exc:
        from app.cancel import JobCancelled

        if isinstance(exc, JobCancelled):
            raise
        if isinstance(exc, AnalyzerError):
            log.warning("AI Motion Director LLM gagal (%s), fallback deterministik", exc)
        else:
            log.warning("AI Motion Director parse/validasi gagal (%s), fallback deterministik", exc)
        return _fallback(str(exc))
