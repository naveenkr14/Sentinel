"""Leakage-aware, reproducible chronological dataset splitting."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from app.ml.features import FEATURE_COLUMNS, transform_training_frame
from training.validation import TARGET_COLUMN


class SplitValidationError(ValueError):
    """Raised when a split cannot support fraud evaluation."""


@dataclass(frozen=True)
class DatasetSplits:
    train: pd.DataFrame
    validation: pd.DataFrame
    test: pd.DataFrame
    strategy: str
    boundaries: dict[str, int]

    @property
    def model_fit(self) -> pd.DataFrame:
        return self.train.iloc[:self.boundaries["model_fit_end"]]

    @property
    def calibration(self) -> pd.DataFrame:
        return self.train.iloc[self.boundaries["model_fit_end"]:]


def _choose_cuts(
    ordered: pd.DataFrame, targets: tuple[float, ...], minimums: tuple[int, ...],
) -> list[int]:
    """Choose each nearest cut while leaving a feasible suffix for the later cuts."""

    times = ordered["Time"].to_numpy()
    rows = np.r_[0, np.flatnonzero(times[:-1] != times[1:]) + 1, len(times)]
    fraud_prefix = np.r_[0, ordered[TARGET_COLUMN].to_numpy(dtype=int).cumsum()][rows]
    legitimate_prefix = rows - fraud_prefix
    # Working backwards finds the latest start for every feasible suffix.
    latest = len(rows) - 1
    caps = []
    for minimum in reversed(minimums[1:]):
        starts = np.flatnonzero(
            (rows[latest] - rows[:latest] >= minimum)
            & (fraud_prefix[:latest] < fraud_prefix[latest])
            & (legitimate_prefix[:latest] < legitimate_prefix[latest])
        )
        if not starts.size:
            break
        latest = int(starts[-1])
        caps.append(latest)
    if len(caps) != len(targets) or fraud_prefix[latest] == 0 or legitimate_prefix[latest] == 0:
        raise SplitValidationError(
            f"cannot form {len(minimums)} chronological partitions with both classes, "
            f"minimum rows {minimums}, and intact timestamps "
            f"(rows={len(times)}, fraud={fraud_prefix[-1]}, distinct timestamps={len(rows) - 1})"
        )

    cuts = []
    start = 0
    for target, cap, minimum in zip(targets, reversed(caps), minimums):
        ends = np.flatnonzero(
            (rows[:cap + 1] - rows[start] >= minimum)
            & (fraud_prefix[:cap + 1] > fraud_prefix[start])
            & (legitimate_prefix[:cap + 1] > legitimate_prefix[start])
        )
        # Ascending candidates break equal-distance ties in favor of the earlier cut.
        start = int(ends[np.abs(rows[ends] - len(times) * target).argmin()])
        cuts.append(int(rows[start]))
    return cuts


def chronological_split(
    frame: pd.DataFrame,
    *,
    train_fraction: float = 0.70,
    validation_fraction: float = 0.15,
    calibration_fraction: float | None = None,
) -> DatasetSplits:
    """Split on strict time boundaries, optionally reserving an independent calibration tail."""

    if not 0.0 < train_fraction < 1.0 or not 0.0 < validation_fraction < 1.0:
        raise ValueError("split fractions must be between zero and one")
    if train_fraction + validation_fraction >= 1.0:
        raise ValueError("train and validation fractions must leave a test partition")
    if calibration_fraction is not None and not 0.0 < calibration_fraction < 1.0:
        raise ValueError("calibration fraction must be between zero and one")
    if frame.empty:
        raise SplitValidationError("cannot partition an empty dataset")
    labels = frame[TARGET_COLUMN]
    if not labels.isin([0, 1]).all():
        raise SplitValidationError("chronological splitting requires binary Class labels")
    canonical = transform_training_frame(frame).reset_index(drop=True)
    canonical[TARGET_COLUMN] = labels.to_numpy()
    order = canonical.sort_values([*FEATURE_COLUMNS, TARGET_COLUMN]).index.to_numpy()
    # Time is itself a model input. Keeping every canonical timestamp intact also
    # keeps exact feature vectors together, regardless of their labels.
    ordered = canonical.iloc[order].reset_index(drop=True)
    targets = (train_fraction, train_fraction + validation_fraction)
    if calibration_fraction is None:
        train_end, validation_end = _choose_cuts(ordered, targets, (2, 2, 2))
        boundaries = {"train_end": train_end, "validation_end": validation_end}
    else:
        fit_target = train_fraction * (1.0 - calibration_fraction)
        fit_end, train_end, validation_end = _choose_cuts(ordered, (fit_target, *targets), (2, 20, 2, 2))
        boundaries = {"model_fit_end": fit_end, "train_end": train_end, "validation_end": validation_end}
    return DatasetSplits(
        train=ordered.iloc[:train_end],
        validation=ordered.iloc[train_end:validation_end],
        test=ordered.iloc[validation_end:],
        strategy="strict chronological partitions; complete timestamps and canonical duplicate groups stay together",
        boundaries=boundaries,
    )
