"""Machine ingestion contracts, atomicity and replay checks on both SQL engines."""

import hashlib
import hmac
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from time import time

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.api import routes_ingestion, routes_score
from app.ingestion import credentials, processing
from app.main import app
from app.models import db
from app.models.schemas import Transaction
from app.security import admin
from app.security.persistence import security_write
from test_api import configure_test_runtime, transaction_payload
from test_database import make_score
from test_security_phase6 import PASSWORD, backend, fixture_hash, root_operator

SINGLE = "/api/v1/ingestion/transactions"
BATCH = "/api/v1/ingestion/batch"
WEBHOOK = "/api/v1/webhooks/transactions"
KEY = bytes(range(32))  # Deterministic fictional cryptographic fixture.


@pytest.fixture
def enabled(root_operator, monkeypatch):
    monkeypatch.setattr(config, "INGESTION_ENABLED", True)
    monkeypatch.setattr(config, "INGESTION_MAX_BATCH", 10)
    monkeypatch.setattr(config, "WEBHOOK_SECRETS", json.dumps({"synthetic": KEY.hex(), "second": KEY.hex()}))
    return root_operator


def machine(actor, *scopes):
    issued = credentials.create(actor, "Fictional adapter", list(scopes), 2)
    return issued, {"Authorization": "Bearer " + issued["key"]}


def signed(event, transaction, *, source="synthetic", stamp=None):
    body = json.dumps({"event_id": event, "source_id": source, "event_type": "transaction.submitted",
                       "transaction": transaction}, separators=(",", ":")).encode()
    moment = str(int(time()) if stamp is None else stamp)
    message = b"v1\n" + moment.encode() + b"\n" + source.encode() + b"\n" + body
    headers = {"Content-Type": "application/json", "X-Sentinel-Source": source, "X-Sentinel-Timestamp": moment,
               "X-Sentinel-Signature": "sha256=" + hmac.new(KEY, message, hashlib.sha256).hexdigest()}
    return body, headers


def count_receipts():
    with security_write(read_only=True) as tx:
        return tx.execute("SELECT count(*) FROM webhook_receipts").fetchone()[0]


def test_credentials_scope_expiry_rotation_permissions_and_secret_storage(enabled):
    issued, headers = machine(enabled, credentials.INGEST)
    with TestClient(app) as client:
        assert client.post(SINGLE, json=transaction_payload()).status_code == 401
        assert client.post(SINGLE, headers={"Authorization": "Bearer invalid"}, json=transaction_payload()).status_code == 401
        assert client.post(BATCH, headers=headers, json={"transactions": [transaction_payload()]}).status_code == 403
        assert client.post(SINGLE, headers=headers, json=transaction_payload()).status_code == 200
        replacement = credentials.rotate(enabled, issued["id"], 2)
        assert replacement["id"] != issued["id"]
        assert client.post(SINGLE, headers=headers, json=transaction_payload()).status_code == 401
        replacement_header = {"Authorization": "Bearer " + replacement["key"]}
        assert client.post(SINGLE, headers=replacement_header, json=transaction_payload()).status_code == 200
        with security_write() as tx:
            now = int(time())
            tx.execute("UPDATE service_credentials SET created_at = :past, expires_at = :expired WHERE id = :id",
                       past=now - 100, expired=now - 1, id=replacement["id"])
            stored = tx.execute("SELECT secret_hash FROM service_credentials WHERE id = :id",
                                id=issued["id"]).fetchone()[0]
            assert stored == hashlib.sha256(issued["key"].encode()).hexdigest()
        assert client.post(SINGLE, headers=replacement_header, json=transaction_payload()).status_code == 401
        credentials.revoke(enabled, replacement["id"])

    reader = admin.create_user(enabled, "restricted@example.invalid", PASSWORD, "AUDITOR")
    actor = admin.authenticate_operator(reader["username"], PASSWORD)
    with pytest.raises(admin.AdminDenied):
        credentials.create(actor, "Forbidden", [credentials.BATCH], 1)
    with pytest.raises(admin.AdminDenied):
        credentials.list_credentials(actor)
    visible = json.dumps(credentials.list_credentials(enabled)) + json.dumps(admin.list_events(enabled), default=str)
    assert stored not in visible
    assert issued["key"] not in visible and replacement["key"] not in visible


def test_individual_matches_browser_scoring_and_preserves_first_result(enabled):
    _, headers = machine(enabled, credentials.INGEST)
    item = transaction_payload("canonical")
    expected, existing = routes_score.score_candidate(Transaction.model_validate(item))
    assert not existing
    with TestClient(app) as client:
        invalid = {**item, "card_number": "fictional-forbidden-value"}
        rejected = client.post(SINGLE, headers=headers, json=invalid)
        assert rejected.status_code == 422 and "fictional-forbidden-value" not in rejected.text
        bad_text = json.dumps({**item, "country": "\ud800"}).encode()
        assert client.post(SINGLE, headers={**headers, "Content-Type": "application/json"}, content=bad_text).status_code == 422
        missing = dict(item)
        missing.pop("V28")
        assert client.post(SINGLE, headers=headers, json=missing).status_code == 422
        assert client.post(SINGLE, headers=headers, json={**item, "timestamp": "invalid"}).status_code == 422
        response = client.post(SINGLE, headers=headers, json=item)
        assert response.status_code == 200
        assert response.json() == expected.model_dump(mode="json")
        assert client.post(SINGLE, headers=headers, json=item).json() == response.json()
        assert client.post(SINGLE, headers=headers, json={**item, "amount": 231}).status_code == 409
        assert client.get("/api/v1/transactions").status_code == 401
        login = client.post("/api/v1/auth/login", json={"username": "operator@example.invalid", "password": PASSWORD})
        assert login.status_code == 200
        assert client.get("/api/v1/transactions/canonical").json()["score"] == response.json()
        assert client.post(SINGLE, json=item).status_code == 401
    assert len(storage.list_transactions()) == 1


def test_batch_limits_partial_errors_and_order(enabled, monkeypatch):
    _, headers = machine(enabled, credentials.BATCH)
    first, second = transaction_payload("first"), transaction_payload("second")
    invalid = dict(second)
    invalid.pop("Time")
    with TestClient(app) as client:
        assert client.post(BATCH, headers=headers, json={"transactions": []}).status_code == 422
        assert client.post(BATCH, headers=headers, json={"transactions": [first] * 11}).status_code == 413
        body = {"transactions": [first, invalid, first, {**first, "amount": 1}, second]}
        response = client.post(BATCH, headers=headers, json=body)
        assert response.status_code == 200
        rows = response.json()["results"]
        assert [item["index"] for item in rows] == list(range(5))
        assert [item["status"] for item in rows] == [200, 422, 200, 409, 200]
        assert rows[2]["duplicate"] and rows[2]["score"] == rows[0]["score"]
        assert rows[4]["score"]["transaction_id"] == "second"
        monkeypatch.setattr(processing, "BATCH_BUDGET_SECONDS", 0)
        response = client.post(BATCH, headers=headers, json={"transactions": [transaction_payload("skipped")]})
        assert response.json()["results"][0]["status"] == 503
    assert {item.transaction.transaction_id for item in storage.list_transactions()} == {"first", "second"}
    assert any(event["event_type"] == "BATCH_PROCESSED" and json.loads(event["details"])["failed"] == 2
               for event in admin.list_events(enabled))


def test_request_size_and_demo_guards(enabled, monkeypatch):
    _, headers = machine(enabled, credentials.INGEST)
    monkeypatch.setattr(routes_ingestion, "MAX_BODY_BYTES", 1024)
    with TestClient(app) as client:
        json_headers = {**headers, "Content-Type": "application/json"}
        response = client.post(SINGLE, headers=json_headers, content=iter((b" " * 700, b" " * 700)))
        assert response.status_code == 413
        assert client.post(SINGLE, headers=json_headers, content=b"{" * 1500).status_code == 413
        assert client.post(SINGLE, headers=json_headers, content=b'{"a": 1, "a": 2}').status_code == 422
        monkeypatch.setattr(config, "LOCAL_PREVIEW", True)
        assert client.post(SINGLE, headers=headers, json=transaction_payload()).status_code == 403
        with pytest.raises(admin.AdminDenied):
            credentials.list_credentials(enabled)
    assert storage.list_transactions() == []


def test_webhook_verification_idempotency_and_source_namespaces(enabled, monkeypatch):
    item = transaction_payload("webhook")
    body, headers = signed("same-event", item)
    start = processing.score_candidate
    seen = []

    def candidate(transaction):
        seen.append(transaction.transaction_id)
        return start(transaction)

    monkeypatch.setattr(processing, "score_candidate", candidate)
    with TestClient(app) as client:
        assert client.post(WEBHOOK, content=body + b" ", headers=headers).status_code == 401
        expired, stale = signed("same-event", item, stamp=int(time()) - 301)
        assert client.post(WEBHOOK, content=expired, headers=stale).status_code == 401
        assert client.post(WEBHOOK, content=body, headers={**headers, "X-Sentinel-Signature": "sha256=" + "a" * 64}).status_code == 401
        assert seen == []
        first = client.post(WEBHOOK, content=body, headers=headers)
        assert first.status_code == 200 and first.json()["duplicate"] is False
        replay = client.post(WEBHOOK, content=body, headers=headers)
        assert replay.status_code == 200 and replay.json()["duplicate"] is True
        assert replay.json()["score"] == first.json()["score"] and seen == ["webhook"]
        changed, changed_headers = signed("same-event", transaction_payload("new-id"))
        assert client.post(WEBHOOK, content=changed, headers=changed_headers).status_code == 409
        assert seen == ["webhook"]
        other, other_headers = signed("same-event", item, source="second")
        assert client.post(WEBHOOK, content=other, headers=other_headers).status_code == 200
    assert count_receipts() == 2
    assert storage.get_transaction("new-id") is None


def test_concurrent_webhooks_and_browser_share_one_score(enabled, monkeypatch):
    payload = transaction_payload("race")
    body, headers = signed("race-event", payload)
    barrier = Barrier(3, timeout=12)
    original = routes_score.score_transaction

    def synchronized(transaction, history):
        result = original(transaction, history)
        barrier.wait()
        return result

    monkeypatch.setattr(routes_score, "score_transaction", synchronized)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=3) as pool:
        one, two = [pool.submit(client.post, WEBHOOK, content=body, headers=headers) for _ in range(2)]
        browser = pool.submit(routes_score.score, Transaction.model_validate(payload))
        result = [one.result(timeout=25), two.result(timeout=25)]
        assert all(reply.status_code == 200 for reply in result)
        assert sorted(reply.json()["duplicate"] for reply in result) == [False, True]
        assert result[0].json()["score"] == result[1].json()["score"] == browser.result(timeout=25).model_dump(mode="json")
    assert count_receipts() == 1
    assert len(storage.list_transactions()) == 1


def test_webhook_rollback_and_fresh_retry(enabled):
    with security_write() as tx:
        if tx.postgres:
            tx.execute("ALTER TABLE security_events ADD CONSTRAINT reject_webhook_fixture CHECK (event_type <> 'WEBHOOK_RECEIVED')")
        else:
            tx.execute("""CREATE TRIGGER reject_webhook_fixture BEFORE INSERT ON security_events
                          WHEN NEW.event_type = 'WEBHOOK_RECEIVED' BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
    item = transaction_payload("recoverable")
    body, headers = signed("retry", item)
    with TestClient(app) as client:
        assert client.post(WEBHOOK, content=body, headers=headers).status_code == 503
        assert storage.get_transaction("recoverable") is None and count_receipts() == 0
        with security_write() as tx:
            if tx.postgres:
                tx.execute("ALTER TABLE security_events DROP CONSTRAINT reject_webhook_fixture")
            else:
                tx.execute("DROP TRIGGER reject_webhook_fixture")
        response = client.post(WEBHOOK, content=body, headers=headers)
        assert response.status_code == 200 and response.json()["duplicate"] is False
    assert count_receipts() == 1


def test_single_batch_and_webhook_converge_concurrently(enabled, monkeypatch):
    _, auth = machine(enabled, credentials.INGEST, credentials.BATCH)
    item = transaction_payload("multi-channel")
    body, headers = signed("multi-channel", item)
    barrier = Barrier(3, timeout=12)
    original = routes_score.score_transaction

    def synchronized(transaction, history):
        result = original(transaction, history)
        barrier.wait()
        return result

    monkeypatch.setattr(routes_score, "score_transaction", synchronized)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=3) as pool:
        single = pool.submit(client.post, SINGLE, headers=auth, json=item)
        batch = pool.submit(client.post, BATCH, headers=auth, json={"transactions": [item]})
        hook = pool.submit(client.post, WEBHOOK, content=body, headers=headers)
        a, b, c = (future.result(timeout=25) for future in (single, batch, hook))
        assert a.status_code == b.status_code == c.status_code == 200
        assert a.json() == b.json()["results"][0]["score"] == c.json()["score"]
    assert count_receipts() == 1 and len(storage.list_transactions()) == 1


def test_revocation_during_inference_prevents_new_commit(enabled, monkeypatch):
    issued, headers = machine(enabled, credentials.INGEST)
    started, resume = Event(), Event()
    original = processing.score_candidate

    def wait(transaction):
        result = original(transaction)
        started.set()
        assert resume.wait(timeout=10)
        return result

    monkeypatch.setattr(processing, "score_candidate", wait)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, SINGLE, headers=headers, json=transaction_payload("revocation-race"))
        assert started.wait(timeout=10)
        try:
            credentials.revoke(enabled, issued["id"])
        finally:
            resume.set()
        assert pending.result(timeout=15).status_code == 401
    assert storage.get_transaction("revocation-race") is None


def test_sqlite_v5_migrates_preserving_existing_transactions(tmp_path, monkeypatch, fixture_hash):
    path = tmp_path / "v5.sqlite3"
    item = Transaction.model_validate(transaction_payload("existing"))
    with monkeypatch.context() as prior:
        prior.setattr(db, "_MIGRATIONS", db._MIGRATIONS[:5])
        db.create_user("legacy@example.invalid", fixture_hash, "ADMIN", path=path)
        stored = db.save_transaction(item, make_score(item), path)
    db.init_db(path)
    assert db.get_transaction("existing", path) == stored
    assert db.get_user_by_id(1, path)["password_hash"] == fixture_hash
    assert [version["version"] for version in db.list_schema_migrations(path)] == list(range(1, 9))


def test_cutover_copies_receipts_and_excludes_machine_credentials(tmp_path, monkeypatch, fixture_hash):
    url = os.getenv("SENTINEL_POSTGRES_TEST_URL")
    if not url:
        pytest.skip("Real PostgreSQL is required for cutover rehearsal")
    from alembic import command
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError
    from benchmarks.pg_rehearsal import alembic_run, disposable_database
    from migrate_sqlite_to_postgres import migrate

    configure_test_runtime(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "STORAGE_BACKEND", "sqlite")
    monkeypatch.setattr(config, "LOCAL_PREVIEW", False)
    user = storage.create_user("fixture@example.invalid", fixture_hash, "ADMIN")
    issued, _ = machine(admin.Operator(user["id"], fixture_hash), credentials.INGEST)
    payload = transaction_payload("copied")
    receipt = processing.Receipt("synthetic", "rehearsal", "a" * 64)
    processing.process(payload, service_id="synthetic", request_id=None, receipt=receipt)
    with security_write() as tx:
        tx.execute("""INSERT INTO background_jobs(
            id, kind, user_id, idempotency_key_hash, submission_hash, status, submitted_at,
            available_at, deadline_at, total)
            VALUES ('fixture-job', 'EVIDENCE', :owner, 'fixture', 'fixture-hash', 'PENDING', 1, 1, 2, 1)
        """, owner=user["id"])
        tx.execute("INSERT INTO background_outbox(job_id, available_at) VALUES ('fixture-job', 1)")
    with disposable_database(url) as (_, engine):
        assert migrate(db.DATABASE_PATH, engine)["service_credentials_excluded"] == 1
        report = migrate(db.DATABASE_PATH, engine, apply=True)
        assert report["rows"]["webhook_receipts"] == 1
        assert report["service_credentials_excluded"] == 1
        assert report["background_jobs_excluded"] == 1
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM public.service_credentials")) == 0
            assert connection.scalar(text("SELECT count(*) FROM public.background_jobs")) == 0
            assert connection.scalar(text("SELECT count(*) FROM public.background_outbox")) == 0
            assert tuple(connection.execute(text("SELECT source_id,event_id,body_hash,transaction_id FROM public.webhook_receipts")).one()) == (
                "synthetic", "rehearsal", "a" * 64, "copied",
            )
            assert issued["key"] not in str(connection.execute(text("SELECT service_id,details FROM public.security_events")).all())
        with pytest.raises(SQLAlchemyError, match="approved downgrade plan"):
            alembic_run(engine, command.downgrade, "0002_security")
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM public.webhook_receipts")) == 1


def test_hosted_demo_rejects_all_ingestion_without_loading_postgres(tmp_path):
    backend_path = Path(__file__).resolve().parents[1]
    code = """
import sys
from pathlib import Path
from fastapi.testclient import TestClient
from app import config, storage
from app.models import db
from app.ingestion import credentials
root = Path(sys.argv[1])
config.PROJECT_DIR = root
db.DATABASE_PATH = root / 'hosted.sqlite3'
assets = root / 'frontend' / 'dist'
assets.mkdir(parents=True)
(assets / 'index.html').write_text('<p>fictional demo</p>')
from app.hosted import app
assert storage.active_store() is db
with TestClient(app) as client:
    for path in ('/api/v1/ingestion/transactions', '/api/v1/ingestion/batch', '/api/v1/webhooks/transactions'):
        assert client.post(path, json={}).status_code == 403
    assert '/api/v1/ingestion/transactions' not in app.openapi()['paths']
    assert client.get('/api/v1/transactions').status_code == 200
    assert client.get('/api/v1/security/audit').status_code == 404
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)], cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(backend_path), "PYTHONDONTWRITEBYTECODE": "1",
             "SENTINEL_ENABLE_INGESTION": "1", "SENTINEL_HOSTED_DEMO": "1",
             "SENTINEL_STORAGE_BACKEND": "postgresql", "SENTINEL_DATABASE_URL": "invalid"},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
