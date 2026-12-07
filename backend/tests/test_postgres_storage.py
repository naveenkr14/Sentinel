"""Storage selection and real PostgreSQL integration. A loopback test URL enables the latter."""

import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.api import routes_score, routes_system
from app.main import app
from app.models import db
from app.models.schemas import EvidencePacket, Transaction
from app.security.passwords import hash_password
from test_api import configure_test_runtime, transaction_payload
from test_api_compatibility import isolated_api, test_preview_success_errors_and_legacy_aliases as check_preview_contract
from test_database import make_score

NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def pg(monkeypatch):
    raw_url = os.getenv("SENTINEL_POSTGRES_TEST_URL")
    if not raw_url:
        pytest.skip("SENTINEL_POSTGRES_TEST_URL is required for a real PostgreSQL test")
    from benchmarks.pg_rehearsal import disposable_database
    from app.storage.postgres import PostgresStore

    with disposable_database(raw_url, upgrade=False) as (url, engine):
        store = PostgresStore(url)
        try:
            monkeypatch.setattr(config, "STORAGE_BACKEND", "postgresql")
            monkeypatch.setattr(config, "DATABASE_URL", url.render_as_string(hide_password=False))
            monkeypatch.setattr(config, "DEMO_DATA", False)
            monkeypatch.setattr(config, "HOSTED_DEMO", False)
            monkeypatch.setattr(storage, "_postgres", lambda _: store)
            yield store, engine
        finally:
            store.engine.dispose()


def upgrade(engine):
    from alembic import command
    from benchmarks.pg_rehearsal import alembic_run
    alembic_run(engine, command.upgrade, "head")


def payment(key, **extras):
    return Transaction.model_validate({**transaction_payload(key), **extras})


def draft(key):
    return EvidencePacket(case_id=key, executive_summary="Fictional draft", recommended_action="Human review",
                          generated_by="deterministic_fallback")


def test_storage_configuration_preserves_demo_isolation(monkeypatch):
    monkeypatch.setattr(config, "STORAGE_BACKEND", "invalid")
    monkeypatch.setattr(config, "DEMO_DATA", False)
    monkeypatch.setattr(config, "HOSTED_DEMO", False)
    with pytest.raises(db.DatabaseError, match="SENTINEL_STORAGE_BACKEND"):
        storage.active_store()
    monkeypatch.setattr(config, "STORAGE_BACKEND", "postgresql")
    monkeypatch.setattr(config, "DATABASE_URL", "invalid")
    monkeypatch.setattr(config, "HOSTED_DEMO", True)
    assert storage.active_store() is db


def test_postgres_readiness_and_upgrade_downgrade(pg):
    from alembic import command
    from sqlalchemy import inspect
    from benchmarks.pg_rehearsal import alembic_run

    store, engine = pg
    with pytest.raises(db.DatabaseError, match="Alembic"):
        store.init_db()
    assert routes_system.readiness().status_code == 503
    assert not inspect(engine).has_table("transactions", schema="public")
    upgrade(engine)
    upgrade(engine)
    store.init_db()
    assert inspect(engine).has_table("sessions", schema="public")
    alembic_run(engine, command.downgrade, "base")
    assert not inspect(engine).has_table("transactions", schema="public")
    upgrade(engine)
    store.init_db()


def test_postgres_refuses_unmanaged_table_collision(pg):
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError

    _, engine = pg
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE public.users(existing_data text)"))
        connection.execute(text("INSERT INTO public.users VALUES ('keep fictional row')"))
    with pytest.raises(SQLAlchemyError):
        upgrade(engine)
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT existing_data FROM public.users")) == "keep fictional row"
        assert connection.scalar(text("SELECT to_regclass('public.transactions')")) is None


def test_postgres_preserves_preview_legacy_and_versioned_contract(pg, isolated_api, monkeypatch):
    _, engine = pg
    upgrade(engine)
    check_preview_contract(isolated_api, monkeypatch)


def test_postgres_unreachable_and_invalid_url_fail_without_fallback(pg):
    from app.storage.postgres import PostgresStore

    store, _ = pg
    with pytest.raises(db.DatabaseError, match="SENTINEL_DATABASE_URL"):
        PostgresStore("sqlite:///unintended.sqlite3")
    unreachable = PostgresStore(store.engine.url.set(port=1))
    try:
        with pytest.raises(db.DatabaseError, match="PostgreSQL unavailable"):
            unreachable.init_db()
    finally:
        unreachable.engine.dispose()


@pytest.mark.parametrize("scenario", ["identical", "different", "independent"])
def test_postgres_concurrent_http_scores(pg, tmp_path, monkeypatch, scenario):
    store, engine = pg
    upgrade(engine)
    configure_test_runtime(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "LOCAL_PREVIEW", True)
    barrier = Barrier(2, timeout=10)
    original = routes_score.score_transaction

    def simultaneous(item, history):
        candidate = original(item, history)
        barrier.wait()
        return candidate

    monkeypatch.setattr(routes_score, "score_transaction", simultaneous)
    first = transaction_payload("overlap")
    second = first.copy()
    if scenario == "different":
        second["amount"] = 211
    if scenario == "independent":
        second["transaction_id"] = "different-id"
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50100),
                    headers={"Origin": "http://127.0.0.1:5174"}) as client:
        token = client.get("/api/v1/auth/csrf").json()["csrf_token"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(client.post, "/api/v1/transactions/score", json=item,
                                   headers={"X-CSRF-Token": token}) for item in (first, second)]
            results = [future.result(timeout=20) for future in futures]
        assert sorted(response.status_code for response in results) == ([200, 409] if scenario == "different" else [200, 200])
        for item, response in zip((first, second), results):
            if response.status_code == 200:
                stored = client.get("/api/v1/transactions/" + item["transaction_id"]).json()
                assert stored["score"] == response.json()
            else:
                assert response.json()["error"]["message"] == "transaction_id already exists with different data"
        assert len(store.list_transactions()) == (2 if scenario == "independent" else 1)
    assert store.engine.pool.checkedout() == 0


def test_postgres_evidence_rolls_back_and_rejects_stale_source(pg):
    from sqlalchemy import text

    store, engine = pg
    upgrade(engine)
    item = payment("linked")
    stored = store.save_transaction(item, make_score(item))
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE public.transactions ADD CONSTRAINT fixture_no_link CHECK (evidence_case_id IS NULL)"))
    with pytest.raises(db.DatabaseError, match="association failed"):
        store.save_evidence(draft("linked"), source=stored)
    assert store.get_evidence("linked") is None
    assert store.get_transaction("linked").evidence_reference is None
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE public.transactions DROP CONSTRAINT fixture_no_link"))
    previous = store.save_evidence(draft("linked"), source=stored)
    with engine.begin() as connection:
        connection.execute(text("""
            UPDATE public.transactions SET score_payload =
                jsonb_set(CAST(score_payload AS jsonb), '{reason}', '"updated"')::text
        """))
    with pytest.raises(db.DatabaseError, match="association failed"):
        store.save_evidence(draft("linked"), source=stored)
    assert store.get_evidence("linked") == previous
    assert store.get_transaction("linked").evidence_reference == "linked"
    assert store.engine.pool.checkedout() == 0


def test_postgres_concurrent_evidence_updates_commit_whole_drafts(pg):
    store, engine = pg
    upgrade(engine)
    item = payment("concurrent")
    source = store.save_transaction(item, make_score(item))
    barrier = Barrier(2, timeout=10)

    def save(index):
        packet = draft("concurrent").model_copy(update={"executive_summary": f"Fictional draft {index}"})
        barrier.wait()
        return store.save_evidence(packet, source=source)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save, range(2)))
    assert store.get_evidence("concurrent") in results
    assert store.get_transaction("concurrent").evidence_reference == "concurrent"
    assert store.engine.pool.checkedout() == 0


def test_postgres_login_cookie_and_single_session_rotation(pg):
    store, engine = pg
    upgrade(engine)
    user = store.create_user("fictional@example.invalid", hash_password("fixture-only"), "ADMIN")
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"username": user["username"], "password": "fixture-only"})
        assert login.status_code == 200
        assert client.get("/api/v1/auth/me").json() == login.json()["user"]
        token = client.get("/api/v1/auth/csrf").json()["csrf_token"]
        assert client.post("/api/v1/auth/rotate-session", headers={"X-CSRF-Token": token}).status_code == 200
        assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": token}).status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401
        now = datetime.now(UTC)
        store.create_session(user["id"], "old-fixture-hash", now, now + timedelta(hours=1))
        barrier = Barrier(2, timeout=10)

        def rotate(index):
            barrier.wait()
            return store.rotate_session("old-fixture-hash", user["id"], f"new-fixture-hash-{index}",
                                        now, now + timedelta(hours=1))

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(rotate, range(2))) == [False, True]
    assert store.engine.pool.checkedout() == 0


def test_postgres_pool_and_lock_timeouts(pg):
    from sqlalchemy import text

    store, engine = pg
    upgrade(engine)
    item = payment("locked")
    store.save_transaction(item, make_score(item))
    assert store.engine.pool.size() == 5
    with engine.begin() as outer:
        outer.execute(text("SELECT transaction_id FROM public.transactions FOR UPDATE"))
        with pytest.raises(db.DatabaseError, match="evidence save failed"):
            store.save_evidence(draft("locked"))
    assert store.get_evidence("locked") is None
    assert store.engine.pool.checkedout() == 0


def test_migration_matches_sqlite_storage_preserves_ids_and_excludes_sessions(pg, tmp_path):
    from migrate_sqlite_to_postgres import migrate

    store, engine = pg
    upgrade(engine)
    source = tmp_path / "fictional-v4.sqlite3"
    item = payment("preserved", merchant_id="merchant-a", amount=0.10000000000000002,
                   timestamp="2026-01-01T05:30:00+05:30")
    other = payment("excluded-from-history", merchant_id="merchant-b")
    db.save_transaction(item, make_score(item), source)
    db.save_transaction(other, make_score(other), source)
    evidence = db.save_evidence(draft("preserved"), source)
    user = db.create_user("migration@example.invalid", "synthetic-password-hash", "ANALYST", path=source)
    db.create_session(user["id"], "synthetic-session-hash", NOW, NOW + timedelta(hours=1), path=source)
    initial_bytes = source.read_bytes()
    dry = migrate(source, engine)
    assert dry == {
        "applied": False, "rows": {"transactions": 2, "evidence_drafts": 1, "users": 1}, "sessions_excluded": 1,
        "legacy_relationships": {"drafts_with_no_source": 0, "transactions_with_unmatched_draft": 0},
    }
    assert store.list_transactions() == []
    assert migrate(source, engine, apply=True) == {**dry, "applied": True}
    assert source.read_bytes() == initial_bytes
    assert store.list_transactions() == db.list_transactions(source)
    assert store.list_merchant_history("merchant-a") == db.list_merchant_history("merchant-a", source)
    assert store.get_evidence("preserved") == evidence
    assert store.get_user_by_username(user["username"]) == user
    assert store.get_session_with_user("synthetic-session-hash") is None
    new = store.create_user("next@example.invalid", "synthetic-password-hash", "ANALYST")
    assert new["id"] > user["id"]
    with pytest.raises(db.DatabaseError, match="empty"):
        migrate(source, engine, apply=True)


def test_invalid_source_rolls_back_entire_postgres_copy(pg, tmp_path):
    from migrate_sqlite_to_postgres import migrate

    store, engine = pg
    upgrade(engine)
    source = tmp_path / "invalid-v4.sqlite3"
    item = payment("first")
    db.save_transaction(item, make_score(item), source)
    db.save_evidence(draft("first"), source)
    with closing(sqlite3.connect(source)) as connection, connection:
        connection.execute("UPDATE evidence_drafts SET payload = '{}'")
    with pytest.raises(db.DatabaseError, match="no destination data was committed"):
        migrate(source, engine, apply=True)
    assert store.list_transactions() == []
    assert store.get_evidence("first") is None
