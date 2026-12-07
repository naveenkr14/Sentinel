"""Bounded, case-scoped reads and shared row helpers."""

import hashlib
import json

from fastapi import HTTPException

from app.investigations import access
from app.investigations.schemas import (
    CaseAuditPage, CaseEventRecord, CaseEvidenceRecord, CaseNoteRecord, CasePage, CaseRecord, CaseReviewRecord,
)
from app.models.schemas import EvidencePacket
from app.security import policy


def mapping(row):
    return dict(row._mapping if hasattr(row, "_mapping") else row)


def case_scope(role):
    if policy.permits(role, policy.CASES_READ_ALL):
        return ""
    return " AND (created_by = :viewer OR assigned_to = :viewer)"


def case_row(tx, identifier, actor_id, role, *, write=False):
    lock = (" FOR UPDATE" if write else " FOR SHARE") if tx.postgres else ""
    row = tx.execute("SELECT * FROM investigation_cases WHERE id = :id" + case_scope(role) + lock,
                     id=identifier, viewer=actor_id).fetchone()
    if row is None:
        raise HTTPException(404, "Investigation case not found")
    return mapping(row)


def get_case(principal, identifier):
    with access.authorized(principal, policy.CASES_READ) as (tx, role):
        return CaseRecord.model_validate(case_row(tx, identifier, principal.user_id, role))


def list_cases(principal, *, limit=30, after_id=None, status=None, priority=None, assigned_to=None):
    with access.authorized(principal, policy.CASES_READ) as (tx, role):
        conditions = ["1 = 1" + case_scope(role)]
        params = {"viewer": principal.user_id, "limit": limit + 1}
        for column, value in (("status", status), ("priority", priority), ("assigned_to", assigned_to)):
            if value is not None:
                conditions.append(f"{column} = :{column}")
                params[column] = value
        if after_id is not None:
            cursor = case_row(tx, after_id, principal.user_id, role)
            conditions.append("(created_at, id) < (:created_at, :after_id)")
            params.update(created_at=cursor["created_at"], after_id=after_id)
        rows = tx.execute("SELECT * FROM investigation_cases WHERE " + " AND ".join(conditions)
                          + " ORDER BY created_at DESC, id DESC LIMIT :limit", **params).fetchall()
        items = [CaseRecord.model_validate(mapping(row)) for row in rows[:limit]]
        return CasePage(items=items, next_after_id=items[-1].id if len(rows) > limit else None)


def get_audit(principal, identifier, *, limit=30, after_version=0):
    with access.authorized(principal, policy.CASES_AUDIT_READ) as (tx, role):
        case_row(tx, identifier, principal.user_id, role)
        rows = tx.execute("""SELECT e.*, n.content AS note_content, n.created_at AS note_at, n.author_id AS note_author
            FROM investigation_events e LEFT JOIN investigation_notes n ON n.id = e.note_id
            WHERE e.case_id = :id AND e.version > :after ORDER BY e.version LIMIT :limit
        """, id=identifier, after=after_version, limit=limit + 1).fetchall()
        items = []
        for item in rows[:limit]:
            event = mapping(item)
            note = None
            if event["note_id"] is not None:
                note = CaseNoteRecord(id=event["note_id"], content=event["note_content"],
                                      author_id=event["note_author"], created_at=event["note_at"])
            event["metadata"] = json.loads(event["metadata"])
            items.append(CaseEventRecord.model_validate({**event, "note": note}))
        return CaseAuditPage(items=items, next_after_version=items[-1].version if len(rows) > limit else None)


def packet_hash(packet):
    return hashlib.sha256(packet.encode("utf-8")).hexdigest()


def get_evidence(principal, identifier, evidence_id):
    with access.authorized(principal, policy.CASES_READ) as (tx, role):
        case_row(tx, identifier, principal.user_id, role)
        result = tx.execute("SELECT * FROM investigation_evidence WHERE case_id = :id AND id = :evidence",
                            id=identifier, evidence=evidence_id).fetchone()
        if result is None:
            raise HTTPException(404, "Investigation evidence version not found")
        row = mapping(result)
        if packet_hash(row["packet"]) != row["snapshot_sha256"]:
            raise HTTPException(503, "Investigation evidence integrity check failed")
        row["packet"] = EvidencePacket.model_validate_json(row["packet"])
        return CaseEvidenceRecord.model_validate(row)


def review_row(tx, identifier, submitted_version):
    result = tx.execute("""SELECT * FROM investigation_reviews
        WHERE case_id = :id AND submitted_version = :version
    """, id=identifier, version=submitted_version).fetchone()
    return mapping(result) if result is not None else None


def get_review(principal, identifier, submitted_version):
    with access.authorized(principal, policy.CASES_READ) as (tx, role):
        case_row(tx, identifier, principal.user_id, role)
        review = review_row(tx, identifier, submitted_version)
        if review is None:
            raise HTTPException(404, "Investigation review not found")
        rows = tx.execute("""SELECT evidence_id FROM investigation_review_evidence
            WHERE case_id = :id AND submitted_version = :version ORDER BY evidence_id
        """, id=identifier, version=submitted_version).fetchall()
        return CaseReviewRecord.model_validate({**review, "evidence_ids": [row[0] for row in rows]})
