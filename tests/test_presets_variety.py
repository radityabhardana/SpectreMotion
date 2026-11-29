"""Preset variety guarantees: enough distinct built-ins, all valid.

Regression guard for the "presets look near-identical" complaint. Checks:
- >= 16 presets, unique ids and names;
- every preset's style_overrides survive the API validator and only use known keys;
- every explicitly chosen font family maps to a real bundled file (no silent
  libass fallback), and the effective subtitle font resolves to a file;
- >= 10 distinct (subtitle font_name, highlight_color) pairs;
- merge_into_template still returns a new dict without mutating its input.
"""

from __future__ import annotations

import copy

import pytest

from app import presets
from app.media.renderer import _resolve_font_by_name, resolve_font_path

_DEFAULT_SUB = presets.DEFAULT_HOOK_TEMPLATE["subtitle"]


def _chosen_font_names(preset: dict):
    for group in ("hook", "subtitle"):
        name = (preset.get(group) or {}).get("font_name")
        if name:
            yield group, name


def test_at_least_sixteen_presets():
    assert len(presets.PRESETS) >= 16


def test_ids_and_names_unique_and_nonempty():
    names = []
    for pid, preset in presets.PRESETS.items():
        assert isinstance(pid, str) and pid.strip()
        name = preset.get("name")
        assert isinstance(name, str) and name.strip(), f"name kosong untuk {pid}"
        names.append(name)
    assert len(names) == len(set(names)), "ada name preset yang duplikat"


@pytest.mark.parametrize("pid", list(presets.PRESETS))
def test_override_keys_are_known(pid):
    overrides = presets.style_overrides_for(pid)
    for group, allowed in presets._STYLE_KEYS.items():
        for key in overrides.get(group, {}):
            assert key in allowed, (pid, group, key)


@pytest.mark.parametrize("pid", list(presets.PRESETS))
def test_override_passes_api_validation(pid):
    from app.web import _validate_style_overrides

    _validate_style_overrides(presets.style_overrides_for(pid))  # must not raise


@pytest.mark.parametrize("pid", list(presets.PRESETS))
def test_fonts_resolve_to_real_files(pid):
    preset = presets.PRESETS[pid]
    for group, name in _chosen_font_names(preset):
        assert _resolve_font_by_name(name) is not None, (pid, group, name)
        assert resolve_font_path(font_name=name) is not None, (pid, group, name)
    effective = (preset.get("subtitle") or {}).get("font_name") or _DEFAULT_SUB["font_name"]
    assert resolve_font_path(font_name=effective) is not None, (pid, effective)


def test_ten_unique_subtitle_font_color_pairs():
    pairs = set()
    for preset in presets.PRESETS.values():
        sub = preset.get("subtitle") or {}
        font = sub.get("font_name", _DEFAULT_SUB["font_name"])
        hl = sub.get("highlight_color", _DEFAULT_SUB["highlight_color"])
        pairs.add((font, hl))
    assert len(pairs) >= 10, sorted(pairs)


def test_merge_into_template_does_not_mutate():
    tpl = {"hook": {"font_size": 64}, "subtitle": {"highlight_color": "#111111"}}
    snapshot = copy.deepcopy(tpl)
    presets.merge_into_template(tpl, "hormozi")
    assert tpl == snapshot
