"""Tests for classifier loading and fail-closed pre-training behavior."""

from datetime import datetime, timezone
from pathlib import Path
import pickle

import pytest

from app.models.schemas import Transaction
from app.risk.classifier import Classifier, ModelUnavailableError


def test_classifier_without_artifact_fails_closed() -> None:
    """No fake probability is returned before a real LightGBM artifact is trained."""

    classifier = Classifier(model=None, artifact_path=Path("does-not-exist.pkl"))
    transaction = Transaction(transaction_id="txn", merchant_id="mrc", amount=900, timestamp=datetime.now(timezone.utc))
    assert classifier.is_trained is False
    with pytest.raises(ModelUnavailableError, match="retrain"):
        classifier.predict_probability(transaction, rule_signal=1.0)


def test_legacy_artifact_is_rejected_until_retrained(tmp_path) -> None:
    artifact = tmp_path / "legacy.pkl"
    with artifact.open("wb") as handle:
        pickle.dump({"model": object(), "feature_columns": ["Time"]}, handle)
    classifier = Classifier.load(artifact)
    assert classifier.is_trained is False
    assert "retrain" in (classifier.load_error or "").lower()
