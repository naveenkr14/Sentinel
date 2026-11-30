"""Validation and reporting for the raw ULB credit-card fraud dataset."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from app.ml.features import FEATURE_COLUMNS

TARGET_COLUMN = "Class"
EXPECTED_DATASET_COLUMNS = [*FEATURE_COLUMNS, TARGET_COLUMN]
ULB_TIME_MIN = 0.0
ULB_TIME_MAX = 172792.0
DUPLICATE_POLICY = "retain_exact_duplicates_as_published; keep_duplicate_groups_atomic_across_splits"


class DatasetValidationError(ValueError):
    """Raised when a raw training frame does not satisfy the ULB dataset contract."""

    def __init__(self, message: str, report: "DatasetValidationReport") -> None:
        super().__init__(message)
        self.report = report


@dataclass(frozen=True)
class DatasetValidationReport:
    """Measured data-quality facts recorded alongside every trained model."""

    source: str
    dataset_identifier: str
    row_count: int
    column_count: int
    columns: list[str]
    column_order_valid: bool
    missing_columns: list[str]
    unexpected_columns: list[str]
    non_numeric_columns: list[str]
    missing_value_count: int
    infinite_value_count: int
    invalid_class_values: list[float]
    fraud_count: int
    legitimate_count: int
    duplicate_rows_after_first: int
    duplicate_observation_rows: int
    time_min: float | None
    time_max: float | None
    amount_min: float | None
    amount_max: float | None
    amount_negative_count: int
    duplicate_policy: str = DUPLICATE_POLICY

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _dataset_identifier(path: Path) -> str:
    try:
        return f"{path.name}:{path.stat().st_size} bytes"
    except OSError:
        return path.name


def validate_dataset_frame(frame: pd.DataFrame, *, source: str = "in-memory") -> DatasetValidationReport:
    """Validate without modifying the caller's frame or silently coercing values."""

    columns = [str(column) for column in frame.columns]
    missing_columns = [column for column in EXPECTED_DATASET_COLUMNS if column not in columns]
    unexpected_columns = [column for column in columns if column not in EXPECTED_DATASET_COLUMNS]
    column_order_valid = columns == EXPECTED_DATASET_COLUMNS

    available_numeric = [column for column in EXPECTED_DATASET_COLUMNS if column in frame.columns]
    non_numeric_columns = [
        column for column in available_numeric if not pd.api.types.is_numeric_dtype(frame[column])
    ]
    missing_value_count = int(frame[available_numeric].isna().sum().sum()) if available_numeric else 0
    infinite_value_count = 0
    numeric_values: pd.DataFrame | None = None
    if available_numeric and not non_numeric_columns:
        numeric_values = frame[available_numeric].astype("float64")
        infinite_value_count = int((~np.isfinite(numeric_values.to_numpy(copy=False))).sum())

    invalid_class_values: list[float] = []
    fraud_count = 0
    legitimate_count = 0
    if TARGET_COLUMN in frame.columns and pd.api.types.is_numeric_dtype(frame[TARGET_COLUMN]):
        class_values = frame[TARGET_COLUMN].to_numpy(dtype="float64", copy=False)
        finite_class = class_values[np.isfinite(class_values)]
        invalid_class_values = sorted({float(value) for value in finite_class if value not in (0.0, 1.0)})
        invalid_class_values += [float("nan")] if np.isnan(class_values).any() else []
        fraud_count = int((class_values == 1.0).sum())
        legitimate_count = int((class_values == 0.0).sum())

    time_min = time_max = amount_min = amount_max = None
    amount_negative_count = 0
    if "Time" in frame.columns and pd.api.types.is_numeric_dtype(frame["Time"]) and not frame["Time"].isna().all():
        time_min = float(frame["Time"].min())
        time_max = float(frame["Time"].max())
    if "Amount" in frame.columns and pd.api.types.is_numeric_dtype(frame["Amount"]) and not frame["Amount"].isna().all():
        amount_min = float(frame["Amount"].min())
        amount_max = float(frame["Amount"].max())
        amount_negative_count = int((frame["Amount"] < 0).sum())

    duplicate_rows_after_first = int(frame.duplicated(keep="first").sum())
    duplicate_observation_rows = int(frame.duplicated(keep=False).sum())
    report = DatasetValidationReport(
        source=source,
        dataset_identifier=source if source == "in-memory" else _dataset_identifier(Path(source)),
        row_count=int(len(frame)),
        column_count=int(len(columns)),
        columns=columns,
        column_order_valid=column_order_valid,
        missing_columns=missing_columns,
        unexpected_columns=unexpected_columns,
        non_numeric_columns=non_numeric_columns,
        missing_value_count=missing_value_count,
        infinite_value_count=infinite_value_count,
        invalid_class_values=invalid_class_values,
        fraud_count=fraud_count,
        legitimate_count=legitimate_count,
        duplicate_rows_after_first=duplicate_rows_after_first,
        duplicate_observation_rows=duplicate_observation_rows,
        time_min=time_min,
        time_max=time_max,
        amount_min=amount_min,
        amount_max=amount_max,
        amount_negative_count=amount_negative_count,
    )

    errors: list[str] = []
    if missing_columns:
        errors.append(f"missing required columns: {missing_columns}")
    if unexpected_columns:
        errors.append(f"unexpected columns: {unexpected_columns}")
    if not missing_columns and not unexpected_columns and not column_order_valid:
        errors.append("dataset columns are in the wrong order")
    if non_numeric_columns:
        errors.append(f"non-numeric columns: {non_numeric_columns}")
    if missing_value_count:
        errors.append(f"missing values: {missing_value_count}")
    if infinite_value_count:
        errors.append(f"infinite values: {infinite_value_count}")
    if invalid_class_values:
        errors.append(f"invalid Class values: {invalid_class_values}")
    if fraud_count == 0 or legitimate_count == 0:
        errors.append("both fraud and legitimate Class values are required")
    if time_min is None or time_max is None or time_min < ULB_TIME_MIN or time_max > ULB_TIME_MAX:
        errors.append(f"Time must remain in the ULB elapsed-seconds range [{ULB_TIME_MIN}, {ULB_TIME_MAX}]")
    if amount_min is None or amount_negative_count:
        errors.append("Amount must be numeric, finite, and non-negative")
    if errors:
        raise DatasetValidationError("dataset validation failed: " + "; ".join(errors), report)
    return report


def load_validated_dataset(path: Path) -> tuple[pd.DataFrame, DatasetValidationReport]:
    """Read the CSV exactly once, validate it, and return the unmodified frame."""

    try:
        frame = pd.read_csv(path)
    except (OSError, ValueError) as exc:
        raise DatasetValidationError(f"could not read dataset at {path}", DatasetValidationReport(
            source=str(path), dataset_identifier=str(path), row_count=0, column_count=0, columns=[],
            column_order_valid=False, missing_columns=EXPECTED_DATASET_COLUMNS, unexpected_columns=[],
            non_numeric_columns=[], missing_value_count=0, infinite_value_count=0, invalid_class_values=[],
            fraud_count=0, legitimate_count=0, duplicate_rows_after_first=0, duplicate_observation_rows=0,
            time_min=None, time_max=None, amount_min=None, amount_max=None, amount_negative_count=0,
        )) from exc
    return frame, validate_dataset_frame(frame, source=str(path))
