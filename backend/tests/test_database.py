"""Tests for durable transaction and evidence persistence."""

from datetime import datetime, timezone

from app.models.db import get_transaction, init_db, link_evidence, list_transactions, save_evidence, save_transaction
from app.models.schemas import EvidencePacket, RuleResult, ScoreResponse, Transaction


def make_transaction() -> Transaction:
    return Transaction(
        transaction_id="txn-db",
        merchant_id="mrc-db",
        amount=25,
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
        is_disputed=True,
    )


def make_score(transaction: Transaction) -> ScoreResponse:
    return ScoreResponse(
        transaction_id=transaction.transaction_id,
        merchant_id=transaction.merchant_id,
        amount=transaction.amount,
        timestamp=transaction.timestamp,
        currency=transaction.currency,
        is_disputed=transaction.is_disputed,
        model_probability=0.8,
        risk_score=80.0,
        threshold=0.62,
        model_version="test-model",
        decision="BLOCK",
        reason="test decision",
        rules=RuleResult(),
    )


def test_transaction_and_evidence_survive_retrieval(tmp_path) -> None:
    path = tmp_path / "sentinel.sqlite3"
    transaction = make_transaction()
    save_transaction(transaction, make_score(transaction), path)

    retrieved = get_transaction(transaction.transaction_id, path)
    assert retrieved is not None
    assert retrieved.transaction.amount == transaction.amount
    assert retrieved.score.decision == "BLOCK"
    assert len(list_transactions(path)) == 1

    packet = EvidencePacket(
        case_id=transaction.transaction_id,
        executive_summary="Source-only test packet.",
        recommended_action="Human review.",
        generated_by="deterministic_fallback",
        grounding_passed=True,
        human_approval_required=True,
    )
    save_evidence(packet, path)
    link_evidence(transaction.transaction_id, packet.case_id, path)
    linked = get_transaction(transaction.transaction_id, path)
    assert linked is not None
    assert linked.evidence_reference == transaction.transaction_id


def test_schema_initialization_is_idempotent(tmp_path) -> None:
    path = tmp_path / "sentinel.sqlite3"
    init_db(path)
    init_db(path)
    assert get_transaction("missing", path) is None
