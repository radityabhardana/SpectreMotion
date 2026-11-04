"""Tests for Authentication System: Login, Register, Session Cookies, and Topbar Integration."""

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


def test_login_page_renders_with_tabs_and_setup_banner():
    res = client.get("/login")
    assert res.status_code == 200
    assert "Masuk" in res.text
    assert "Daftar" in res.text or "Setup Admin" in res.text
    assert "SpectreMotion" in res.text
    # When 0 users, setup admin banner should be present
    assert "Setup Akun Admin Pertama" in res.text


def test_register_first_user_admin_and_auto_login():
    res = client.post("/register", data={
        "username": "superadmin",
        "password": "secretpassword",
        "confirm_password": "secretpassword",
    }, follow_redirects=False)

    assert res.status_code == 303
    assert res.headers["location"] == "/studio"
    assert "session" in res.cookies

    # Verify user in database
    user = auth.authenticate("superadmin", "secretpassword")
    assert user is not None
    assert user.username == "superadmin"
    assert user.is_admin is True

    # Test /api/auth/me
    client.cookies.set("session", res.cookies["session"])
    res_me = client.get("/api/auth/me")
    assert res_me.status_code == 200
    data = res_me.json()
    assert data["authenticated"] is True
    assert data["username"] == "superadmin"
    assert data["is_admin"] is True


def test_register_second_user_is_regular_member(monkeypatch):
    monkeypatch.setenv("SPECTRE_ALLOW_REGISTER", "1")
    auth.create_user("firstadmin", "pass1234", is_admin=True)

    res = client.post("/register", data={
        "username": "editor1",
        "password": "mypassword123",
        "confirm_password": "mypassword123",
    }, follow_redirects=False)

    assert res.status_code == 303
    user2 = auth.authenticate("editor1", "mypassword123")
    assert user2 is not None
    assert user2.username == "editor1"
    assert user2.is_admin is False


def test_register_validation_errors(monkeypatch):
    monkeypatch.setenv("SPECTRE_ALLOW_REGISTER", "1")
    # Empty username
    r1 = client.post("/register", data={
        "username": "   ",
        "password": "validpassword",
        "confirm_password": "validpassword",
    })
    assert r1.status_code == 400
    assert "Username tidak boleh kosong" in r1.text

    # Password too short
    r2 = client.post("/register", data={
        "username": "someuser",
        "password": "123",
        "confirm_password": "123",
    })
    assert r2.status_code == 400
    assert "minimal 6 karakter" in r2.text

    # Password mismatch
    r3 = client.post("/register", data={
        "username": "someuser",
        "password": "password123",
        "confirm_password": "password999",
    })
    assert r3.status_code == 400
    assert "tidak cocok" in r3.text

    # Duplicate username
    auth.create_user("existinguser", "password123")
    r4 = client.post("/register", data={
        "username": "existinguser",
        "password": "password123",
        "confirm_password": "password123",
    })
    assert r4.status_code == 400
    assert "sudah dipakai" in r4.text


def test_login_success_and_failure():
    auth.create_user("studiolead", "password123")

    # Failure with wrong password
    res_fail = client.post("/login", data={
        "username": "studiolead",
        "password": "wrongpassword",
    })
    assert res_fail.status_code == 401
    assert "salah" in res_fail.text

    # Failure with non-existent user
    res_fail2 = client.post("/login", data={
        "username": "nobody",
        "password": "password123",
    })
    assert res_fail2.status_code == 401
    assert "salah" in res_fail2.text

    # Success
    res_ok = client.post("/login", data={
        "username": "studiolead",
        "password": "password123",
    }, follow_redirects=False)
    assert res_ok.status_code == 303
    assert "session" in res_ok.cookies


def test_logout_clears_session():
    user = auth.create_user("testlogout", "password123")
    token = auth.create_session(user.id)
    client.cookies.set("session", token)

    # Confirm logged in
    res_me = client.get("/api/auth/me")
    assert res_me.json()["authenticated"] is True

    # Logout via GET or POST
    res_logout = client.get("/logout", follow_redirects=False)
    assert res_logout.status_code == 303
    assert auth.resolve_session(token) is None


def test_already_logged_in_redirects_from_login_page():
    user = auth.create_user("loggedinuser", "password123")
    token = auth.create_session(user.id)
    client.cookies.set("session", token)

    res = client.get("/login", follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == "/studio"


def test_topbar_displays_user_chip_when_logged_in():
    user = auth.create_user("creator_alpha", "password123", is_admin=True)
    token = auth.create_session(user.id)
    client.cookies.set("session", token)

    res_index = client.get("/studio")
    assert res_index.status_code == 200
    assert "creator_alpha" in res_index.text
    assert "Admin" in res_index.text
    assert "Keluar" in res_index.text

    res_history = client.get("/history")
    assert res_history.status_code == 200
    assert "creator_alpha" in res_history.text
    assert "Keluar" in res_history.text
