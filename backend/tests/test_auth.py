"""Authentication, authorization, session, and request-protection tests."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import config
from app.api import routes_auth, routes_score
from app.main import app
from app.models import db
from app.security.passwords import hash_password
from app.security.sessions import hash_session_token


def configure_auth_runtime(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(db, "DATABASE_PATH", tmp_path / "sentinel.sqlite3")
    routes_auth.login_limiter.clear()


def seed_user(username: str = "admin@example.com", password: str = "correct-password", role: str = "ADMIN", status: str = "ACTIVE") -> None:
    db.create_user(username, hash_password(password), role, status)


def csrf_token(client: TestClient) -> str:
    response = client.get("/api/v1/auth/csrf")
    assert response.status_code == 200
    return response.json()["csrf_token"]


def login(client: TestClient, username: str = "admin@example.com", password: str = "correct-password"):
    token = csrf_token(client)
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
        headers={config.CSRF_HEADER_NAME: token},
    )


def test_password_hashing_and_malformed_hash() -> None:
    encoded = hash_password("correct-password")
    assert encoded.startswith("$argon2id$")
    from app.security.passwords import verify_password

    assert verify_password("correct-password", encoded)
    assert not verify_password("wrong-password", encoded)
    assert not verify_password("correct-password", "not-a-password-hash")


def test_login_success_me_and_safe_response(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    configure_auth_runtime(monkeypatch, tmp_path)
    seed_user()
    with TestClient(app) as client:
        response = login(client)
        assert response.status_code == 200
        assert response.json() == {"user": {"id": 1, "username": "admin@example.com", "role": "ADMIN", "status": "ACTIVE"}}
        assert "password_hash" not in response.text
        assert "correct-password" not in response.text
        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["username"] == "admin@example.com"
        assert "password_hash" not in me.text


def test_login_errors_are_generic_for_wrong_missing_disabled_and_malformed_users(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    configure_auth_runtime(monkeypatch, tmp_path)
    seed_user("disabled@example.com", status="DISABLED")
    db.create_user("malformed@example.com", "not-a-valid-hash", "ANALYST")
    with TestClient(app) as client:
        wrong = login(client, password="wrong-password")
        missing = login(client, username="missing@example.com")
        disabled = login(client, username="disabled@example.com")
        malformed = login(client, username="malformed@example.com")
        assert {item.status_code for item in (wrong, missing, disabled, malformed)} == {401}
        assert {item.json()["error"]["message"] for item in (wrong, missing, disabled, malformed)} == {"Invalid credentials"}


def test_session_is_opaque_persisted_hashed_and_rotated(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    configure_auth_runtime(monkeypatch, tmp_path)
    seed_user()
    with TestClient(app) as client:
        assert login(client).status_code == 200
        old_token = client.cookies.get(config.SESSION_COOKIE_NAME)
        assert old_token
        assert "token" not in client.get("/api/v1/auth/me").text.lower()
        csrf = client.cookies.get(config.CSRF_COOKIE_NAME)
        rotated = client.post("/api/v1/auth/rotate-session", headers={config.CSRF_HEADER_NAME: csrf})
        assert rotated.status_code == 200
        new_token = client.cookies.get(config.SESSION_COOKIE_NAME)
        assert new_token and new_token != old_token
        with sqlite3.connect(db.DATABASE_PATH) as connection:
            row = connection.execute("SELECT token_hash, revoked_at FROM sessions WHERE token_hash = ?", (hash_session_token(old_token),)).fetchone()
            assert row is not None
            assert row[0] == hash_session_token(old_token)
            assert old_token not in row[0]
            assert row[1] is not None


def test_session_expiration_and_idle_expiration(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    configure_auth_runtime(monkeypatch, tmp_path)
    seed_user()
    with TestClient(app) as client:
        assert login(client).status_code == 200
        token = client.cookies.get(config.SESSION_COOKIE_NAME)
        assert token
        expired = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        with sqlite3.connect(db.DATABASE_PATH) as connection:
            connection.execute("UPDATE sessions SET expires_at = ? WHERE token_hash = ?", (expired, hash_session_token(token)))
        assert client.get("/api/v1/auth/me").status_code == 401

    configure_auth_runtime(monkeypatch, tmp_path / "idle")
    seed_user()
    with TestClient(app) as client:
        assert login(client).status_code == 200
        token = client.cookies.get(config.SESSION_COOKIE_NAME)
        assert token
        stale = (datetime.now(UTC) - timedelta(seconds=config.SESSION_IDLE_SECONDS + 1)).isoformat()
        with sqlite3.connect(db.DATABASE_PATH) as connection:
            connection.execute("UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", (stale, hash_session_token(token)))
        assert client.get("/api/v1/auth/me").status_code == 401


def test_logout_revokes_session_and_is_idempotent(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    configure_auth_runtime(monkeypatch, tmp_path)
    seed_user()
    with TestClient(app) as client:
        assert login(client).status_code == 200
        csrf = client.cookies.get(config.CSRF_COOKIE_NAME)
        assert client.post("/api/v1/auth/logout", headers={config.CSRF_HEADER_NAME: csrf}).status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401
        assert client.post("/api/v1/auth/logout").status_code == 200


@pytest.mark.parametrize("path,method", [("/api/v1/transactions", "get"), ("/api/v1/model/metadata", "get"), ("/api/v1/metrics", "get"), ("/api/v1/evidence/unknown", "get"), ("/api/v1/transactions/score", "post"), ("/api/v1/evidence", "post")])
def test_sensitive_routes_require_authentication(monkeypatch: pytest.MonkeyPatch, tmp_path, path: str, method: str) -> None:
    configure_auth_runtime(monkeypatch, tmp_path)
    with TestClient(app) as client:
        response = client.post(path, json={}) if method == "post" else client.get(path)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "authentication_required"


@pytest.mark.parametrize("role", ["ANALYST", "ADMIN"])
def test_authenticated_analyst_and_admin_can_use_normal_apis(monkeypatch: pytest.MonkeyPatch, tmp_path, role: str) -> None:
    configure_auth_runtime(monkeypatch, tmp_path)
    seed_user(role=role)
    with TestClient(app) as client:
        assert login(client).status_code == 200
        assert client.get("/api/v1/transactions").status_code == 200
        assert client.get("/api/v1/metrics").status_code == 200
        assert client.get("/api/v1/model/metadata").status_code == 200


def test_csrf_rejects_missing_or_invalid_token_and_accepts_valid_token(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    configure_auth_runtime(monkeypatch, tmp_path)
    seed_user()
    with TestClient(app) as client:
        assert login(client).status_code == 200
        assert client.post("/api/v1/auth/rotate-session").status_code == 403
        assert client.post("/api/v1/auth/rotate-session", headers={config.CSRF_HEADER_NAME: "invalid"}).status_code == 403
        csrf = client.cookies.get(config.CSRF_COOKIE_NAME)
        assert client.post("/api/v1/auth/rotate-session", headers={config.CSRF_HEADER_NAME: csrf}).status_code == 200


def test_login_rate_limit_does_not_enumerate_users(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    configure_auth_runtime(monkeypatch, tmp_path)
    seed_user()
    with TestClient(app) as client:
        first = login(client, password="wrong-password")
        absent = login(client, username="absent@example.com")
        assert first.status_code == absent.status_code == 401
        assert first.json()["error"]["message"] == absent.json()["error"]["message"] == "Invalid credentials"
        for _ in range(config.LOGIN_RATE_LIMIT_MAX_ATTEMPTS - 1):
            assert login(client, password="wrong-password").status_code == 401
        limited = login(client, password="wrong-password")
        assert limited.status_code == 429
        assert limited.json()["error"]["message"] == "Too many authentication attempts"


def test_cors_is_explicit_and_credentialed(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    configure_auth_runtime(monkeypatch, tmp_path)
    with TestClient(app) as client:
        response = client.options(
            "/api/v1/auth/me",
            headers={"Origin": "http://127.0.0.1:5174", "Access-Control-Request-Method": "GET"},
        )
        assert response.status_code == 200
        assert response.headers.get("access-control-allow-credentials") == "true"
        assert response.headers.get("access-control-allow-origin") == "http://127.0.0.1:5174"
        assert response.headers.get("access-control-allow-origin") != "*"
