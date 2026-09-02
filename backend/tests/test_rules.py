"""Tests for deterministic velocity and merchant amount-spike rules."""

from datetime import datetime, timedelta, timezone

from app.models.schemas import Transaction
from app.risk.rules import evaluate_rules, merchant_amount_z_score


def make_transaction(identifier: str, merchant: str, amount: float, minutes: int) -> Transaction:
    """Build a compact transaction fixture."""

    return Transaction(
        transaction_id=identifier,
        merchant_id=merchant,
        amount=amount,
        timestamp=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes),
    )


def test_velocity_rule_counts_current_merchant_window() -> None:
    """Five transactions in ten minutes produce one velocity flag."""

    history = [make_transaction(str(index), "mrc-1", 20, index) for index in range(4)]
    result = evaluate_rules(make_transaction("current", "mrc-1", 20, 5), history)
    assert result.velocity_count == 5
    assert result.velocity_flag is True
    assert "merchant transactions" in result.flags[0]


def test_velocity_rule_ignores_other_merchants() -> None:
    """Transactions for a different merchant do not inflate velocity."""

    history = [make_transaction(str(index), "other", 20, index) for index in range(8)]
    result = evaluate_rules(make_transaction("current", "mrc-1", 20, 5), history)
    assert result.velocity_count == 1
    assert result.velocity_flag is False
    assert result.flags == []


def test_amount_z_score_rule_flags_large_merchant_spike() -> None:
    """A large amount above stable merchant history produces an amount flag."""

    history = [make_transaction(str(index), "mrc-1", amount, index) for index, amount in enumerate([10, 11, 9, 10, 12])]
    result = evaluate_rules(make_transaction("current", "mrc-1", 100, 20), history)
    assert merchant_amount_z_score(100, [10, 11, 9, 10, 12]) > 3
    assert result.amount_spike_flag is True
    assert result.amount_z_score > 3
