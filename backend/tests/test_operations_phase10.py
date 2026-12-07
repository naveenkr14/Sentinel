"""Operational telemetry, failure isolation and backup regression checks."""

import logging
import os
import subprocess
import sys
from pathlib import Path
from time import monotonic

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.api import routes_operations, routes_score
from app.evidence.agent import EvidenceAgent
from app.infrastructure import telemetry
from app.jobs import outbox
from app.main import app
from scripts import rehearse_backups
from test_api import configure_test_runtime, transaction_payload
from test_background_phase8 import jobs
from test_ingestion_phase7 import machine
from test_postgres_storage import pg
from test_security_phase6 import fixture_hash

HEADERS = {"Authorization": "Bearer " + "x" * 40}
MARKER = "private-payload-marker-607"


@pytest.fixture
def observed(monkeypatch, tmp_path):
    configure_test_runtime(monkeypatch, tmp_path)
    for flag in ("DEMO_DATA", "HOSTED_DEMO", "LOCAL_PREVIEW"):
        monkeypatch.setattr(config, flag, False)
    monkeypatch.setenv("SENTINEL_ENABLE_OBSERVABILITY", "1")
    monkeypatch.setenv("SENTINEL_OPS_TOKEN", "x" * 40)
    monkeypatch.delenv("SENTINEL_OPS_TOKEN_FILE", raising=False)
    monkeypatch.delenv("SENTINEL_ENABLE_TRACING", raising=False)
    monkeypatch.setattr(telemetry, "configure", lambda role: None)
    telemetry._metrics.cache_clear()
    yield monkeypatch
    telemetry._metrics.cache_clear()


def test_private_scrape_collects_bounded_metrics_and_keeps_original_contract(observed):
    with TestClient(app) as client:
        assert client.get("/ops/metrics").status_code == 401
        assert client.get("/ops/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/ops/readiness", headers=HEADERS).status_code == 200
        client.get("/api/v1/transactions/" + MARKER)
        client.get("/" + MARKER + "?token=private")
        telemetry.count("case", MARKER)
        response = client.get("/ops/metrics", headers=HEADERS)
        assert response.status_code == 200
        assert "sentinel_http_request_seconds_count" in response.text
        assert 'route="/api/v1/transactions/{transaction_id}"' in response.text
        assert 'route="unmatched"' in response.text and MARKER not in response.text
        assert "/ops/metrics" not in client.get("/openapi.json").json()["paths"]
        assert client.get("/metrics").status_code == 401  # Legacy application metrics route.
        observed.setattr(config, "LOCAL_PREVIEW", True)
        assert client.get("/ops/metrics", headers=HEADERS).status_code == 404
        observed.setattr(config, "LOCAL_PREVIEW", False)
        observed.setenv("SENTINEL_ENABLE_OBSERVABILITY", "0")
        assert client.get("/ops/readiness", headers=HEADERS).status_code == 404


def test_structured_logs_reject_unstructured_messages_and_private_labels(observed):
    formatter = telemetry.OperationalFormatter()
    record = logging.LogRecord("app", logging.INFO, "", 0, MARKER, (), None)
    assert MARKER not in formatter.format(record)
    record.sentinel = {"event": "http_request", "Authorization": MARKER, "password": MARKER, "route": "/" + MARKER,
                       "status": 409, "request_id": MARKER, "method": "GET", "duration_ms": 1}
    payload = formatter.format(record)
    assert MARKER not in payload and '"status":409' in payload


def test_optional_cache_and_unavailable_required_redis_are_distinguished(observed):
    observed.setenv("SENTINEL_ENABLE_REDIS_CACHE", "1")
    observed.setenv("SENTINEL_CACHE_REDIS_URL", "redis://:unused@127.0.0.1:1/0")
    with TestClient(app) as client:
        assert client.get("/ops/readiness", headers=HEADERS).status_code == 200
        observed.setenv("SENTINEL_ENABLE_REDIS_QUOTA", "1")
        observed.setenv("SENTINEL_QUOTA_REDIS_URL", "redis://:unused@127.0.0.1:1/0")
        assert client.get("/ops/readiness", headers=HEADERS).json()["checks"]["redis_quota"] is False
        assert client.get("/ops/readiness", headers=HEADERS).status_code == 503
        assert client.get("/api/v1/system/health").json()["status"] == "ok"


def test_ops_dependency_deadline_is_bounded(observed):
    from time import sleep

    observed.setattr(routes_operations, "_db_checks", lambda _: sleep(3.5))
    with TestClient(app) as client:
        began = monotonic()
        check = client.get("/ops/readiness", headers=HEADERS)
        assert check.status_code == 503 and check.json()["checks"] == {"checks_within_deadline": False}
        assert monotonic() - began < 3.4


def test_exporter_failure_does_not_prevent_scoring(observed):
    observed.setenv("SENTINEL_ENABLE_TRACING", "1")
    observed.setenv("SENTINEL_TRACE_SAMPLE_RATIO", "1")
    observed.setenv("SENTINEL_OTLP_TRACES_ENDPOINT", "http://127.0.0.1:1/v1/traces")
    with TestClient(app) as client:
        assert client.get("/api/v1/system/health").status_code == 200
        from app.models.schemas import Transaction
        candidate, _ = routes_score.score_candidate(Transaction.model_validate(transaction_payload("observed")))
        assert candidate.transaction_id == "observed"
        assert client.get("/ops/metrics", headers=HEADERS).status_code == 200


def test_two_processes_write_to_the_same_prometheus_scrape(observed, tmp_path):
    directory = tmp_path / "prom"
    directory.mkdir()
    environment = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(directory),
                   "PYTHONPATH": os.pathsep.join((str(Path(__file__).resolve().parents[1]), os.getenv("PYTHONPATH", "")))}
    write = "from app.infrastructure.telemetry import count; count('job', 'accepted')"
    for _ in range(2):
        subprocess.run([sys.executable, "-c", write], check=True, env=environment, timeout=30)
    collect = "from app.infrastructure.telemetry import exposition; print(exposition().decode())"
    samples = subprocess.check_output([sys.executable, "-c", collect], env=environment, text=True, timeout=30)
    assert 'sentinel_events_total{component="job",event="accepted"} 2.0' in samples


def test_real_postgres_pool_exhaustion_records_metric(jobs, monkeypatch):
    from app.storage.postgres import PostgresStore

    monkeypatch.setenv("SENTINEL_ENABLE_OBSERVABILITY", "1")
    monkeypatch.setenv("SENTINEL_POSTGRES_POOL_SIZE", "1")
    monkeypatch.setenv("SENTINEL_POSTGRES_MAX_OVERFLOW", "0")
    database = PostgresStore(config.DATABASE_URL)
    database.engine.pool._timeout = .1
    try:
        with database.engine.connect():
            with pytest.raises(storage.DatabaseError):
                database.init_db()
        database.init_db()
        assert 'event="pool_timeout"' in telemetry.exposition().decode()
        assert database.engine.pool.checkedout() == 0
    finally:
        database.engine.dispose()


def test_trace_context_survives_atomic_outbox_and_has_no_private_attributes(jobs, monkeypatch):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from app.ingestion import credentials
    from app.jobs import work

    monkeypatch.setenv("SENTINEL_ENABLE_OBSERVABILITY", "1")
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "_TRACER", provider.get_tracer("test"))
    issued, _ = machine(jobs, credentials.BATCH)
    incoming = "00-" + "1" * 32 + "-" + "2" * 16 + "-01"
    with telemetry.trace("http.test", parent=incoming):
        job = work.submit_batch([transaction_payload(MARKER)], service_id=issued["id"], key="trace")

    def worker(identifier):
        propagated = telemetry.outgoing_parent()
        with telemetry.trace("worker.test", parent=propagated):
            work.execute(identifier)

    assert outbox.dispatch(worker)["published"] == 1
    tracked = {"http.test", "outbox.publish", "worker.test"}
    assert all(span.context.trace_id == int("1" * 32, 16) for span in exporter.get_finished_spans() if span.name in tracked)
    assert all(MARKER not in str(span.attributes) for span in exporter.get_finished_spans())
    assert {"http.test", "outbox.publish", "worker.test"} <= {span.name for span in exporter.get_finished_spans()}
    provider.shutdown()


def test_provider_timeouts_use_grounded_fallback():
    from types import SimpleNamespace
    from app.models.schemas import Transaction, transaction_dict

    attempts = []

    def timeout(**_):
        attempts.append(1)
        raise TimeoutError(MARKER)

    agent = EvidenceAgent(client=SimpleNamespace(messages=SimpleNamespace(create=timeout)), request_timeout=.1)
    source = transaction_dict(Transaction.model_validate(transaction_payload("timeout")))
    result = agent.draft(source)
    assert len(attempts) == 2 and result.grounding_passed and result.human_approval_required
    assert MARKER not in result.model_dump_json()


def test_sqlite_wal_restore_preserves_snapshot(people_fixture_for_backup, tmp_path):
    result = rehearse_backups.rehearse_sqlite(people_fixture_for_backup, tmp_path / "backup.sqlite3", tmp_path / "restored.sqlite3")
    assert result["rows"]["investigation_cases"] == 1


@pytest.fixture
def people_fixture_for_backup(monkeypatch, tmp_path, fixture_hash):
    from app.models import db
    from test_investigations_phase9 import create, person, principal, seed

    configure_test_runtime(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "STORAGE_BACKEND", "sqlite")
    monkeypatch.setattr(config, "INVESTIGATIONS_ENABLED", True)
    for flag in ("DEMO_DATA", "HOSTED_DEMO", "LOCAL_PREVIEW"):
        monkeypatch.setattr(config, flag, False)
    actor = principal(person("backup", "FRAUD_ANALYST", fixture_hash), fixture_hash)
    seed("fictional-backup")
    create(actor, "fictional-backup")
    return db.DATABASE_PATH
