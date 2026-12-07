"""Exercise real SQLite conflicts through overlapping API requests."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import count
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app import config
from app.api import routes_evidence, routes_score
from app.evidence.templates import fallback_packet
from app.main import app
from app.models import db
from test_api import transaction_payload
from test_api_compatibility import PREVIEW_ORIGIN, isolated_api


SCORE = "/api/v1/transactions/score"
EVIDENCE = "/api/v1/evidence"


@pytest.fixture
def preview_client(isolated_api, monkeypatch):
    monkeypatch.setattr(config, "LOCAL_PREVIEW", True)
    with TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 50100),
        headers={"origin": PREVIEW_ORIGIN},
    ) as client:
        token = client.get("/api/v1/auth/csrf").json()["csrf_token"]
        client.headers[config.CSRF_HEADER_NAME] = token
        yield client


def rows(sql, parameters=()):
    with closing(sqlite3.connect(db.DATABASE_PATH)) as connection, connection:
        return connection.execute(sql, parameters).fetchall()


def overlapping_posts(client, path, payloads):
    with ThreadPoolExecutor(max_workers=len(payloads)) as pool:
        requests = [pool.submit(client.post, path, json=payload) for payload in payloads]
        return [request.result(timeout=15) for request in requests]


@pytest.mark.parametrize("different_payload", [False, True])
def test_same_id_score_writes_converge(preview_client, monkeypatch, different_payload):
    barrier = Barrier(2, timeout=10)
    candidates = count()
    original_score = routes_score.score_transaction

    def score_candidate(transaction, history):
        result = original_score(transaction, history).model_copy(update={"reason": f"candidate {next(candidates)}"})
        barrier.wait()
        return result

    monkeypatch.setattr(routes_score, "score_transaction", score_candidate)
    first = transaction_payload()
    second = {**first, "amount": 112} if different_payload else first.copy()
    responses = overlapping_posts(preview_client, SCORE, (first, second))
    stored = preview_client.get("/api/v1/transactions/txn-api").json()
    assert rows("SELECT count(*) FROM transactions") == [(1,)]
    expected_codes = [200, 409] if different_payload else [200, 200]
    assert sorted(response.status_code for response in responses) == expected_codes
    for payload, response in zip((first, second), responses):
        if response.status_code == 200:
            assert response.json() == stored["score"]
            assert stored["transaction"]["amount"] == payload["amount"]
        else:
            error = response.json()["error"]
            assert error["code"] == "request_failed"
            assert error["message"] == "transaction_id already exists with different data"

    def unexpected_rescore(*args):
        pytest.fail("A persisted score must be replayed without inference")

    monkeypatch.setattr(routes_score, "score_transaction", unexpected_rescore)
    winner = first if responses[0].status_code == 200 else second
    assert preview_client.post(SCORE, json=winner).json() == stored["score"]
    assert preview_client.get("/api/v1/transactions/txn-api").json() == stored


def test_distinct_scores_can_compute_and_persist_concurrently(preview_client, monkeypatch):
    barrier = Barrier(2, timeout=10)
    original_score = routes_score.score_transaction

    def score_candidate(transaction, history):
        barrier.wait()
        return original_score(transaction, history)

    monkeypatch.setattr(routes_score, "score_transaction", score_candidate)
    ids = ("first", "second")
    responses = overlapping_posts(preview_client, SCORE, [transaction_payload(item) for item in ids])
    assert [response.status_code for response in responses] == [200, 200]
    assert [response.json()["transaction_id"] for response in responses] == list(ids)
    assert rows("SELECT transaction_id FROM transactions ORDER BY transaction_id") == [("first",), ("second",)]


def test_scoring_write_failure_preserves_existing_record(preview_client):
    accepted = preview_client.post(SCORE, json=transaction_payload("accepted"))
    assert accepted.status_code == 200
    # FAIL leaves the statement's changes in the transaction until it rolls back.
    rows("""CREATE TRIGGER fail_score AFTER INSERT ON transactions
            WHEN NEW.transaction_id = 'rejected' BEGIN SELECT RAISE(FAIL, 'injected'); END""")
    response = preview_client.post(SCORE, json=transaction_payload("rejected"))
    assert response.status_code == 503
    assert response.json()["error"]["message"] == "transaction save failed"
    assert rows("SELECT transaction_id FROM transactions") == [("accepted",)]
    assert preview_client.post(SCORE, json=transaction_payload("accepted")).json() == accepted.json()


def test_scoring_lock_contention_returns_503_then_retry_succeeds(preview_client, monkeypatch):
    original_score = routes_score.score_transaction
    original_connect = sqlite3.connect

    def short_timeout(*args, **kwargs):
        return original_connect(*args, **{**kwargs, "timeout": 0.1})

    monkeypatch.setattr(sqlite3, "connect", short_timeout)
    with closing(original_connect(db.DATABASE_PATH)) as writer:
        # Python owns this connection on the test thread. Synchronize with the scoring thread.
        before_write = Barrier(2, timeout=10)
        locked = Barrier(2, timeout=10)

        def score_candidate(transaction, history):
            result = original_score(transaction, history)
            before_write.wait()
            locked.wait()
            return result

        monkeypatch.setattr(routes_score, "score_transaction", score_candidate)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(preview_client.post, SCORE, json=transaction_payload())
            before_write.wait()
            writer.execute("BEGIN IMMEDIATE")
            locked.wait()
            response = pending.result(timeout=10)
        assert response.status_code == 503
        assert response.json()["error"]["message"] == "transaction save failed"
        assert writer.execute("SELECT count(*) FROM transactions").fetchone() == (0,)
        writer.rollback()
    monkeypatch.setattr(routes_score, "score_transaction", original_score)
    assert preview_client.post(SCORE, json=transaction_payload()).status_code == 200


@pytest.mark.parametrize("existing_draft", [False, True])
@pytest.mark.parametrize("failure_point", ["draft", "link"])
def test_evidence_rollback(preview_client, monkeypatch, existing_draft, failure_point):
    source = {"transaction_id": "txn-api"}
    assert preview_client.post(SCORE, json=transaction_payload()).status_code == 200
    if existing_draft:
        assert preview_client.post(EVIDENCE, json=source).status_code == 200
    before_packet = rows("SELECT * FROM evidence_drafts")
    before_transaction = rows("SELECT * FROM transactions")
    monkeypatch.setattr(routes_evidence.agent, "draft", lambda transaction: fallback_packet(transaction).model_copy(
        update={"executive_summary": "Regenerated fixture"},
    ))
    if failure_point == "draft":
        action = "UPDATE" if existing_draft else "INSERT"
        trigger_target = f"AFTER {action} ON evidence_drafts"
    else:
        trigger_target = "AFTER UPDATE OF evidence_case_id ON transactions"
    rows(f"CREATE TRIGGER fail_evidence {trigger_target} BEGIN SELECT RAISE(FAIL, 'injected'); END")
    response = preview_client.post(EVIDENCE, json=source)
    assert response.status_code == 503
    expected_message = "evidence save failed" if failure_point == "draft" else "evidence association failed"
    assert response.json()["error"]["message"] == expected_message
    assert rows("SELECT * FROM evidence_drafts") == before_packet
    assert rows("SELECT * FROM transactions") == before_transaction


def test_concurrent_evidence_requests_commit_complete_regenerations(preview_client, monkeypatch):
    assert preview_client.post(SCORE, json=transaction_payload()).status_code == 200
    barrier = Barrier(2, timeout=10)
    candidates = count()

    def draft(source):
        packet = fallback_packet(source).model_copy(update={"executive_summary": f"Draft {next(candidates)}"})
        # Claim and release an independent write lock during generation.
        with closing(sqlite3.connect(db.DATABASE_PATH)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
        barrier.wait()
        return packet

    monkeypatch.setattr(routes_evidence.agent, "draft", draft)
    source = {"transaction_id": "txn-api"}
    responses = overlapping_posts(preview_client, EVIDENCE, (source, source))
    assert [response.status_code for response in responses] == [200, 200]
    drafts = [response.json() for response in responses]
    assert drafts[0]["packet"] != drafts[1]["packet"]
    assert preview_client.get(EVIDENCE + "/txn-api").json() in drafts
    assert rows("SELECT t.evidence_case_id, e.transaction_id FROM transactions t JOIN evidence_drafts e "
                "ON e.case_id = t.evidence_case_id") == [("txn-api", "txn-api")]


def test_evidence_rejects_missing_undisputed_and_removed_sources(preview_client, monkeypatch):
    source = {"transaction_id": "txn-api"}
    assert preview_client.post(EVIDENCE, json=source).status_code == 404
    payload = {**transaction_payload("undisputed"), "is_disputed": False}
    assert preview_client.post(SCORE, json=payload).status_code == 200
    assert preview_client.post(EVIDENCE, json={"transaction_id": "undisputed"}).status_code == 409
    assert preview_client.post(SCORE, json=transaction_payload()).status_code == 200

    def draft_then_remove(transaction):
        rows("DELETE FROM transactions WHERE transaction_id = ?", ("txn-api",))
        return fallback_packet(transaction)

    monkeypatch.setattr(routes_evidence.agent, "draft", draft_then_remove)
    assert preview_client.post(EVIDENCE, json=source).status_code == 503
    assert rows("SELECT * FROM evidence_drafts") == []


def test_evidence_rejects_stale_source_score(preview_client, monkeypatch):
    assert preview_client.post(SCORE, json=transaction_payload()).status_code == 200
    record = db.get_transaction("txn-api")
    replacement = record.score.model_copy(update={"reason": "Source changed during generation"})

    def draft_then_change_score(transaction):
        rows("UPDATE transactions SET score_payload = ? WHERE transaction_id = ?",
             (replacement.model_dump_json(), "txn-api"))
        return fallback_packet(transaction)

    monkeypatch.setattr(routes_evidence.agent, "draft", draft_then_change_score)
    response = preview_client.post(EVIDENCE, json={"transaction_id": "txn-api"})
    assert response.status_code == 503
    assert rows("SELECT * FROM evidence_drafts") == []
    assert rows("SELECT evidence_case_id FROM transactions") == [(None,)]
