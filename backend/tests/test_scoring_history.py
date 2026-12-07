"""Compare indexed scoring with the original full-history reference."""

import shutil
from datetime import UTC, datetime, timedelta
from math import nextafter

import pytest
from fastapi import HTTPException

from app import demo
from app.api import routes_score
from app.models import db
from app.models.schemas import EvidencePacket, Transaction
from app.risk.rules import evaluate_rules
from test_api import configure_test_runtime, transaction_payload
from test_database import make_score


NOW = datetime(2026, 1, 1, 0, 10, tzinfo=UTC)


def payment(key, merchant="merchant", seconds=0, amount=10.0):
    values = transaction_payload(key)
    values.update(merchant_id=merchant, timestamp=NOW + timedelta(seconds=seconds), amount=amount)
    return Transaction.model_validate(values)


@pytest.mark.parametrize("size", [0, 6, 300])
@pytest.mark.parametrize("demo_mode", [False, True])
def test_scoring_matches_full_history(tmp_path, monkeypatch, size, demo_mode):
    configure_test_runtime(monkeypatch, tmp_path)
    monkeypatch.setattr(routes_score, "DEMO_DATA", demo_mode)
    records = [
        payment("same-time-later-id", seconds=-600, amount=1e16),
        payment("same-time-earlier-id", seconds=-600, amount=0.8),
        payment("before-inclusive-window", seconds=-600.000001, amount=0.4),
        payment("exact-now", amount=5.0),
        payment("future", seconds=0.000001, amount=30.0),
        payment("unrelated", merchant="Merchant", amount=1e18),
    ]
    records += [payment(f"extra-{index}", f"other-{index % 8}", index - 200) for index in range(max(0, size - 6))]
    for item in reversed(records[:size]):
        db.save_transaction(item, make_score(item))

    target = payment("new", amount=8.0)
    all_history = db.list_transaction_inputs()
    if demo_mode:
        expected = demo.score(target, all_history)
    else:
        expected = routes_score.score_transaction(target, all_history)
    actual = routes_score.score(target)
    assert actual == expected
    assert routes_score.score(target) == actual
    if size:
        assert actual.rules.velocity_count == 4
        assert actual.rules.amount_z_score == expected.rules.amount_z_score


def test_order_timezone_and_migration_preserve_evidence(tmp_path, monkeypatch):
    old_path = tmp_path / "old.sqlite3"
    new_path = tmp_path / "copy.sqlite3"
    migrations = db._MIGRATIONS
    monkeypatch.setattr(db, "_MIGRATIONS", migrations[:3])
    earlier = payment("a", seconds=-30, amount=1.0)
    later = payment("z", seconds=-30, amount=1e16)
    db.save_transaction(earlier, make_score(earlier), old_path)
    db.save_transaction(later, make_score(later), old_path)
    packet = EvidencePacket(
        case_id="a", executive_summary="Fictional migration test", recommended_action="Review",
        generated_by="deterministic_fallback",
    )
    linked = db.save_evidence(packet, old_path)
    with db._connect(old_path) as connection:
        # A creation-time tie makes transaction ID the final ordering key.
        connection.execute("UPDATE transactions SET created_at = ?", (NOW.isoformat(),))
        connection.execute("UPDATE transactions SET transaction_payload = json_set(transaction_payload, '$.timestamp', ?) "
                           "WHERE transaction_id = 'a'", ("2026-01-01T05:39:30+05:30",))
    shutil.copyfile(old_path, new_path)
    reference = db.list_transaction_inputs(old_path)
    monkeypatch.setattr(db, "_MIGRATIONS", migrations)
    db.init_db(new_path)
    db.init_db(new_path)
    actual = db.list_merchant_history("merchant", new_path)
    assert [(item.transaction_id, item.timestamp, item.amount) for item in actual] == [
        (item.transaction_id, item.timestamp, item.amount) for item in reference
    ]
    assert evaluate_rules(payment("probe"), actual) == evaluate_rules(payment("probe"), reference)
    assert db.get_evidence("a", new_path) == linked
    assert db.get_transaction("a", new_path).evidence_reference == "a"
    assert [row["version"] for row in db.list_schema_migrations(new_path)] == [1, 2, 3, 4, 5, 6, 7, 8]


def test_amount_spike_uses_unrounded_values_and_original_summation_order(tmp_path):
    path = tmp_path / "history.sqlite3"
    for item in (payment("first", seconds=-30, amount=1.0), payment("second", seconds=-20, amount=3.0)):
        db.save_transaction(item, make_score(item), path)
    reference = db.list_transaction_inputs(path)
    history = db.list_merchant_history("merchant", path)
    for amount, expected_flag in ((5.0, True), (nextafter(5.0, 0.0), False)):
        probe = payment("new", amount=amount)
        rules = evaluate_rules(probe, history)
        assert rules == evaluate_rules(probe, reference)
        assert rules.amount_z_score == 3.0
        assert rules.amount_spike_flag is expected_flag
    exact_decimal = payment("exact-decimal", seconds=-10, amount=nextafter(0.1, 1.0))
    db.save_transaction(exact_decimal, make_score(exact_decimal), path)
    assert db.list_merchant_history("merchant", path)[-1].amount.hex() == exact_decimal.amount.hex()


def test_missing_required_merchant_history_fails_without_partial_write(tmp_path, monkeypatch):
    configure_test_runtime(monkeypatch, tmp_path)
    item = payment("stored")
    db.save_transaction(item, make_score(item))
    with db._connect(None) as connection:
        connection.execute("UPDATE transactions SET transaction_payload = json_remove(transaction_payload, '$.amount')")
    with pytest.raises(HTTPException, match="transaction listing failed") as error:
        routes_score.score(payment("new"))
    assert error.value.status_code == 503
    assert db.get_transaction("new") is None
