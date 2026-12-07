"""Investigation lifecycle, access, concurrency and durable migration on both adapters."""

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier, Event
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from app import config, storage
from app.api import routes_evidence
from app.investigations import access, records, workflow
from app.investigations.schemas import CaseAction, CaseCreate
from app.main import app
from app.models import db
from app.models.schemas import Transaction, transaction_dict
from app.security import admin
from app.security.persistence import security_write
from test_api import configure_test_runtime, transaction_payload
from test_database import make_score
from test_security_phase6 import PASSWORD, backend, fixture_hash, root_operator

CASES = "/api/v1/cases"
ACTION = TypeAdapter(CaseAction)


def seed(identifier):
    row = Transaction.model_validate(transaction_payload(identifier))
    return storage.save_transaction(row, make_score(row))


def person(username, role, fixture_hash):
    legacy = "ADMIN" if role == "ADMIN" else "ANALYST"
    user = storage.create_user(username + "@example.invalid", fixture_hash, legacy)
    if role != "FRAUD_ANALYST" and role != "ADMIN":
        with security_write() as tx:
            tx.execute("UPDATE users SET access_role = :role WHERE id = :id", role=role, id=user["id"])
    return user


def principal(user, password_hash):
    return access.CasePrincipal(user["id"], verified_password_hash=password_hash)


def client_for(stack, user):
    client = stack.enter_context(TestClient(app))
    response = client.post("/api/v1/auth/login", json={"username": user["username"], "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = client.get("/api/v1/auth/csrf").json()["csrf_token"]
    return client


def data(transaction_id):
    return {"primary_transaction_id": transaction_id, "title": "Fictional transaction review",
            "reason": "Check the source and review the saved recommendation", "priority": "HIGH"}


def action(client, case, name, expected_status=200, **payload):
    response = client.post(f"{CASES}/{case['id']}/actions",
                           json={"action": name, "expected_version": case["version"], **payload})
    assert response.status_code == expected_status, response.text
    return response.json()


def apply(actor, case, name, **payload):
    command = ACTION.validate_python({"action": name, "expected_version": case.version, **payload})
    return workflow.execute_action(actor, case.id, command, request_id=uuid4().hex)


def create(actor, transaction_id):
    return workflow.create_case(actor, CaseCreate(**data(transaction_id)), request_id=uuid4().hex)


def reason():
    return {"rationale": "Fictional review rationale"}


@pytest.fixture
def people(backend, fixture_hash, monkeypatch):
    monkeypatch.setattr(config, "INVESTIGATIONS_ENABLED", True)
    return {
        role: person(role, permission, fixture_hash)
        for role, permission in (("analyst", "FRAUD_ANALYST"), ("other", "FRAUD_ANALYST"), ("lead", "SUPERVISOR"),
                                 ("administrator", "ADMIN"), ("auditor", "AUDITOR"), ("viewer", "VIEWER"))
    }


def test_lifecycle_pins_evidence_approval_and_separate_resolution(people, monkeypatch):
    original = seed("source")
    seed("related")
    with ExitStack() as stack:
        analyst, supervisor, auditor = (client_for(stack, people[role]) for role in ("analyst", "lead", "auditor"))
        draft = analyst.post("/api/v1/evidence", json={"transaction_id": "source"})
        assert draft.status_code == 200, draft.text
        first_packet = draft.json()["packet"]
        created = analyst.post(CASES, json=data("source"))
        assert created.status_code == 201 and created.headers["location"].startswith(CASES + "/")
        assert created.headers["cache-control"] == "no-store"
        case = created.json()
        identifier = case["id"]
        assert case["status"] == "OPEN"
        assert analyst.post(CASES, json=data("source")).status_code == 409
        case = action(supervisor, case, "assign", analyst_id=people["analyst"]["id"], **reason())
        assert case["status"] == "ASSIGNED"
        action(analyst, case, "add_note", 409, content="Start first")
        case = action(analyst, case, "start", **reason())
        action(analyst, case, "add_note", 422, content="cvv: 123")
        case = action(analyst, case, "add_note", content="The source was checked against the fictional record.")
        case = action(analyst, case, "link_transaction", transaction_id="related", **reason())
        action(analyst, case, "link_evidence", 404, draft_id="related", **reason())
        case = action(analyst, case, "link_evidence", draft_id="source", **reason())
        action(analyst, case, "link_evidence", 409, draft_id="source", **reason())
        audit = auditor.get(f"{CASES}/{identifier}/audit").json()["items"]
        first_id = audit[-1]["metadata"]["evidence_id"]
        assert [event["event_type"] for event in audit] == [
            "CASE_CREATED", "CASE_ASSIGNED", "INVESTIGATION_STARTED", "NOTE_ADDED",
            "TRANSACTION_LINKED", "EVIDENCE_LINKED",
        ]
        assert audit[3]["note"]["author_id"] == people["analyst"]["id"]
        assert audit[3]["note"]["content"].startswith("The source")
        action(analyst, case, "submit_review", 422, findings="Findings", evidence_ids=[],
               proposed_resolution="CONFIRMED_FRAUD", **reason())
        case = action(analyst, case, "submit_review", findings="First findings", evidence_ids=[first_id],
                      proposed_resolution="FALSE_POSITIVE", **reason())
        first_review = case["version"]
        action(analyst, case, "link_evidence", 409, draft_id="source", **reason())

        original_draft = routes_evidence.agent.draft
        monkeypatch.setattr(routes_evidence.agent, "draft",
                            lambda source: original_draft(source).model_copy(update={"executive_summary": "Fictional revised draft"}))
        replaced = analyst.post("/api/v1/evidence", json={"transaction_id": "source"})
        assert replaced.json()["packet"] != first_packet
        snapshot = auditor.get(f"{CASES}/{identifier}/evidence/{first_id}").json()
        assert snapshot["packet"] == first_packet
        enough = action(supervisor, case, "review", submitted_version=first_review, decision="REQUEST_CHANGES", **reason())
        assert enough["status"] == "IN_PROGRESS"
        action(supervisor, enough, "resolve", 409, submitted_version=first_review, **reason())
        case = action(analyst, enough, "link_evidence", draft_id="source", **reason())
        second_id = auditor.get(f"{CASES}/{identifier}/audit").json()["items"][-1]["metadata"]["evidence_id"]
        assert first_id != second_id
        action(analyst, case, "submit_review", 404, findings="Check case scope", evidence_ids=["a" * 32],
               proposed_resolution="FALSE_POSITIVE", **reason())
        case = action(analyst, case, "submit_review", findings="Updated findings", evidence_ids=[second_id],
                      proposed_resolution="CONFIRMED_FRAUD", **reason())
        current = case["version"]
        action(supervisor, case, "review", 409, submitted_version=first_review, decision="APPROVE", **reason())
        case = action(supervisor, case, "review", submitted_version=current, decision="APPROVE", **reason())
        assert case["status"] == "APPROVED" and case["resolution"] is None
        action(analyst, case, "link_evidence", 409, draft_id="source", **reason())
        case = action(supervisor, case, "resolve", submitted_version=current, **reason())
        assert case["status"] == "RESOLVED" and case["resolution"] == "CONFIRMED_FRAUD"
        assert case["resolution_review_version"] == current and case["resolved_by"] == people["lead"]["id"]
        action(supervisor, case, "resolve", 409, submitted_version=current, **reason())
        for version, evidence_id, decision in ((first_review, first_id, "REQUEST_CHANGES"), (current, second_id, "APPROVE")):
            review = auditor.get(f"{CASES}/{identifier}/reviews/{version}").json()
            assert review["submitted_by"] == people["analyst"]["id"]
            assert review["reviewer_id"] == people["lead"]["id"]
            assert review["evidence_ids"] == [evidence_id] and review["review_decision"] == decision
        original_after = storage.get_transaction("source")
        assert original_after.transaction == original.transaction and original_after.score == original.score
        assert storage.get_evidence("source").packet.human_approval_required is True
        assert analyst.post(CASES, json=data("source")).status_code == 201
        page = auditor.get(f"{CASES}/{identifier}/audit", params={"limit": 3}).json()
        assert page["next_after_version"] == 3
        remaining = auditor.get(f"{CASES}/{identifier}/audit", params={"after_version": 3}).json()["items"]
        assert [event["version"] for event in page["items"] + remaining] == list(range(1, case["version"] + 1))


def test_case_access_is_scoped_to_live_people(people, fixture_hash, monkeypatch):
    seed("restricted")
    with ExitStack() as stack:
        analyst, other, supervisor, administrator, auditor, viewer = (
            client_for(stack, people[name]) for name in ("analyst", "other", "lead", "administrator", "auditor", "viewer")
        )
        assert viewer.get(CASES).status_code == 403
        assert viewer.post(CASES, json=data("restricted")).status_code == 403
        assert administrator.post(CASES, headers={"X-CSRF-Token": ""}, json=data("restricted")).status_code == 403
        case = analyst.post(CASES, json=data("restricted")).json()
        location = f"{CASES}/{case['id']}"
        assert other.get(location).status_code == 404
        assert other.get(location + "/audit").status_code == 404
        assert other.get(CASES, params={"after_id": case["id"]}).status_code == 404
        assert other.get(CASES).json()["items"] == []
        assert auditor.get(location).status_code == 200
        action(auditor, case, "assign", 403, analyst_id=people["analyst"]["id"], **reason())
        action(analyst, case, "assign", 403, analyst_id=people["analyst"]["id"], **reason())
        action(supervisor, case, "assign", 422, analyst_id=people["viewer"]["id"], **reason())
        case = action(administrator, case, "assign", analyst_id=people["analyst"]["id"], **reason())
        case = action(analyst, case, "start", **reason())
        changed = action(supervisor, case, "assign", analyst_id=people["other"]["id"], **reason())
        action(analyst, changed, "start", 403, **reason())
        assert other.get(location).status_code == 200
        assert other.get(CASES, params={"status": "ASSIGNED", "assigned_to": people["other"]["id"]}).json()["items"]
        admin.revoke_sessions(admin.Operator(people["administrator"]["id"], fixture_hash), people["other"]["username"])
        assert other.get(location).status_code == 401
        with security_write() as tx:
            tx.execute("UPDATE users SET status = 'DISABLED' WHERE id = :id", id=people["other"]["id"])
        action(supervisor, changed, "assign", 422, analyst_id=people["other"]["id"], **reason())
        assert TestClient(app).get(location, headers={"Authorization": "Bearer fictional-service-key"}).status_code == 401
        monkeypatch.setattr(config, "INVESTIGATIONS_ENABLED", False)
        assert supervisor.get(location).status_code == 403
        monkeypatch.setattr(config, "INVESTIGATIONS_ENABLED", True)
        monkeypatch.setattr(config, "LOCAL_PREVIEW", True)
        assert supervisor.get(location).status_code == 403


def test_review_submitter_cannot_approve_after_role_change(people, fixture_hash):
    seed("separation")
    operator = principal(people["analyst"], fixture_hash)
    supervisor = principal(people["lead"], fixture_hash)
    case = create(operator, "separation")
    case = apply(supervisor, case, "assign", analyst_id=operator.user_id, **reason())
    case = apply(operator, case, "start", **reason())
    case = apply(operator, case, "submit_review", findings="Pending review", proposed_resolution="INSUFFICIENT_EVIDENCE",
                 evidence_ids=[], **reason())
    with security_write() as tx:
        tx.execute("UPDATE users SET role = 'ADMIN', access_role = NULL WHERE id = :id", id=operator.user_id)
    with pytest.raises(HTTPException) as rejected:
        apply(operator, case, "review", submitted_version=case.version, decision="APPROVE", **reason())
    assert rejected.value.status_code == 403
    assert records.get_review(supervisor, case.id, case.version).review_decision is None
    assert records.get_case(supervisor, case.id).version == case.version


def _race(*operations):
    start = Barrier(len(operations), timeout=7)

    def attempt(operation):
        start.wait()
        try:
            return operation()
        except HTTPException as error:
            return error.status_code

    with ThreadPoolExecutor(max_workers=len(operations)) as group:
        results = list(group.map(attempt, operations))
    assert results.count(409) == 1, results
    return next(result for result in results if result != 409)


def test_concurrent_creation_assignment_approval_and_resolution(people, fixture_hash):
    seed("raced")
    analysts = [principal(people[name], fixture_hash) for name in ("analyst", "other")]
    managers = [principal(people[name], fixture_hash) for name in ("lead", "administrator")]
    case = _race(*(lambda actor=actor: create(actor, "raced") for actor in analysts))
    case = _race(*(lambda index=index: apply(managers[index], case, "assign", analyst_id=analysts[index].user_id, **reason())
                   for index in range(2)))
    assigned = next(actor for actor in analysts if actor.user_id == case.assigned_to)
    case = _race(*(lambda: apply(assigned, case, "start", **reason()) for _ in range(2)))
    case = apply(assigned, case, "submit_review", findings="Completed review", evidence_ids=[],
                 proposed_resolution="FALSE_POSITIVE", **reason())
    submitted = case.version
    case = _race(*(lambda actor=actor: apply(actor, case, "review", submitted_version=submitted, decision="APPROVE", **reason())
                   for actor in managers))
    case = _race(*(lambda actor=actor: apply(actor, case, "resolve", submitted_version=submitted, **reason())
                   for actor in managers))
    assert case.status == "RESOLVED" and case.version == 6
    trail = records.get_audit(managers[0], case.id).items
    assert [event.version for event in trail] == list(range(1, 7))
    assert len({event.request_id for event in trail}) == 6


def test_case_and_note_rollback_with_append_only_audit(people, fixture_hash, monkeypatch):
    seed("atomic")
    seed("rollback")
    analyst, supervisor = (principal(people[name], fixture_hash) for name in ("analyst", "lead"))
    case = create(analyst, "atomic")
    case = apply(supervisor, case, "assign", analyst_id=analyst.user_id, **reason())
    case = apply(analyst, case, "start", **reason())

    def broken(*_):
        raise storage.DatabaseError("simulated audit insert failure")

    with monkeypatch.context() as sandbox:
        sandbox.setattr(workflow, "_event", broken)
        with pytest.raises(HTTPException, match="storage unavailable"):
            apply(analyst, case, "add_note", content="This must roll back")
        with pytest.raises(HTTPException, match="storage unavailable"):
            create(analyst, "rollback")
    assert records.get_case(analyst, case.id).version == case.version
    with security_write() as tx:
        assert tx.execute("SELECT count(*) FROM investigation_notes").fetchone()[0] == 0
        assert tx.execute("SELECT count(*) FROM investigation_cases").fetchone()[0] == 1
    with pytest.raises(storage.DatabaseError):
        with security_write() as tx:
            tx.execute("DELETE FROM investigation_events WHERE case_id = :id", id=case.id)
    assert len(records.get_audit(analyst, case.id).items) == case.version


def test_write_rechecks_permissions_after_concurrent_role_change(people, fixture_hash):
    seed("permission-lock")
    analyst, supervisor = (principal(people[name], fixture_hash) for name in ("analyst", "lead"))
    case = create(analyst, "permission-lock")
    case = apply(supervisor, case, "assign", analyst_id=analyst.user_id, **reason())
    case = apply(analyst, case, "start", **reason())
    attempted = Event()

    def write_note():
        attempted.set()
        with pytest.raises(HTTPException) as blocked:
            apply(analyst, case, "add_note", content="The previous permission cannot be reused.")
        return blocked.value.status_code

    with ThreadPoolExecutor(max_workers=1) as worker:
        with security_write() as tx:
            tx.execute("UPDATE users SET access_role = 'AUDITOR' WHERE id = :id", id=analyst.user_id)
            future = worker.submit(write_note)
            assert attempted.wait(5)
        assert future.result(timeout=8) == 403
    audit = records.get_audit(supervisor, case.id)
    assert [event.version for event in audit.items] == [1, 2, 3]


def test_case_query_pagination_and_filter_order(people, fixture_hash):
    actor = principal(people["administrator"], fixture_hash)
    for name in ("cursor-1", "cursor-2", "cursor-3"):
        seed(name)
        create(actor, name)
    with security_write() as tx:
        tx.execute("UPDATE investigation_cases SET created_at = '2026-01-01T00:00:00.000000+00:00'")
    first = records.list_cases(actor, limit=2, status="OPEN", priority="HIGH")
    last = records.list_cases(actor, after_id=first.next_after_id, limit=2, status="OPEN")
    ids = [record.id for record in first.items + last.items]
    assert ids == sorted(ids, reverse=True) and len(set(ids)) == 3 and last.next_after_id is None
    assert records.list_cases(actor, status="PENDING_REVIEW").items == []


def test_v8_copy_preserves_resolved_case_and_evidence_bytes(monkeypatch, tmp_path, fixture_hash):
    url = os.getenv("SENTINEL_POSTGRES_TEST_URL")
    if not url:
        pytest.skip("Real PostgreSQL required for rehearsal")
    from alembic import command
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError
    from app.evidence.drafting import draft_evidence
    from benchmarks.pg_rehearsal import alembic_run, disposable_database
    from migrate_sqlite_to_postgres import migrate

    configure_test_runtime(monkeypatch, tmp_path)
    for flag in ("DEMO_DATA", "HOSTED_DEMO", "LOCAL_PREVIEW"):
        monkeypatch.setattr(config, flag, False)
    monkeypatch.setattr(config, "STORAGE_BACKEND", "sqlite")
    monkeypatch.setattr(config, "INVESTIGATIONS_ENABLED", True)
    analyst = principal(person("copy-analyst", "FRAUD_ANALYST", fixture_hash), fixture_hash)
    supervisor = principal(person("copy-supervisor", "SUPERVISOR", fixture_hash), fixture_hash)
    stored = seed("copy-source")
    storage.save_evidence(draft_evidence(stored, routes_evidence.agent, demo=True), source=stored)
    case = create(analyst, "copy-source")
    case = apply(supervisor, case, "assign", analyst_id=analyst.user_id, **reason())
    case = apply(analyst, case, "start", **reason())
    case = apply(analyst, case, "add_note", content="Preserved investigation note")
    case = apply(analyst, case, "link_evidence", draft_id="copy-source", **reason())
    evidence_id = records.get_audit(analyst, case.id).items[-1].metadata["evidence_id"]
    case = apply(analyst, case, "submit_review", findings="Fictional copy", evidence_ids=[evidence_id],
                 proposed_resolution="FALSE_POSITIVE", **reason())
    submitted = case.version
    case = apply(supervisor, case, "review", submitted_version=submitted, decision="APPROVE", **reason())
    case = apply(supervisor, case, "resolve", submitted_version=submitted, **reason())
    audit, evidence = records.get_audit(analyst, case.id), records.get_evidence(analyst, case.id, evidence_id)
    review = records.get_review(analyst, case.id, submitted)
    db_path = db.DATABASE_PATH
    original_bytes = hashlib.sha256(db_path.read_bytes()).hexdigest()
    with disposable_database(url) as (destination, engine):
        dry_run = migrate(db_path, engine)
        copied = migrate(db_path, engine, apply=True)
        assert copied["rows"] == dry_run["rows"]
        assert copied["rows"]["investigation_events"] == case.version
        with engine.connect() as connection:
            stored_packet = connection.scalar(text("SELECT packet FROM investigation_evidence"))
            assert hashlib.sha256(stored_packet.encode()).hexdigest() == evidence.snapshot_sha256
        monkeypatch.setattr(config, "STORAGE_BACKEND", "postgresql")
        monkeypatch.setattr(config, "DATABASE_URL", destination.render_as_string(hide_password=False))
        try:
            assert records.get_case(analyst, case.id) == case
            assert records.get_audit(analyst, case.id) == audit
            assert records.get_evidence(analyst, case.id, evidence_id) == evidence
            assert records.get_review(analyst, case.id, submitted) == review
            with pytest.raises(SQLAlchemyError, match="approved downgrade plan"):
                alembic_run(engine, command.downgrade, "0004_jobs")
        finally:
            storage.dispose()
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == original_bytes
