"""Leakage-aware, reproducible chronological dataset splitting."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from app.ml.features import FEATURE_COLUMNS


class SplitValidationError(ValueError):
    """Raised when a split cannot support fraud evaluation."""


@dataclass(frozen=True)
class DatasetSplits:
    train: pd.DataFrame
    validation: pd.DataFrame
    test: pd.DataFrame
    strategy: str
    boundaries: dict[str, int]


def chronological_split(
    frame: pd.DataFrame,
    *,
    train_fraction: float = 0.70,
    validation_fraction: float = 0.15,
) -> DatasetSplits:
    """Split by event time and keep exact duplicate groups in one partition.

    This preserves future holdout semantics. Exact duplicate observations are retained,
    but a group is never divided between train, validation, and test.
    """

    if not 0.0 < train_fraction < 1.0 or not 0.0 < validation_fraction < 1.0:
        raise ValueError("split fractions must be between zero and one")
    if train_fraction + validation_fraction >= 1.0:
        raise ValueError("train and validation fractions must leave a test partition")
    ordered = frame.sort_values("Time", kind="stable").reset_index(drop=True)
    group_columns = [*FEATURE_COLUMNS, "Class"]
    changed = ordered[group_columns].ne(ordered[group_columns].shift()).any(axis=1)
    group_ids = changed.cumsum().to_numpy(dtype=np.int64) - 1
    group_sizes = np.bincount(group_ids)
    group_ends = np.cumsum(group_sizes)
    train_target = int(round(len(ordered) * train_fraction))
    validation_target = int(round(len(ordered) * (train_fraction + validation_fraction)))
    train_end = int(np.searchsorted(group_ends, train_target, side="left") + 1)
    validation_end = int(np.searchsorted(group_ends, validation_target, side="left") + 1)
    if not 0 < train_end < validation_end < len(ordered):
        raise SplitValidationError("chronological split produced an empty partition")

    train = ordered.iloc[:train_end].copy()
    validation = ordered.iloc[train_end:validation_end].copy()
    test = ordered.iloc[validation_end:].copy()
    fraud_counts = [int(part["Class"].sum()) for part in (train, validation, test)]
    if any(count == 0 for count in fraud_counts):
        raise SplitValidationError(f"every split must contain fraud examples; observed counts={fraud_counts}")
    return DatasetSplits(
        train=train,
        validation=validation,
        test=test,
        strategy="chronological 70% train / 15% validation / 15% held-out test; exact duplicate groups kept atomic",
        boundaries={"train_end": train_end, "validation_end": validation_end},
    )
