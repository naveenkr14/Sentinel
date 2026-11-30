"""Tests for the shared training/inference feature contract."""

from datetime import datetime, timezone

import pandas as pd
import pytest

from app.ml.features import FEATURE_COLUMNS, FeatureContractError, transform_training_frame, transform_transaction
from app.models.schemas import Transaction


def make_transaction() -> Transaction:
    values = {
        "transaction_id": "txn-features",
        "merchant_id": "mrc-features",
        "amount": 42.5,
        "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "Time": 123.0,
    }
    values.update({f"V{i}": i / 10 for i in range(1, 29)})
    return Transaction.model_validate(values)


def test_training_and_inference_share_columns_order_and_units() -> None:
    transaction = make_transaction()
    inference = transform_transaction(transaction)
    training_values = transaction.model_dump(mode="python")
    training_values["Amount"] = training_values.pop("amount")
    training = transform_training_frame(pd.DataFrame([training_values]))

    assert list(inference.columns) == FEATURE_COLUMNS
    assert list(training.columns) == FEATURE_COLUMNS
    assert inference.iloc[0].tolist() == training.iloc[0].tolist()
    assert inference.iloc[0, 0] == 123.0
    assert inference.iloc[0, -1] == 42.5


def test_missing_model_features_are_rejected() -> None:
    incomplete = Transaction(
        transaction_id="txn-incomplete",
        merchant_id="mrc",
        amount=10,
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    with pytest.raises(FeatureContractError, match="Time"):
        transform_transaction(incomplete)


def test_invalid_model_features_are_rejected() -> None:
    values = make_transaction().model_dump(mode="python")
    values["Amount"] = values.pop("amount")
    values["V4"] = float("nan")
    with pytest.raises(FeatureContractError, match="V4"):
        transform_training_frame(pd.DataFrame([values]))
