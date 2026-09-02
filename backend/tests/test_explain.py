"""Tests for the analyst-facing top-feature explanation adapter."""

from app.models.schemas import RuleResult, Transaction
from app.risk.explain import top_features


def test_explanation_contains_model_and_rule_signals() -> None:
    """Explanations stay available without requiring SHAP at request time."""

    transaction = Transaction.model_validate({"transaction_id": "txn", "merchant_id": "mrc", "amount": 4, "timestamp": "2026-01-01T00:00:00Z"})
    rules = RuleResult(velocity_count=5, velocity_flag=True, flags=["velocity burst"])
    features = top_features(transaction, 0.6, rules)
    names = {feature.feature for feature in features}
    assert "model_probability" in names
    assert "merchant_velocity" in names
    assert all(feature.explanation for feature in features)
