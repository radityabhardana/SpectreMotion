"""SPECTRE_PERSONAL=1 skips auth and sends `/` straight to the studio."""

import pytest
from fastapi.testclient import TestClient

from app import auth, config, storage
from app.web import app


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    dbp = tmp_path / "app.db"
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(storage.config, "DB_PATH", dbp)
    monkeypatch.setattr(auth.config, "DB_PATH", dbp)
    storage.init_db()
    yield


client = TestClient(app)


def test_personal_mode_skips_login(monkeypatch):
    monkeypatch.setenv("SPECTRE_PERSONAL", "1")
    res = client.get("/", follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == "/studio"
    # Studio renders without any session cookie, and the account block is hidden
    studio = client.get("/studio")
    assert studio.status_code == 200
    assert "Keluar" not in studio.text
    assert "admin-badge" not in studio.text
    assert client.get("/history").status_code == 200


def test_production_mode_keeps_landing(monkeypatch):
    monkeypatch.delenv("SPECTRE_PERSONAL", raising=False)
    res = client.get("/")
    assert res.status_code == 200
    assert "landing" in res.text
