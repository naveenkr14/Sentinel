"""Phase 6 permission, account, and migration regressions on isolated stores."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.api import routes_auth
from app.main import app
from app.models import db
from app.security import admin, rate_limit
from app.security.passwords import hash_password
from app.security.persistence import security_write
from app.security.sessions import issue_login_session
from test_api import configure_test_runtime, transaction_payload


PASSWORD = "synthetic-password"
NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture(scope="module")
def fixture_hash():
    return hash_password(PASSWORD)


def _postgres_url():
    url = os.getenv("SENTINEL_POSTGRES_TEST_URL")
    if not url:
        pytest.skip("Set SENTINEL_POSTGRES_TEST_URL to run real PostgreSQL security tests")
    return url


@pytest.fixture(params=["sqlite", "postgresql"])
def backend(request, monkeypatch, tmp_path):
    configure_test_runtime(monkeypatch, tmp_path)
    for flag in ("DEMO_DATA", "HOSTED_DEMO", "LOCAL_PREVIEW", "PRODUCTION", "COOKIE_SECURE"):
        monkeypatch.setattr(config, flag, False)
    routes_auth.login_limiter.clear()
    monkeypatch.setattr(config, "STORAGE_BACKEND", request.param)
    if request.param == "sqlite":
        yield "sqlite"
        return

    from app.storage.postgres import PostgresStore
    from benchmarks.pg_rehearsal import disposable_database
    with disposable_database(_postgres_url()) as (url, _):
        store = PostgresStore(url)
        monkeypatch.setattr(storage, "_postgres", lambda _: store)
        try:
            yield "postgresql"
        finally:
            store.engine.dispose()


@pytest.fixture
def root_operator(backend, fixture_hash):
    row = storage.create_user("operator@example.invalid", fixture_hash, "ADMIN")
    return admin.Operator(row["id"], fixture_hash)


def _login(client, username):
    response = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD, "role": "ADMIN"})
    assert response.status_code == 200
    return response


@pytest.mark.parametrize(("role", "score", "evidence", "audit"), [
    ("ADMIN", True, True, True),
    ("SUPERVISOR", True, True, True),
    ("FRAUD_ANALYST", True, True, False),
    ("AUDITOR", False, True, True),
    ("VIEWER", False, False, False),
])
def test_role_policy_on_versioned_and_legacy_routes(root_operator, role, score, evidence, audit):
    user = admin.create_user(root_operator, "new-role@example.invalid", PASSWORD, role)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/api/v1/transactions").status_code == 401
        identity = _login(client, user["username"]).json()["user"]
        assert identity["role"] == ("ADMIN" if role == "ADMIN" else "ANALYST")
        assert "access_role" not in identity
        csrf = client.get("/api/v1/auth/csrf").json()["csrf_token"]
        raw_cookie = client.cookies[config.SESSION_COOKIE_NAME]
        headers = {"Cookie": f"{config.SESSION_COOKIE_NAME}={raw_cookie}; {config.CSRF_COOKIE_NAME}={csrf}",
                   config.CSRF_HEADER_NAME: csrf}
        for prefix in ("", "/api/v1"):
            assert client.get(prefix + "/transactions", headers=headers).status_code == 200
            assert client.get(prefix + "/metrics", headers=headers).status_code == 200
            assert client.get(prefix + "/evidence/missing", headers=headers).status_code == (404 if evidence else 403)
            response = client.post(prefix + "/score", headers=headers, json=transaction_payload("rbac-example"))
            assert response.status_code == (200 if score else 403)
            if not score:
                assert response.json()["error"]["code"] == "forbidden"
            assert client.post(prefix + "/evidence", headers=headers, json={"transaction_id": "missing"}).status_code == (
                404 if score else 403
            )
        assert client.get("/api/v1/system/settings").status_code == 200
        assert client.get("/api/v1/admin/users").status_code == 404
    actor = admin.authenticate_operator(user["username"], PASSWORD)
    if audit:
        assert any(event["event_type"] == "USER_CREATED" for event in admin.list_events(actor))
    else:
        with pytest.raises(admin.AdminDenied):
            admin.list_events(actor)
    if role != "ADMIN":
        with pytest.raises(admin.AdminDenied):
            admin.list_users(actor)
        with pytest.raises(admin.AdminDenied):
            admin.change_user(actor, user["username"], role="ADMIN")
        with pytest.raises(admin.AdminDenied):
            admin.create_user(actor, "elevation@example.invalid", PASSWORD, "ADMIN")
    else:
        assert all(set(row) == {"id", "username", "role", "status"} for row in admin.list_users(actor))
    assert storage.get_user_by_username("elevation@example.invalid") is None


def test_session_invalidation_and_fixture_cookie_attributes(root_operator, monkeypatch):
    target = admin.create_user(root_operator, "session@example.invalid", PASSWORD, "FRAUD_ANALYST")
    with TestClient(app, base_url="https://testserver") as client:
        monkeypatch.setattr(config, "COOKIE_SECURE", True)
        login = _login(client, target["username"])
        attributes = login.headers["set-cookie"].lower()
        assert all(attr in attributes for attr in ("secure", "httponly", "samesite=lax", "path=/api/v1"))
        token = client.get("/api/v1/auth/csrf").json()["csrf_token"]
        old = client.cookies[config.SESSION_COOKIE_NAME]
        assert client.post("/api/v1/auth/login", json={"username": target["username"], "password": PASSWORD}).status_code == 403
        new = client.post("/api/v1/auth/login", headers={config.CSRF_HEADER_NAME: token},
                          json={"username": target["username"], "password": PASSWORD})
        assert new.status_code == 200 and client.cookies[config.SESSION_COOKIE_NAME] != old
        from app.security.sessions import hash_session_token
        assert storage.get_session_with_user(hash_session_token(old))["revoked_at"]

        admin.change_user(root_operator, target["username"], role="VIEWER")
        assert client.get("/api/v1/auth/me").status_code == 401
        client.cookies.clear()
        _login(client, target["username"])
        admin.change_user(root_operator, target["username"], status="DISABLED")
        assert client.get("/api/v1/auth/me").status_code == 401
        client.cookies.clear()
        rejected = client.post("/api/v1/auth/login", json={"username": target["username"], "password": PASSWORD})
        assert rejected.status_code == 401
        assert rejected.json()["error"]["message"] == "Invalid credentials"

        admin.change_user(root_operator, target["username"], status="ACTIVE")
        _login(client, target["username"])
        old_hash = storage.get_user_by_username(target["username"])["password_hash"]
        admin.reset_password(root_operator, target["username"], "replacement-fixture")
        assert client.get("/api/v1/auth/me").status_code == 401
        assert issue_login_session(target["id"], old_hash, None, None) is None
        client.cookies.clear()
        assert client.post("/api/v1/auth/login", json={"username": target["username"], "password": "replacement-fixture"}).status_code == 200
        assert admin.revoke_sessions(root_operator, target["username"]) == {"revoked": 1}
        assert client.get("/api/v1/auth/me").status_code == 401
    events = admin.list_events(root_operator)
    assert {"ROLE_CHANGED", "PASSWORD_RESET", "SESSION_REVOKED", "USER_DISABLED", "USER_ENABLED", "LOGIN_FAILED"} <= {
        event["event_type"] for event in events
    }
    assert all("password" not in event and "token" not in event for event in events)
    assert PASSWORD not in json.dumps(events, default=str)


def test_concurrent_final_administrator_guard(root_operator, fixture_hash):
    row = storage.create_user("other-admin@example.invalid", fixture_hash, "ADMIN")
    second = admin.Operator(row["id"], fixture_hash)
    barrier = Barrier(2, timeout=10)

    def disable(actor, username):
        barrier.wait()
        try:
            admin.change_user(actor, username, status="DISABLED")
            return "success"
        except storage.DatabaseError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(disable, root_operator, "operator@example.invalid")
        b = pool.submit(disable, second, row["username"])
        assert sorted((a.result(timeout=20), b.result(timeout=20))) == ["Cannot remove the final active administrator", "success"]
    users = [storage.get_user_by_id(actor.user_id) for actor in (root_operator, second)]
    assert sum(user["status"] == "ACTIVE" and user["role"] == "ADMIN" for user in users) == 1


def test_admin_write_rolls_back_when_audit_insert_fails(root_operator, fixture_hash):
    target = storage.create_user("atomic@example.invalid", fixture_hash, "ANALYST")
    storage.create_session(target["id"], "temporary-fixture-hash", NOW, NOW + timedelta(days=90))
    with security_write() as tx:
        if tx.postgres:
            tx.execute("ALTER TABLE security_events ADD CHECK (event_type <> 'ROLE_CHANGED')")
        else:
            tx.execute("""CREATE TRIGGER audit_fixture_failure BEFORE INSERT ON security_events
                          WHEN NEW.event_type = 'ROLE_CHANGED' BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
    with pytest.raises(storage.DatabaseError, match="Security transaction failed"):
        admin.change_user(root_operator, target["username"], role="VIEWER")
    assert storage.get_user_by_id(target["id"])["access_role"] is None
    assert storage.get_session_with_user("temporary-fixture-hash")["revoked_at"] is None
    assert any(event["event_type"] == "ADMIN_FAILED" for event in admin.list_events(root_operator))


def test_rate_limiter_reserves_atomically_and_recovers(monkeypatch):
    ticks = [100.0]
    monkeypatch.setattr(rate_limit, "monotonic", lambda: ticks[0])
    limiter = rate_limit.LoginRateLimiter(2, 30, max_keys=7)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: limiter.reserve("client", "same"), range(20)))
    accepted = [item for item in results if item is not None]
    assert len(accepted) == 2
    assert limiter.reserve("client", "same") is None
    limiter.finish(accepted[0], success=False)
    limiter.finish(accepted[1], success=True)
    assert limiter.reserve("client", "same") is not None
    assert limiter.reserve("address-2", "username-2") is not None
    assert limiter.reserve("address-3", "username-3") is None
    ticks[0] += 31
    assert limiter.reserve("address-3", "username-3") is not None


def test_rate_limiter_bounds_account_and_client_independently():
    limiter = rate_limit.LoginRateLimiter(2, 30)
    for index in range(8):
        assert limiter.reserve(f"address-{index}", "one-account")
    assert limiter.reserve("another-address", "one-account") is None
    for index in range(20):
        assert limiter.reserve("one-address", f"account-{index}")
    assert limiter.reserve("one-address", "another-account") is None


def test_untrusted_forwarded_headers_do_not_change_login_budget(monkeypatch, tmp_path):
    configure_test_runtime(monkeypatch, tmp_path)
    monkeypatch.setattr(routes_auth, "login_limiter", rate_limit.LoginRateLimiter(2, 60))
    with TestClient(app) as client:
        for index in range(3):
            response = client.post("/api/v1/auth/login",
                                   json={"username": "fictional@example.invalid", "password": PASSWORD},
                                   headers={"X-Forwarded-For": f"198.51.100.{index + 1}"})
            assert response.status_code == (401 if index < 2 else 429)
        assert "Retry-After" in response.headers


def test_preview_rejects_forwarded_and_production_bypass(monkeypatch, tmp_path):
    configure_test_runtime(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "LOCAL_PREVIEW", True)
    monkeypatch.setattr(config, "PRODUCTION", False)
    monkeypatch.setattr(config, "COOKIE_SECURE", False)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 51000),
                    headers={"Origin": "http://127.0.0.1:5174"}) as client:
        assert client.get("/api/v1/auth/me").json()["preview"] is True
        assert client.get("/api/v1/transactions", headers={"X-Forwarded-For": "198.51.100.10"}).status_code == 401
        assert client.get("/api/v1/admin/users").status_code == 404
        monkeypatch.setattr(config, "PRODUCTION", True)
        assert client.get("/api/v1/auth/me").status_code == 401


def test_hosted_preview_has_no_security_admin_or_postgres_access(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    code = """
import sys
from pathlib import Path
from fastapi.testclient import TestClient
from app import config, storage
from app.models import db
from app.security import admin
root = Path(sys.argv[1])
config.PROJECT_DIR = root
db.DATABASE_PATH = root / 'hosted.sqlite3'
assets = root / 'frontend' / 'dist'
assets.mkdir(parents=True)
(assets / 'index.html').write_text('<p>fictional demo</p>')
from app.hosted import app
assert storage.active_store() is db
try:
    admin.authenticate_operator('fixture@example.invalid', 'fixture')
except admin.AdminDenied:
    pass
else:
    raise AssertionError('hosted demo allowed operator authentication')
with TestClient(app) as client:
    assert client.get('/api/v1/transactions').status_code == 200
    for path in ('/api/v1/admin/users', '/api/v1/security/audit'):
        assert client.get(path).status_code == 404
    for path in ('/api/v1/transactions/score', '/api/v1/evidence', '/api/v1/admin/users', '/api/v1/admin/roles'):
        assert client.post(path, json={}).status_code == 403
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)], cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(backend), "PYTHONDONTWRITEBYTECODE": "1",
             "SENTINEL_HOSTED_DEMO": "1", "SENTINEL_STORAGE_BACKEND": "postgresql",
             "SENTINEL_DATABASE_URL": "invalid-postgresql-url"},
        capture_output=True, text=True, timeout=70,
    )
    assert result.returncode == 0, result.stderr


def test_sqlite_upgrade_keeps_legacy_roles_and_active_session(tmp_path, monkeypatch, fixture_hash):
    path = tmp_path / "legacy.sqlite3"
    with monkeypatch.context() as legacy:
        legacy.setattr(db, "_MIGRATIONS", db._MIGRATIONS[:4])
        users = [db.create_user(f"{role}@example.invalid", fixture_hash, role, path=path) for role in ("ADMIN", "ANALYST")]
        db.create_session(users[1]["id"], "fixture-hash", NOW, NOW + timedelta(days=90), path)
    db.init_db(path)
    assert [db.get_user_by_id(user["id"], path)["role"] for user in users] == ["ADMIN", "ANALYST"]
    assert all(db.get_user_by_id(user["id"], path)["password_hash"] == fixture_hash for user in users)
    assert db.get_session_with_user("fixture-hash", path)["access_role"] is None


def test_postgres_upgrade_and_downgrade_guard():
    from alembic import command
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError
    from benchmarks.pg_rehearsal import alembic_run, disposable_database

    with disposable_database(_postgres_url(), upgrade=False) as (_, engine):
        alembic_run(engine, command.upgrade, "0001_initial")
        with engine.begin() as connection:
            connection.execute(text("""INSERT INTO public.users(username,password_hash,role,created_at,updated_at)
                                       VALUES ('fixture','fake-hash','ANALYST',now(),now())"""))
        alembic_run(engine, command.upgrade, "head")
        with engine.connect() as connection:
            assert tuple(connection.execute(text("SELECT role, access_role, password_hash FROM public.users")).one()) == (
                "ANALYST", None, "fake-hash"
            )
        alembic_run(engine, command.downgrade, "0001_initial")
        alembic_run(engine, command.upgrade, "head")
        with engine.begin() as connection:
            connection.execute(text("UPDATE public.users SET access_role = 'VIEWER'"))
        with pytest.raises(SQLAlchemyError, match="approved downgrade plan"):
            alembic_run(engine, command.downgrade, "0001_initial")
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT access_role FROM public.users")) == "VIEWER"


def test_copy_preserves_v5_roles_status_and_audit(tmp_path, monkeypatch, fixture_hash):
    from sqlalchemy import text
    from benchmarks.pg_rehearsal import disposable_database
    from migrate_sqlite_to_postgres import migrate

    path = tmp_path / "copy-v5.sqlite3"
    monkeypatch.setattr(db, "DATABASE_PATH", path)
    monkeypatch.setattr(config, "STORAGE_BACKEND", "sqlite")
    legacy = storage.create_user("legacy-admin@example.invalid", fixture_hash, "ADMIN")
    actor = admin.Operator(legacy["id"], fixture_hash)
    target = admin.create_user(actor, "copied@example.invalid", PASSWORD, "AUDITOR")
    admin.change_user(actor, target["username"], status="DISABLED")
    with disposable_database(_postgres_url()) as (_, engine):
        assert migrate(path, engine)["rows"]["security_events"] == 2
        report = migrate(path, engine, apply=True)
        assert report["rows"]["users"] == 2 and report["rows"]["security_events"] == 2
        with engine.connect() as connection:
            row = connection.execute(text("SELECT role, access_role, status FROM public.users WHERE id = :id"),
                                     {"id": target["id"]}).one()
            assert tuple(row) == ("ANALYST", "AUDITOR", "DISABLED")
            assert connection.scalar(text("SELECT count(*) FROM public.sessions")) == 0
