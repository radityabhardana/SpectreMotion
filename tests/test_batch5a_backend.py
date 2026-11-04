"""Batch 5a backend: /api/system/health indicator + preset Brand Kit
(style_overrides) on /api/presets. Hermetic — temp DB/paths, no network/ffmpeg.
"""

import pytest
from fastapi.testclient import TestClient

from app import config, storage


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    dbp = tmp_path / "app.db"
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "TRANSCRIPT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "APP_TOKEN", "")
    monkeypatch.setattr(config, "LLM_DRIVER", "fake")
    monkeypatch.delenv("SPECTRE_PERSONAL", raising=False)
    monkeypatch.delenv("SPECTRE_ALLOW_REGISTER", raising=False)
    for d in (config.UPLOAD_DIR, config.OUTPUT_DIR, config.WORK_DIR):
        d.mkdir(parents=True, exist_ok=True)
    storage.init_db()
    from app import web
    web._HEALTH_CACHE["at"] = 0.0
    web._HEALTH_CACHE["llm"] = None
    yield


@pytest.fixture()
def client():
    from app.web import app
    c = TestClient(app)
    yield c
    c.cookies.clear()


# ---- GET /api/system/health ------------------------------------------------

def test_health_shape_is_complete(client):
    res = client.get("/api/system/health")
    assert res.status_code == 200
    data = res.json()

    for key in ("llm", "whisper", "queue", "storage", "fonts", "version"):
        assert key in data, key

    assert set(data["llm"]) == {"model", "base_url_host", "reachable", "latency_ms", "checked_at"}
    assert data["llm"]["model"] == config.LLM_MODEL
    assert data["llm"]["checked_at"]

    assert set(data["whisper"]) == {"model", "device", "compute_type", "cached_in_hf"}
    assert data["whisper"]["model"] == config.WHISPER_MODEL

    assert set(data["queue"]) == {"queued", "running", "done", "failed", "canceled"}

    assert set(data["storage"]) == {
        "data_dir_bytes", "db_bytes", "disk_free_bytes", "disk_total_bytes",
        "previews", "facetracks", "thumbs", "posters",
    }
    assert data["storage"]["disk_free_bytes"] > 0
    assert data["storage"]["disk_total_bytes"] > 0

    assert data["fonts"]["bundled"] == [
        "Montserrat", "Poppins", "Anton", "Bangers", "Inter", "Plus Jakarta Sans",
    ]
    assert data["fonts"]["subtitle_font_path"]
    assert data["version"]


def test_health_fake_llm_is_unreachable_but_200(client):
    data = client.get("/api/system/health").json()
    assert data["llm"]["reachable"] is False
    assert data["llm"]["latency_ms"] is None
    # host only, never the API key / full URL
    assert "://" not in data["llm"]["base_url_host"]


def test_health_queue_counts_reflect_jobs(client):
    from app.adapters import registry
    q = registry.get_queue()
    a = q.enqueue("ingest", {"source_type": "file"}, dedupe_key="h-a")
    b = q.enqueue("ingest", {"source_type": "file"}, dedupe_key="h-b")
    q.cancel(b)
    data = client.get("/api/system/health").json()
    assert data["queue"]["queued"] >= 1
    assert data["queue"]["canceled"] >= 1
    assert a and b


def test_llm_probe_never_raises_on_connection_error(monkeypatch):
    from app import web
    monkeypatch.setattr(config, "LLM_DRIVER", "openai")
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://127.0.0.1:1")

    def boom(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(web.urllib.request, "urlopen", boom)
    info = web._llm_probe()
    assert info["reachable"] is False
    assert info["latency_ms"] is None
    assert info["base_url_host"] == "127.0.0.1:1"


def test_health_llm_result_is_cached(client, monkeypatch):
    from app import web
    calls = {"n": 0}

    def fake_probe():
        calls["n"] += 1
        return {"model": "m", "base_url_host": "h", "reachable": True,
                "latency_ms": 1, "checked_at": "t"}

    monkeypatch.setattr(web, "_llm_probe", fake_probe)
    assert client.get("/api/system/health").status_code == 200
    assert client.get("/api/system/health").status_code == 200
    assert calls["n"] == 1  # second call served from the 10s cache


# ---- GET /api/presets: Brand Kit style_overrides ---------------------------

_V2_KEYS = {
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


def test_presets_endpoint_includes_brand_kit(client):
    res = client.get("/api/presets")
    assert res.status_code == 200
    presets = res.json()
    assert presets
    from app import presets as presets_mod
    assert len(presets) == len(presets_mod.PRESETS)
    for p in presets:
        assert set(p) >= {"id", "name", "style_overrides"}
        so = p["style_overrides"]
        assert set(so) == {"hook", "subtitle", "video"}
        assert all(isinstance(so[g], dict) for g in so)


def test_every_preset_style_overrides_are_valid(client):
    """Every preset's Brand Kit must pass the render payload validator."""
    from app.web import _validate_style_overrides
    for p in client.get("/api/presets").json():
        so = p["style_overrides"]
        # Raises HTTPException(400) if invalid.
        _validate_style_overrides(so)
        for group, allowed in _V2_KEYS.items():
            assert set(so[group]) <= allowed, (p["id"], group, set(so[group]) - allowed)


def test_brand_kit_actually_differs_from_default():
    from app import presets as presets_mod
    capcut = presets_mod.style_overrides_for("capcut")
    assert capcut["hook"]["box_border_w"] == 24
    assert capcut["subtitle"]["highlight_color"] == "#00FF66"
    # Unknown preset -> empty groups, never an exception.
    assert presets_mod.style_overrides_for("nope") == {"hook": {}, "subtitle": {}, "video": {}}
