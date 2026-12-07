"""Real Redis/PostgreSQL tests with a separately running Linux Celery worker."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from time import sleep
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import config, storage
from app.api import routes_score
from app.infrastructure import quotas, redis_support, report_cache
from app.ingestion import credentials
from app.jobs import outbox, store, work
from app.main import app
from app.models import db
from app.risk.runtime import RuntimeModel
from app.security import admin
from app.security.persistence import security_write
from benchmarks.background_runtime import linux_worker, wait_until, worker_ready
from test_api import transaction_payload
from test_ingestion_phase7 import BATCH, SINGLE, machine
from test_postgres_storage import pg, upgrade
from test_security_phase6 import PASSWORD, fixture_hash

ASYNC_BATCH = BATCH + "/async"
JOBS = "/api/v1/jobs/"
TERMINAL = {"FAILED", "SUCCEEDED", "PARTIALLY_SUCCEEDED"}


def local_redis(purpose):
    value = os.getenv(f"SENTINEL_{purpose.upper()}_REDIS_TEST_URL")
    if not value:
        pytest.skip(f"A real test Redis {purpose} URL is required")
    parsed = urlsplit(value)
    assert parsed.hostname in {"127.0.0.1", "localhost", "::1"} and not parsed.query
    return value


@pytest.fixture
def redis_setup(monkeypatch):
    monkeypatch.setenv("SENTINEL_INFRA_NAMESPACE", "test-" + uuid4().hex)
    monkeypatch.setenv("SENTINEL_QUOTA_KEY_SECRET", uuid4().hex)
    monkeypatch.setattr(config, "LOCAL_PREVIEW", False)
    monkeypatch.setattr(config, "DEMO_DATA", False)
    monkeypatch.setattr(config, "HOSTED_DEMO", False)
    yield monkeypatch
    redis_support.close()


@pytest.fixture
def quota(redis_setup):
    redis_setup.setenv("SENTINEL_QUOTA_REDIS_URL", local_redis("quota"))
    redis_setup.setenv("SENTINEL_ENABLE_REDIS_QUOTA", "1")
    return redis_setup


@pytest.fixture
def jobs(pg, monkeypatch, fixture_hash):
    upgrade(pg[1])
    monkeypatch.setattr(config, "LOCAL_PREVIEW", False)
    monkeypatch.setattr(config, "INGESTION_ENABLED", True)
    monkeypatch.setenv("SENTINEL_ENABLE_BACKGROUND_JOBS", "1")
    monkeypatch.setenv("SENTINEL_INFRA_NAMESPACE", "test-" + uuid4().hex)
    monkeypatch.setenv("SENTINEL_BROKER_REDIS_URL", "redis://:unreachable@127.0.0.1:1/0")
    runtime = RuntimeModel.load(config.ARTIFACT_DIR / "sentinel-lgbm-ulb-v2.pkl", config.METRICS_PATH)
    assert runtime.classifier.is_trained
    monkeypatch.setattr(routes_score, "runtime_model", runtime)
    user = storage.create_user("job-operator@example.invalid", fixture_hash, "ADMIN")
    return admin.Operator(user["id"], fixture_hash)


def submit(client, headers, items, key="batch-1"):
    return client.post(ASYNC_BATCH, headers={**headers, "Idempotency-Key": key}, json={"transactions": items})


def job_rows(identifier):
    with security_write(read_only=True) as tx:
        return dict(tx.execute("SELECT * FROM background_jobs WHERE id = :id", id=identifier).mappings().one())


def move_clock(identifier, *, lease=False):
    with security_write() as tx:
        if lease:
            tx.execute("UPDATE background_jobs SET lease_until = 0 WHERE id = :id", id=identifier)
        else:
            tx.execute("UPDATE background_jobs SET available_at = 0 WHERE id = :id", id=identifier)
            tx.execute("UPDATE background_outbox SET available_at = 0, claim_until = 0 WHERE job_id = :id", id=identifier)


def test_real_redis_initialization_refuses_outage_and_recovers(quota):
    assert redis_support.call("quota", "ping") is True
    with quota.context() as broken:
        broken.setenv("SENTINEL_QUOTA_REDIS_URL", "redis://:invalid@127.0.0.1:1/0")
        with pytest.raises(HTTPException) as failure:
            quotas.enforce("batch", "fixture", items=2)
        assert failure.value.status_code == 503
    quotas.enforce("batch", "fixture", items=2)


def test_real_redis_weighted_admission_is_atomic_and_credential_specific(quota):
    def try_batch(_):
        try:
            quotas.enforce("batch", "credential-a", items=100)
            return 200
        except HTTPException as failure:
            assert int(failure.headers["Retry-After"]) in range(1, 61)
            return failure.status_code

    with ThreadPoolExecutor(max_workers=12) as clients:
        results = list(clients.map(try_batch, range(12)))
    assert results.count(200) == 3 and results.count(429) == 9
    quotas.enforce("batch", "credential-b", items=100)
    with pytest.raises(HTTPException) as limited:
        quotas.enforce("async-batch", "credential-a", items=1)
    assert limited.value.status_code == 429


def test_real_redis_counts_across_distinct_python_processes(quota):
    script = """
from app.infrastructure.quotas import enforce
from fastapi import HTTPException
for _ in range(15):
    try:
        enforce('batch', 'same-service')
        print(200)
    except HTTPException as error:
        print(error.status_code)
"""
    def run(_):
        return subprocess.check_output([sys.executable, "-c", script], text=True, timeout=30).splitlines()

    with ThreadPoolExecutor(max_workers=2) as children:
        statuses = [status for batch in children.map(run, range(2)) for status in batch]
    assert statuses.count("200") == 20 and statuses.count("429") == 10


def test_real_redis_sliding_login_expiration_and_success_rules(quota):
    quota.setattr(config, "LOGIN_RATE_LIMIT_MAX_ATTEMPTS", 2)
    quota.setattr(config, "LOGIN_RATE_LIMIT_WINDOW_SECONDS", 1)
    failed = quotas.reserve_login("127.0.0.1", "one@example.invalid")
    quotas.finish_login(failed, success=False)
    success = quotas.reserve_login("127.0.0.1", "one@example.invalid")
    assert quotas.reserve_login("127.0.0.1", "one@example.invalid") is None
    quotas.finish_login(success, success=True)
    pair = [quotas.reserve_login("127.0.0.1", "one@example.invalid") for _ in range(2)]
    assert all(pair) and quotas.reserve_login("127.0.0.1", "one@example.invalid") is None
    assert b"one@example.invalid" not in b" ".join(redis_support.call("quota", "keys", redis_support.namespace() + ":*"))
    sleep(1.1)
    assert quotas.reserve_login("127.0.0.1", "one@example.invalid") is not None
    key = quotas._key("short", "test")
    assert quotas._eval(quotas._FIXED_WINDOW, [key], 1, 1, 40) == 0
    assert quotas._eval(quotas._FIXED_WINDOW, [key], 1, 1, 40) > 0
    sleep(.06)
    assert quotas._eval(quotas._FIXED_WINDOW, [key], 1, 1, 40) == 0


def test_real_redis_cache_invalidation_corruption_and_outage(redis_setup):
    redis_setup.setenv("SENTINEL_CACHE_REDIS_URL", local_redis("cache"))
    snapshot = routes_score.runtime_model.report
    before = report_cache.diagnostics()
    first = report_cache.report_bytes(snapshot)
    assert report_cache.report_bytes(snapshot) == first
    changed = snapshot.model_copy(update={"pr_curve": [{"precision": 0.1, "recall": 0.2}]})
    assert report_cache.report_bytes(changed) != first
    keys = redis_support.call("cache", "keys", redis_support.namespace() + ":cache:metrics:*")
    assert len(keys) == 2
    key = next(key for key in keys if b'"precision":0.1,"recall":0.2' not in redis_support.call("cache", "get", key))
    assert b'"source"' not in redis_support.call("cache", "get", key)
    redis_support.call("cache", "set", key, b"{}")
    assert report_cache.report_bytes(snapshot) == first
    assert 0 < redis_support.call("cache", "ttl", key) <= report_cache.TTL_SECONDS
    with redis_setup.context() as broken:
        broken.setenv("SENTINEL_CACHE_REDIS_URL", "redis://:invalid@127.0.0.1:1/0")
        assert report_cache.report_bytes(snapshot) == first
    assert report_cache.report_bytes(snapshot) == first
    after = report_cache.diagnostics()
    for kind, delta in {"hit": 2, "miss": 3, "unavailable": 1}.items():
        assert after[kind] - before.get(kind, 0) == delta


def test_background_opt_in_sqlite_and_preview_guard(monkeypatch):
    monkeypatch.setattr(config, "INGESTION_ENABLED", True)
    monkeypatch.setattr(config, "LOCAL_PREVIEW", True)
    monkeypatch.setenv("SENTINEL_ENABLE_BACKGROUND_JOBS", "1")
    with TestClient(app) as client:
        assert client.post(ASYNC_BATCH, json={}).status_code == 403
        assert client.get(JOBS + "0" * 32).status_code == 403
    monkeypatch.setattr(config, "LOCAL_PREVIEW", False)
    monkeypatch.setattr(config, "STORAGE_BACKEND", "sqlite")
    with pytest.raises(HTTPException) as failure:
        store.require_enabled()
    assert failure.value.status_code == 503


def test_durable_job_ownership_idempotency_and_access(jobs):
    issued, owner = machine(jobs, credentials.BATCH)
    _, other = machine(jobs, credentials.BATCH)
    _, limited = machine(jobs, credentials.INGEST)
    items = [transaction_payload("one"), {"card_number": "must-never-be-stored"}]
    with TestClient(app) as api:
        accepted = submit(api, owner, items)
        assert accepted.status_code == 202, accepted.text
        identifier = accepted.json()["job_id"]
        assert accepted.headers["Location"] == JOBS + identifier
        with ThreadPoolExecutor(max_workers=4) as callers:
            assert all(result.json() == accepted.json() for result in callers.map(lambda _: submit(api, owner, items), range(4)))
        assert submit(api, owner, list(reversed(items))).status_code == 409
        assert submit(api, owner, items, key=" ").status_code == 422
        assert submit(api, limited, items).status_code == 403
        assert api.get(JOBS + identifier).status_code == 401
        assert api.get(JOBS + identifier, headers=other).status_code == 404
        status = api.get(JOBS + identifier, headers=owner).json()
        assert status["status"] == "PENDING" and status["progress"] == {"total": 2, "processed": 1, "succeeded": 0}
    with security_write(read_only=True) as tx:
        assert tx.execute("SELECT count(*) FROM background_jobs").scalar_one() == 1
        assert tx.execute("SELECT count(*) FROM background_outbox").scalar_one() == 1
        rows = tx.execute("SELECT payload FROM background_job_items").scalars().all()
        assert "must-never-be-stored" not in repr(rows) and issued["key"] not in repr(rows)


def test_job_and_outbox_rollback_together(jobs):
    issued, headers = machine(jobs, credentials.BATCH)
    with pytest.raises(RuntimeError, match="simulated"):
        with security_write() as tx:
            store.create(tx, kind="BATCH", owner=issued["id"], key="rollback", submission_hash="test",
                         model=work.scoring_configuration(), items=[None])
            raise RuntimeError("simulated failure before commit")
    with security_write(read_only=True) as tx:
        for table in ("background_jobs", "background_job_items", "background_outbox"):
            assert tx.execute(f"SELECT count(*) FROM {table}").scalar_one() == 0
    with TestClient(app) as api:
        assert submit(api, headers, [transaction_payload("good")], key="rollback").status_code == 202


def test_dispatch_claims_are_concurrent_and_interrupted_publication_is_fenced(jobs):
    _, headers = machine(jobs, credentials.BATCH)
    with TestClient(app) as api:
        identifier = submit(api, headers, [transaction_payload("dispatch")]).json()["job_id"]
    with ThreadPoolExecutor(max_workers=6) as group:
        claims = [result for result in group.map(lambda _: outbox.claim(), range(6)) if result]
    assert len(claims) == 1 and claims[0][0] == identifier
    move_clock(identifier)
    recovered = outbox.claim()
    assert recovered[0] == identifier and recovered != claims[0]
    assert outbox.settle(claims[0], sent=True) is False
    assert outbox.settle(recovered, sent=True) is True
    assert outbox.claim() is None
    assert store.inspect(jobs, identifier)["delivery"]["last_published_at"]


def test_real_broker_publish_failure_leaves_recoverable_outbox(jobs, monkeypatch):
    from app.jobs.worker import TASK, create_app

    _, headers = machine(jobs, credentials.BATCH)
    with TestClient(app) as api:
        identifier = submit(api, headers, [transaction_payload("broker")]).json()["job_id"]
    with create_app() as offline:
        assert outbox.dispatch(lambda key: offline.send_task(TASK, args=[key], retry=False))["failed"] == 1
    assert job_rows(identifier)["status"] == "PENDING"
    assert store.inspect(jobs, identifier)["delivery"]["consecutive_errors"] == 1
    monkeypatch.setenv("SENTINEL_BROKER_REDIS_URL", local_redis("broker"))
    move_clock(identifier)
    with create_app() as online:
        assert outbox.dispatch(lambda key: online.send_task(TASK, args=[key], retry=False))["published"] == 1
        online.control.purge()
    assert store.inspect(jobs, identifier)["delivery"]["consecutive_errors"] == 0


def test_recovery_resumes_after_atomic_item_commit_and_duplicate_execution(jobs):
    _, headers = machine(jobs, credentials.BATCH)
    with TestClient(app) as api:
        identifier = submit(api, headers, [transaction_payload("first"), {}, transaction_payload("last")]).json()["job_id"]
        attempt = store.claim(identifier)
        with security_write(read_only=True) as tx:
            item = store.next_item(tx, attempt)
        work._batch_item(attempt, item)
        original = storage.get_transaction("first")
        assert job_rows(identifier)["processed"] == 2
        assert store.claim(identifier) is None
        move_clock(identifier, lease=True)
        assert store.recover() == 1
        assert job_rows(identifier)["status"] == "RETRYING"
        assert store.claim(identifier) is None
        move_clock(identifier)
        work.execute(identifier)
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(work.execute, [identifier] * 4))
        result = api.get(JOBS + identifier, headers=headers).json()
        assert result["status"] == "PARTIALLY_SUCCEEDED" and result["attempts"] == 2
        assert [item["status"] for item in result["results"]] == [200, 422, 200]
        assert result["results"][0]["duplicate"] is False
        assert storage.get_transaction("first") == original
        assert len(storage.list_transactions()) == 2


def test_database_retry_is_bounded_and_admin_can_retry_once(jobs, monkeypatch):
    _, headers = machine(jobs, credentials.BATCH)
    with TestClient(app) as api:
        identifier = submit(api, headers, [transaction_payload("retry")]).json()["job_id"]
    def unavailable(*_):
        raise storage.DatabaseError("private error must not be stored")

    with monkeypatch.context() as failure:
        failure.setattr(work, "_batch_item", unavailable)
        for attempt in range(store.MAX_ATTEMPTS):
            move_clock(identifier)
            work.execute(identifier)
            assert job_rows(identifier)["attempts"] == attempt + 1
    failed = job_rows(identifier)
    assert failed["status"] == "FAILED" and failed["error_code"] == "database_unavailable"
    assert store.retry_failed(jobs, identifier)["status"] == "RETRYING"
    work.execute(identifier)
    assert job_rows(identifier)["status"] == "SUCCEEDED"
    with pytest.raises(HTTPException, match="not eligible"):
        store.retry_failed(jobs, identifier)


def test_revoked_credential_and_model_mismatch_are_permanent(jobs, monkeypatch):
    issued, headers = machine(jobs, credentials.BATCH)
    with TestClient(app) as api:
        model_job = submit(api, headers, [transaction_payload("mismatch")]).json()["job_id"]
        revoked = submit(api, headers, [transaction_payload("revoked")], key="revoke").json()["job_id"]
        with monkeypatch.context() as release:
            release.setattr(work, "_scoring_packages", lambda: {"lightgbm": "intentionally-different"})
            work.execute(model_job)
        assert job_rows(model_job)["error_code"] == "model_mismatch"
        assert storage.get_transaction("mismatch") is None
        credentials.revoke(jobs, issued["id"])
        work.execute(revoked)
        assert job_rows(revoked)["error_code"] == "submitter_unauthorized"
        assert api.get(JOBS + revoked, headers=headers).status_code == 401
        assert storage.get_transaction("revoked") is None


def test_real_distributed_quota_cannot_cache_service_auth(jobs, quota):
    issued, headers = machine(jobs, credentials.INGEST)
    with TestClient(app) as api:
        assert api.post(SINGLE, headers=headers, json=transaction_payload("first")).status_code == 200
        credentials.revoke(jobs, issued["id"])
        assert api.post(SINGLE, headers=headers, json=transaction_payload("revoked")).status_code == 401
        assert storage.get_transaction("revoked") is None


def test_shared_login_admission_ignores_client_supplied_forwarding_headers(jobs, quota):
    quota.setattr(config, "LOGIN_RATE_LIMIT_MAX_ATTEMPTS", 2)
    with TestClient(app) as api:
        csrf = api.get("/api/v1/auth/csrf").json()["csrf_token"]
        def login(address):
            return api.post("/api/v1/auth/login",
                            headers={"X-CSRF-Token": csrf, "X-Forwarded-For": address},
                            json={"username": "job-operator@example.invalid", "password": "wrong-password"})

        assert login("192.0.2.1").status_code == 401
        assert login("192.0.2.2").status_code == 401
        response = login("192.0.2.3")
        assert response.status_code == 429
        assert response.json()["error"]["code"] == "rate_limited"


def test_evidence_job_reuses_draft_and_rechecks_source_and_permission(jobs, monkeypatch):
    _, headers = machine(jobs, credentials.INGEST)
    with TestClient(app) as api:
        assert api.post(SINGLE, headers=headers, json={**transaction_payload("case"), "is_disputed": True}).status_code == 200
    user = admin.create_user(jobs, "evidence-reviewer@example.invalid", PASSWORD, "FRAUD_ANALYST")
    reviewer = admin.authenticate_operator(user["username"], PASSWORD)
    identifier = work.submit_evidence(reviewer, "case", "draft")
    assert work.submit_evidence(reviewer, "case", "draft") == identifier
    stale = work.submit_evidence(reviewer, "case", "stale")
    revoked = work.submit_evidence(reviewer, "case", "revoked")
    work.execute(identifier)
    work.execute(identifier)
    draft = storage.get_evidence("case")
    assert draft.packet.human_approval_required and draft.packet.grounding_passed
    assert storage.get_transaction("case").evidence_reference == "case"
    with security_write(read_only=True) as tx:
        assert store.owned(tx, identifier, user_id=reviewer.user_id)["results"][0]["evidence_case_id"] == "case"
        with pytest.raises(HTTPException, match="not found"):
            store.owned(tx, identifier, user_id=jobs.user_id)
    original = work.evidence_agent.draft

    def draft_and_change(source):
        packet = original(source)
        with security_write() as tx:
            previous = tx.store._get_transaction(tx.connection, "case")
            changed = previous.score.model_copy(update={"reason": "synthetic source change"})
            tx.execute("UPDATE transactions SET score_payload = :score WHERE transaction_id = 'case'",
                       score=changed.model_dump_json())
        return packet

    monkeypatch.setattr(work.evidence_agent, "draft", draft_and_change)
    work.execute(stale)
    with security_write() as tx:
        tx.execute("UPDATE users SET status = 'DISABLED' WHERE id = :id", id=reviewer.user_id)
    work.execute(revoked)
    assert job_rows(stale)["error_code"] == "evidence_source_changed"
    assert job_rows(revoked)["error_code"] == "submitter_unauthorized"
    assert storage.get_evidence("case") == draft


def test_sqlite_v6_adds_equivalent_empty_job_tables(tmp_path, monkeypatch):
    path = tmp_path / "v6.sqlite3"
    with monkeypatch.context() as old:
        old.setattr(db, "_MIGRATIONS", db._MIGRATIONS[:6])
        db.init_db(path)
    db.init_db(path)
    assert [entry["version"] for entry in db.list_schema_migrations(path)] == list(range(1, 9))
    with db._connect(path) as connection:
        for table in ("background_jobs", "background_job_items", "background_outbox"):
            assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_real_celery_prefork_crash_and_restart_has_one_commit_per_item(jobs, monkeypatch):
    from app.jobs.worker import TASK, create_app

    network = os.getenv("SENTINEL_TEST_DOCKER_NETWORK")
    if not network:
        pytest.skip("A dedicated private Docker rehearsal network is required")
    broker = local_redis("broker")
    monkeypatch.setenv("SENTINEL_BROKER_REDIS_URL", broker)
    _, headers = machine(jobs, credentials.BATCH)
    with TestClient(app) as api, create_app() as celery:
        identifier = submit(api, headers, [transaction_payload("crash-before-ack"), transaction_payload("resumed")]).json()["job_id"]

        def publish(key):
            celery.send_task(TASK, args=[key], retry=False)

        with linux_worker(network, config.DATABASE_URL, broker, crash_after_first=True):
            assert outbox.dispatch(publish)["published"] == 1
            wait_until(lambda: job_rows(identifier)["processed"] == 1)
            assert job_rows(identifier)["status"] == "RUNNING"
        first = storage.get_transaction("crash-before-ack")
        move_clock(identifier, lease=True)
        assert store.recover() == 1
        move_clock(identifier)
        assert outbox.dispatch(publish)["published"] == 1
        with linux_worker(network, config.DATABASE_URL, broker) as restarted:
            wait_until(lambda: worker_ready(restarted))
            publish(identifier)
            wait_until(lambda: job_rows(identifier)["status"] in TERMINAL)
            evidence = work.submit_evidence(jobs, "resumed", "celery-evidence")
            assert outbox.dispatch(publish)["published"] == 1
            wait_until(lambda: job_rows(evidence)["status"] in TERMINAL)
            assert job_rows(evidence)["status"] == "SUCCEEDED"
            assert storage.get_evidence("resumed").packet.human_approval_required
        # A human must explicitly attach the worker's latest draft using the case workflow.
        from app.investigations import access, records, workflow
        from app.investigations.schemas import CaseAssign, CaseCreate, CaseLinkEvidence, CaseStart

        monkeypatch.setattr(config, "INVESTIGATIONS_ENABLED", True)
        analyst_user = storage.create_user("celery-case-analyst@example.invalid", jobs.verified_hash, "ANALYST")
        supervisor = access.CasePrincipal(jobs.user_id, verified_password_hash=jobs.verified_hash)
        analyst = access.CasePrincipal(analyst_user["id"], verified_password_hash=jobs.verified_hash)
        case = workflow.create_case(supervisor, CaseCreate(primary_transaction_id="resumed", title="Fictional case",
                                    reason="Verify an asynchronously drafted evidence packet"), request_id=uuid4().hex)
        case = workflow.execute_action(supervisor, case.id, CaseAssign(action="assign", expected_version=case.version,
                                       analyst_id=analyst.user_id, rationale="Assign fictional case"), request_id=uuid4().hex)
        case = workflow.execute_action(analyst, case.id, CaseStart(action="start", expected_version=case.version,
                                       rationale="Start fictional review"), request_id=uuid4().hex)
        case = workflow.execute_action(analyst, case.id, CaseLinkEvidence(action="link_evidence",
                                       expected_version=case.version, draft_id="resumed", rationale="Pin the worker draft"),
                                       request_id=uuid4().hex)
        version_id = records.get_audit(analyst, case.id).items[-1].metadata["evidence_id"]
        snapshot = records.get_evidence(analyst, case.id, version_id)
        assert snapshot.packet == storage.get_evidence("resumed").packet
        assert case.status == "IN_PROGRESS" and case.resolution is None
        result = api.get(JOBS + identifier, headers=headers).json()
        assert result["status"] == "SUCCEEDED" and result["attempts"] == 2
        assert [entry["duplicate"] for entry in result["results"]] == [False, False]
        assert storage.get_transaction("crash-before-ack") == first
        assert len(storage.list_transactions()) == 2
