from app import demo
from app.models import db


def test_demo_seed_is_repeatable_and_metrics_match_known_outcomes(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DATABASE_PATH", tmp_path / "preview.sqlite3")

    demo.seed()
    records = db.list_transactions()
    demo.seed()

    assert db.list_transactions() == records
    assert len(records) == len(demo.CASES)
    assert {record.score.decision for record in records} == {"ALLOW", "REVIEW", "BLOCK"}
    disputed = [record for record in records if record.transaction.is_disputed]
    assert len(disputed) == 4
    for record in disputed:
        evidence = db.get_evidence(record.evidence_reference)
        assert evidence is not None
        assert evidence.packet.human_approval_required
        assert evidence.packet.grounding_passed
        assert evidence.packet.decision == record.score.decision

    metrics = demo.metrics()
    assert metrics.status == "demo"
    assert metrics.dataset_row_count == len(records)
    true_negative, false_positive = metrics.confusion_matrix[0]
    false_negative, true_positive = metrics.confusion_matrix[1]
    assert true_negative + false_positive == metrics.legitimate_count
    assert false_negative + true_positive == metrics.fraud_count
