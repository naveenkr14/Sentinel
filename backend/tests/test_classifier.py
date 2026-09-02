"""Tests for classifier loading and the explicitly labeled pre-training fallback."""

from datetime import datetime, timezone
from pathlib import Path

from app.models.schemas import Transaction
from app.risk.classifier import Classifier


def test_classifier_fallback_is_bounded_and_available_without_artifact() -> None:
    """The API remains usable before a local LightGBM artifact is trained."""

    classifier = Classifier(model=None, artifact_path=Path("does-not-exist.pkl"))
    transaction = Transaction(transaction_id="txn", merchant_id="mrc", amount=900, timestamp=datetime.now(timezone.utc))
    probability = classifier.predict_probability(transaction, rule_signal=1.0)
    assert classifier.is_trained is False
    assert 0.0 <= probability <= 1.0
    assert probability > 0.3
