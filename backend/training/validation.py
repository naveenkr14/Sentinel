"""Validation and reporting for the raw ULB credit-card fraud dataset."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, replace
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd

from app.ml.features import FEATURE_COLUMNS

TARGET_COLUMN = "Class"
EXPECTED_DATASET_COLUMNS = [*FEATURE_COLUMNS, TARGET_COLUMN]
ULB_TIME_MIN = 0.0
ULB_TIME_MAX = 172792.0
DUPLICATE_POLICY = "retain all observations and labels; keep identical canonical feature vectors in one partition"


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
    dataset_sha256: str | None = None
    dataset_size_bytes: int | None = None
    duplicate_input_group_count: int = 0
    duplicate_input_observation_rows: int = 0
    duplicate_input_rows_after_first: int = 0
    conflicting_label_group_count: int = 0
    conflicting_label_observation_rows: int = 0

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
    duplicate_columns = not frame.columns.is_unique

    available_numeric = [column for column in EXPECTED_DATASET_COLUMNS if column in frame.columns]
    dtypes = frame.dtypes
    non_numeric_columns = [
        str(column) for column, dtype in dtypes.items()
        if column in available_numeric
        and not (pd.api.types.is_integer_dtype(dtype) or pd.api.types.is_float_dtype(dtype))
    ]
    missing_value_count = int(frame[available_numeric].isna().sum().sum()) if available_numeric else 0
    infinite_value_count = 0
    numeric_values: pd.DataFrame | None = None
    if available_numeric and not non_numeric_columns:
        numeric_values = frame[available_numeric].astype("float64")
        infinite_value_count = int(np.isinf(numeric_values.to_numpy(copy=False)).sum())

    invalid_class_values: list[float] = []
    fraud_count = 0
    legitimate_count = 0
    if not duplicate_columns and TARGET_COLUMN in available_numeric and TARGET_COLUMN not in non_numeric_columns:
        class_values = frame[TARGET_COLUMN].to_numpy(dtype="float64", na_value=np.nan)
        finite_class = class_values[np.isfinite(class_values)]
        invalid_class_values = sorted({float(value) for value in finite_class if value not in (0.0, 1.0)})
        fraud_count = int((class_values == 1.0).sum())
        legitimate_count = int((class_values == 0.0).sum())

    time_min = time_max = amount_min = amount_max = None
    amount_negative_count = 0
    if not duplicate_columns and numeric_values is not None:
        if "Time" in numeric_values and not numeric_values["Time"].isna().all():
            time_min, time_max = float(numeric_values["Time"].min()), float(numeric_values["Time"].max())
        if "Amount" in numeric_values and not numeric_values["Amount"].isna().all():
            amount_min, amount_max = float(numeric_values["Amount"].min()), float(numeric_values["Amount"].max())
            amount_negative_count = int((numeric_values["Amount"] < 0).sum())

    duplicates = input_observations = input_repeats = conflicts = conflict_observations = 0
    exact_repeats = exact_observations = 0
    if column_order_valid and numeric_values is not None and not missing_value_count and not infinite_value_count:
        exact_repeats = int(numeric_values.duplicated().sum())
        exact_observations = int(numeric_values.duplicated(keep=False).sum())
        repeated = numeric_values[numeric_values.duplicated(subset=FEATURE_COLUMNS, keep=False)]
        inputs = repeated[FEATURE_COLUMNS]
        distinct_inputs = inputs.drop_duplicates()
        duplicates = len(distinct_inputs)
        input_observations = len(inputs)
        input_repeats = input_observations - duplicates
        # One row per (model input, label) leaves duplicate keys only when labels disagree.
        labeled_inputs = repeated.drop_duplicates()
        conflict_keys = labeled_inputs[labeled_inputs.duplicated(subset=FEATURE_COLUMNS, keep=False)][FEATURE_COLUMNS]
        conflict_keys = conflict_keys.drop_duplicates()
        conflicts = len(conflict_keys)
        conflict_observations = len(inputs.merge(conflict_keys, on=FEATURE_COLUMNS))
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
        duplicate_rows_after_first=exact_repeats,
        duplicate_observation_rows=exact_observations,
        time_min=time_min,
        time_max=time_max,
        amount_min=amount_min,
        amount_max=amount_max,
        amount_negative_count=amount_negative_count,
        duplicate_input_group_count=duplicates,
        duplicate_input_observation_rows=input_observations,
        duplicate_input_rows_after_first=input_repeats,
        conflicting_label_group_count=conflicts,
        conflicting_label_observation_rows=conflict_observations,
    )

    errors: list[str] = []
    if frame.empty:
        errors.append("dataset is empty")
    if duplicate_columns:
        errors.append("duplicate column names")
    if missing_columns:
        errors.append(f"missing required columns: {missing_columns}")
    if unexpected_columns:
        errors.append(f"unexpected columns: {unexpected_columns}")
    if not missing_columns and not unexpected_columns and not column_order_valid:
        errors.append("dataset columns are in the wrong order")
    if non_numeric_columns:
        errors.append(f"non-numeric or unsupported numeric columns: {non_numeric_columns}")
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
    """Hash and parse the same CSV bytes, then validate the unmodified frame."""

    try:
        raw = path.read_bytes()
        size = len(raw)
        checksum = hashlib.sha256(raw).hexdigest()
        frame = pd.read_csv(BytesIO(raw), float_precision="round_trip", skip_blank_lines=False)
        if not isinstance(frame.index, pd.RangeIndex):
            raise ValueError("CSV row width does not match its header")
        del raw
    except (OSError, ValueError) as exc:
        raise DatasetValidationError(f"could not read dataset at {path}", DatasetValidationReport(
            source=str(path), dataset_identifier=str(path), row_count=0, column_count=0, columns=[],
            column_order_valid=False, missing_columns=EXPECTED_DATASET_COLUMNS, unexpected_columns=[],
            non_numeric_columns=[], missing_value_count=0, infinite_value_count=0, invalid_class_values=[],
            fraud_count=0, legitimate_count=0, duplicate_rows_after_first=0, duplicate_observation_rows=0,
            time_min=None, time_max=None, amount_min=None, amount_max=None, amount_negative_count=0,
        )) from exc
    report = validate_dataset_frame(frame, source=str(path))
    return frame, replace(report, dataset_sha256=checksum, dataset_size_bytes=size,
                          dataset_identifier=f"{path.name}:{size} bytes")
