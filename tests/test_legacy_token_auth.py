"""Tests for constant-time legacy APP_TOKEN verification (including non-ASCII input)."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import auth, config, hookstudio, storage, web
from app.web import app


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    dbp = tmp_path / "app.db"
    monkeypatch.delenv("SPECTRE_PERSONAL", raising=False)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", dbp)
    monkeypatch.setattr(config, "BGM_DIR", tmp_path / "bgm")
    monkeypatch.setattr(config, "TEMPLATE_PATH", tmp_path / "tpl.json")
    monkeypatch.setattr(storage.config, "DB_PATH", dbp)
    monkeypatch.setattr(auth.config, "DB_PATH", dbp)
    monkeypatch.setattr(config, "APP_TOKEN", "super-secret-token")
    storage.init_db()
    if auth.count_users() == 0:
        auth.create_user("admin_token_test", "password123", is_admin=True)
    yield


def test_valid_app_token_header_succeeds():
    client = TestClient(app)
    headers = {"X-App-Token": "super-secret-token"}
    assert client.get("/api/bgm/tracks", headers=headers).status_code == 200
    assert client.get("/api/template", headers=headers).status_code == 200


def test_wrong_app_token_header_and_cookie_returns_401():
    client = TestClient(app)
    for endpoint in ("/api/bgm/tracks", "/api/template"):
        res_header = client.get(endpoint, headers={"X-App-Token": "wrong-token"})
        assert res_header.status_code == 401

        c_cookie = TestClient(app)
        c_cookie.cookies.set("app_token", "wrong-token")
        res_cookie = c_cookie.get(endpoint)
        assert res_cookie.status_code == 401


def test_non_ascii_token_in_auth_helpers_does_not_raise_type_error():
    req = SimpleNamespace(cookies={"app_token": "salah-✨"}, headers={})
    assert web._legacy_token_ok(req) is False
    with pytest.raises(HTTPException) as exc:
        hookstudio._auth(req)
    assert exc.value.status_code == 401


def test_login_form_token_handles_non_ascii_and_valid_token():
    client = TestClient(app)
    bad = client.post("/login", data={"token": "salah-✨"}, follow_redirects=False)
    assert bad.status_code == 401

    ok = client.post(
        "/login", data={"token": "super-secret-token"}, follow_redirects=False
    )
    assert ok.status_code == 303
    assert ok.headers["location"] == "/studio"
