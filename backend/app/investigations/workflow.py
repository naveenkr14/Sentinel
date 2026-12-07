"""Explicit case actions with atomic version updates and business history."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from app.investigations import access, records
from app.infrastructure import telemetry
from app.investigations.schemas import CaseRecord
from app.models.schemas import EvidencePacket
from app.security import policy


@dataclass(frozen=True)
class Change:
    event: str
    status: str
    rationale: str | None = None
    metadata: dict = field(default_factory=dict)
    assignee: int | None = None
    note_id: str | None = None
    resolution: str | None = None
    review_version: int | None = None


def _now():
    return access.utc_text(datetime.now(UTC))


@telemetry.tracked("investigation", "audit")
def _event(tx, identifier, version, change, actor_id, role, request_id, now, previous):
    try:
        _write_event(tx, identifier, version, change, actor_id, role, request_id, now, previous)
    except Exception:
        telemetry.count("case", "audit_failure")
        raise
    tx.after_commit(lambda: telemetry.count("case", change.event.lower()))


def _write_event(tx, identifier, version, change, actor_id, role, request_id, now, previous):
    tx.execute("""INSERT INTO investigation_events (
        id, case_id, version, event_type, actor_id, actor_role, occurred_at, previous_status,
        new_status, request_id, rationale, metadata, note_id
    ) VALUES (:event_id, :id, :version, :event, :actor, :role, :now, :previous,
              :new, :request, :rationale, :metadata, :note)
    """, event_id=uuid4().hex, id=identifier, version=version, event=change.event, actor=actor_id, role=role,
        now=now, previous=previous, new=change.status, request=request_id, rationale=change.rationale,
        metadata=json.dumps(change.metadata, ensure_ascii=False), note=change.note_id)


def _transaction_exists(tx, identifier):
    if tx.execute("SELECT 1 FROM transactions WHERE transaction_id = :id", id=identifier).fetchone() is None:
        raise HTTPException(404, "Scored transaction not found")


@telemetry.tracked("investigation", "create")
def create_case(principal, data, *, request_id):
    with access.authorized(principal, policy.CASES_CREATE, write=True) as (tx, role):
        identifier, now = uuid4().hex, _now()
        _transaction_exists(tx, data.primary_transaction_id)
        row = tx.execute("""INSERT INTO investigation_cases (
              id, primary_transaction_id, title, reason, priority, status, created_by, created_at, updated_at, version)
            VALUES (:id, :transaction, :title, :reason, :priority, 'OPEN', :actor, :now, :now, 1)
            ON CONFLICT (primary_transaction_id) WHERE status <> 'RESOLVED' DO NOTHING RETURNING *
        """, id=identifier, transaction=data.primary_transaction_id, title=data.title, reason=data.reason,
            priority=data.priority, actor=principal.user_id, now=now).fetchone()
        if row is None:
            telemetry.count("case", "conflict")
            raise HTTPException(409, "An active investigation already exists for this primary transaction")
        tx.execute("INSERT INTO investigation_transactions(case_id, transaction_id) VALUES (:id, :transaction)",
                   id=identifier, transaction=data.primary_transaction_id)
        change = Change("CASE_CREATED", "OPEN", data.reason,
                        {"primary_transaction_id": data.primary_transaction_id, "title": data.title, "priority": data.priority})
        _event(tx, identifier, 1, change, principal.user_id, role, request_id, now, None)
        return CaseRecord.model_validate(records.mapping(row))


def _assign(tx, case, command, actor, now):
    role, _ = access.user_role(tx, command.analyst_id)
    if not policy.permits(role, policy.CASES_INVESTIGATE):
        raise HTTPException(422, "Assignee must be an active fraud analyst")
    previous = case["assigned_to"]
    if previous == command.analyst_id:
        raise HTTPException(409, "Analyst is already assigned")
    return Change("CASE_ASSIGNED" if previous is None else "CASE_REASSIGNED", "ASSIGNED", command.rationale,
                  {"previous_assignee": previous, "assigned_to": command.analyst_id}, assignee=command.analyst_id)


def _start(tx, case, command, actor, now):
    return Change("INVESTIGATION_STARTED", "IN_PROGRESS", command.rationale)


def _add_note(tx, case, command, actor, now):
    note_id = uuid4().hex
    tx.execute("""INSERT INTO investigation_notes(id, case_id, author_id, created_at, content)
        VALUES (:note, :case, :actor, :now, :content)
    """, note=note_id, case=case["id"], actor=actor, now=now, content=command.content)
    return Change("NOTE_ADDED", case["status"], note_id=note_id)


def _link_transaction(tx, case, command, actor, now):
    _transaction_exists(tx, command.transaction_id)
    inserted = tx.execute("""INSERT INTO investigation_transactions(case_id, transaction_id)
        VALUES (:case, :source) ON CONFLICT (case_id, transaction_id) DO NOTHING
    """, case=case["id"], source=command.transaction_id).rowcount
    if inserted != 1:
        raise HTTPException(409, "Transaction is already linked to this case")
    return Change("TRANSACTION_LINKED", case["status"], command.rationale, {"transaction_id": command.transaction_id})


def _link_evidence(tx, case, command, actor, now):
    source = tx.execute("""SELECT e.transaction_id, e.created_at, e.payload
        FROM evidence_drafts e JOIN investigation_transactions t ON t.transaction_id = e.transaction_id
        WHERE t.case_id = :case AND e.case_id = :draft
    """, case=case["id"], draft=command.draft_id).fetchone()
    if source is None:
        raise HTTPException(404, "Evidence draft for a linked transaction not found")
    transaction_id, generated_at, payload = source
    try:
        packet = EvidencePacket.model_validate_json(payload)
        generated = access.utc_text(generated_at)
    except (ValidationError, TypeError, ValueError):
        raise HTTPException(409, "Evidence draft could not be verified") from None
    if packet.case_id != command.draft_id or not packet.grounding_passed or not packet.human_approval_required:
        raise HTTPException(409, "Evidence draft could not be verified")
    identifier, checksum = uuid4().hex, records.packet_hash(payload)
    inserted = tx.execute("""INSERT INTO investigation_evidence (
            id, case_id, transaction_id, source_draft_id, generated_at, linked_at, linked_by, snapshot_sha256, packet)
        VALUES (:id, :case, :transaction, :draft, :generated, :now, :actor, :hash, :packet)
        ON CONFLICT (case_id, source_draft_id, generated_at, snapshot_sha256) DO NOTHING
    """, id=identifier, case=case["id"], transaction=transaction_id, draft=command.draft_id, generated=generated,
        now=now, actor=actor, hash=checksum, packet=payload).rowcount
    if inserted != 1:
        raise HTTPException(409, "This evidence version is already linked")
    return Change("EVIDENCE_LINKED", case["status"], command.rationale,
                  {"evidence_id": identifier, "transaction_id": transaction_id, "snapshot_sha256": checksum})


def _submit_review(tx, case, command, actor, now):
    version = case["version"] + 1
    params = {f"evidence{index}": identifier for index, identifier in enumerate(command.evidence_ids)}
    if params:
        placeholders = [f":{key}" for key in params]
        joined = ", ".join(placeholders)
        count = tx.execute(f"SELECT count(*) FROM investigation_evidence WHERE case_id = :case AND id IN ({joined})",
                           case=case["id"], **params).fetchone()[0]
        if count != len(params):
            raise HTTPException(404, "Investigation evidence version not found")
    tx.execute("""INSERT INTO investigation_reviews (
            case_id, submitted_version, submitted_by, submitted_at, findings, rationale, proposed_resolution)
        VALUES (:case, :version, :actor, :now, :findings, :rationale, :resolution)
    """, case=case["id"], version=version, actor=actor, now=now, findings=command.findings,
        rationale=command.rationale, resolution=command.proposed_resolution)
    if params:
        values = ", ".join(f"(:case, :version, {placeholder})" for placeholder in placeholders)
        tx.execute(f"INSERT INTO investigation_review_evidence(case_id, submitted_version, evidence_id) VALUES {values}",
                   case=case["id"], version=version, **params)
    return Change("REVIEW_SUBMITTED", "PENDING_REVIEW", command.rationale,
                  {"submitted_version": version, "proposed_resolution": command.proposed_resolution})


def _review(tx, case, command, actor, now):
    review = records.review_row(tx, case["id"], command.submitted_version)
    if command.submitted_version != case["version"] or review is None or review["review_decision"] is not None:
        raise HTTPException(409, "Review submission is no longer pending at this version")
    if review["submitted_by"] == actor:
        raise HTTPException(403, "Insufficient permissions")
    updated = tx.execute("""UPDATE investigation_reviews SET reviewer_id = :actor, reviewed_at = :now,
            review_decision = :decision, review_rationale = :rationale, decision_version = :next
        WHERE case_id = :case AND submitted_version = :version AND review_decision IS NULL
    """, actor=actor, now=now, decision=command.decision, rationale=command.rationale, next=case["version"] + 1,
        case=case["id"], version=command.submitted_version).rowcount
    if updated != 1:
        raise HTTPException(409, "Review submission is no longer pending at this version")
    event, status = ("REVIEW_APPROVED", "APPROVED") if command.decision == "APPROVE" else (
        "REVIEW_CHANGES_REQUESTED", "IN_PROGRESS",
    )
    return Change(event, status, command.rationale, {"submitted_version": command.submitted_version})


def _resolve(tx, case, command, actor, now):
    review = records.review_row(tx, case["id"], command.submitted_version)
    if review is None or review["review_decision"] != "APPROVE" or review["decision_version"] != case["version"]:
        raise HTTPException(409, "Case resolution requires the current approval")
    if actor == review["submitted_by"]:
        raise HTTPException(403, "Insufficient permissions")
    return Change("CASE_RESOLVED", "RESOLVED", command.rationale,
                  {"submitted_version": command.submitted_version, "resolution": review["proposed_resolution"]},
                  resolution=review["proposed_resolution"], review_version=command.submitted_version)


_ACTIONS = {
    "assign": (policy.CASES_ASSIGN, {"OPEN", "ASSIGNED", "IN_PROGRESS"}, _assign),
    "start": (policy.CASES_INVESTIGATE, {"ASSIGNED"}, _start),
    "add_note": (policy.CASES_NOTES_ADD, {"IN_PROGRESS"}, _add_note),
    "link_transaction": (policy.CASES_TRANSACTIONS_LINK, {"IN_PROGRESS"}, _link_transaction),
    "link_evidence": (policy.CASES_EVIDENCE_LINK, {"IN_PROGRESS"}, _link_evidence),
    "submit_review": (policy.CASES_SUBMIT_REVIEW, {"IN_PROGRESS"}, _submit_review),
    "review": (policy.CASES_REVIEW, {"PENDING_REVIEW"}, _review),
    "resolve": (policy.CASES_RESOLVE, {"APPROVED"}, _resolve),
}


def execute_action(principal, identifier, command, *, request_id):
    with telemetry.operation("investigation", command.action):
        return _execute_action(principal, identifier, command, request_id=request_id)


def _execute_action(principal, identifier, command, *, request_id):
    permission, allowed, operation = _ACTIONS[command.action]
    with access.authorized(principal, permission, write=True) as (tx, role):
        actor = principal.user_id
        case = records.case_row(tx, identifier, actor, role, write=True)
        if not policy.permits(role, policy.CASES_READ_ALL) and case["assigned_to"] != actor:
            raise HTTPException(403, "Insufficient permissions")
        if command.expected_version != case["version"]:
            telemetry.count("case", "conflict")
            raise HTTPException(409, "Case version is stale")
        if case["status"] not in allowed:
            raise HTTPException(409, "Action is unavailable in the current case status")
        now = _now()
        change = operation(tx, case, command, actor, now)
        row = tx.execute("""UPDATE investigation_cases SET status = :new, updated_at = :now, version = version + 1,
                assigned_to = coalesce(:assignee, assigned_to), resolution = :resolution,
                resolved_at = :resolved_at, resolved_by = :resolver,
                resolution_rationale = :resolution_rationale, resolution_review_version = :review
            WHERE id = :case AND version = :version RETURNING *
        """, new=change.status, now=now, assignee=change.assignee, resolution=change.resolution,
            resolved_at=now if change.resolution else None, resolver=actor if change.resolution else None,
            resolution_rationale=change.rationale if change.resolution else None, review=change.review_version,
            case=identifier, version=command.expected_version).fetchone()
        if row is None:
            raise HTTPException(409, "Case version is stale")
        result = CaseRecord.model_validate(records.mapping(row))
        _event(tx, identifier, result.version, change, actor, role, request_id, now, case["status"])
        return result
