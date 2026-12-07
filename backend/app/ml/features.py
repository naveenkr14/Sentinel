"""Canonical ULB feature transformation shared by training and inference."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from app.models.schemas import Transaction

FEATURE_CONTRACT_VERSION = "ulb-v1"
FEATURE_COLUMNS = ["Time", *[f"V{i}" for i in range(1, 29)], "Amount"]


class FeatureContractError(ValueError):
    """Raised when input cannot satisfy the model feature contract."""


def _finite_number(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise FeatureContractError(f"feature '{field}' must be numeric") from exc
    if not math.isfinite(number):
        raise FeatureContractError(f"feature '{field}' must be finite")
    return number


def canonical_time_seconds(value: Any) -> float:
    """Validate the ULB Time unit: elapsed seconds from the dataset reference."""

    seconds = _finite_number(value, "Time")
    if seconds < 0:
        raise FeatureContractError("feature 'Time' must be non-negative")
    return seconds


def _canonical_values(values: dict[str, Any]) -> list[float]:
    if "Time" not in values:
        raise FeatureContractError("missing required model feature 'Time'")
    row = [canonical_time_seconds(values["Time"])]
    for column in FEATURE_COLUMNS[1:-1]:
        if column not in values:
            raise FeatureContractError(f"missing required model feature '{column}'")
        row.append(_finite_number(values[column], column))
    if "Amount" not in values:
        raise FeatureContractError("missing required model feature 'Amount'")
    amount = _finite_number(values["Amount"], "Amount")
    if amount < 0:
        raise FeatureContractError("feature 'Amount' must be non-negative")
    row.append(amount)
    return row


def transform_transaction(transaction: Transaction) -> pd.DataFrame:
    """Create one model row with the exact canonical training column order."""

    return pd.DataFrame([transaction_features(transaction)], columns=FEATURE_COLUMNS)


def transaction_features(transaction: Transaction) -> list[float]:
    values = transaction.model_dump(mode="python")
    values["Amount"] = transaction.amount
    return _canonical_values(values)


def transform_training_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Validate and return training features using the same scalar transforms as inference."""

    missing = [column for column in FEATURE_COLUMNS if column not in frame.columns]
    if missing:
        raise FeatureContractError(f"dataset is missing required model features: {missing}")
    selected = frame.loc[:, FEATURE_COLUMNS]
    non_numeric = [column for column in FEATURE_COLUMNS if not pd.api.types.is_numeric_dtype(selected[column])]
    if non_numeric:
        raise FeatureContractError(f"model features must be numeric: {non_numeric}")
    try:
        canonical = selected.astype("float64").copy()
    except (TypeError, ValueError) as exc:
        raise FeatureContractError("model features must be convertible to float64") from exc
    values = canonical.to_numpy(dtype=np.float64, copy=False)
    if not np.isfinite(values).all():
        invalid_positions = np.argwhere(~np.isfinite(values))
        field = FEATURE_COLUMNS[int(invalid_positions[0][1])] if len(invalid_positions) else "unknown"
        raise FeatureContractError(f"feature '{field}' must be finite")
    if (canonical["Time"] < 0).any():
        raise FeatureContractError("feature 'Time' must be non-negative")
    if (canonical["Amount"] < 0).any():
        raise FeatureContractError("feature 'Amount' must be non-negative")
    return canonical
