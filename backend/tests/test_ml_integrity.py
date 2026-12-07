"""Regression tests for isolated chronological candidate evaluation."""

import hashlib
import json
from pathlib import Path

import lightgbm
import numpy as np
import pandas as pd
import pytest

from app.ml.features import FEATURE_COLUMNS
from app.risk.classifier import Classifier
from training import train
from training.splitting import SplitValidationError, chronological_split
from training.validation import DatasetValidationError, load_validated_dataset, validate_dataset_frame


def payment_frame(rows, fraud_times):
    frame = pd.DataFrame(0.0, index=range(rows), columns=FEATURE_COLUMNS)
    frame["Time"] = frame.index.astype(float)
    frame["Amount"] = 25.0
    frame["Class"] = frame.index.isin(fraud_times).astype(int)
    return frame


def input_keys(part):
    return set(part[FEATURE_COLUMNS].itertuples(index=False, name=None))


def test_duplicate_boundary_regression():
    frame = payment_frame(12, {2, 7, 10})
    frame = pd.concat([frame, frame.iloc[[7, 7, 7]]], ignore_index=True)
    frame = frame.sample(frac=1, random_state=11)

    splits = chronological_split(frame)
    partitions = (splits.train, splits.validation, splits.test)
    for index, earlier in enumerate(partitions):
        for later in partitions[index + 1:]:
            assert input_keys(earlier).isdisjoint(input_keys(later))
            assert earlier["Time"].max() < later["Time"].min()
    assert sum(map(len, partitions)) == len(frame)


def test_four_partitions_are_deterministic_with_large_duplicate_groups_and_ties():
    frame = payment_frame(500, {20, 270, 280, 365, 460})
    repeated = pd.concat([frame.iloc[[279] * 20], frame.iloc[[350] * 40], frame.iloc[[420] * 8]])
    tied_input = frame.iloc[[279]].assign(V1=1.0)
    frame = pd.concat([frame, repeated, tied_input])
    first = chronological_split(frame, calibration_fraction=0.20)
    shuffled = chronological_split(frame.sample(frac=1, random_state=15), calibration_fraction=0.20)
    assert first.boundaries == shuffled.boundaries
    partitions = (first.model_fit, first.calibration, first.validation, first.test)
    for part, other in zip(partitions, (shuffled.model_fit, shuffled.calibration, shuffled.validation, shuffled.test)):
        pd.testing.assert_frame_equal(part, other)
        assert set(part["Class"]) == {0, 1}
    for index, earlier in enumerate(partitions):
        for later in partitions[index + 1:]:
            assert earlier["Time"].max() < later["Time"].min()
            assert input_keys(earlier).isdisjoint(input_keys(later))
    assert sum(map(len, partitions)) == len(frame)
    assert len(first.calibration) >= 20
    for timestamp in (279, 350, 420):
        assert sum((part["Time"] == timestamp).any() for part in partitions) == 1


def test_conflicting_labels_are_reported_and_retained_together_without_rounding():
    frame = payment_frame(120, {10, 72, 90, 111})
    one = frame.iloc[[72]].assign(V1=1.0)
    conflict = one.assign(Class=0)
    almost = conflict.assign(V1=np.nextafter(1.0, 2.0))
    frame = pd.concat([frame, one, conflict, almost], ignore_index=True)
    report = validate_dataset_frame(frame)
    assert report.duplicate_input_group_count == 1
    assert report.duplicate_input_observation_rows == 2
    assert report.duplicate_input_rows_after_first == 1
    assert report.conflicting_label_group_count == 1
    assert report.conflicting_label_observation_rows == 2
    assert report.duplicate_rows_after_first == 0
    splits = chronological_split(frame, calibration_fraction=0.20)
    rows = splits.calibration[splits.calibration["Time"] == 72]
    assert rows["V1"].tolist() == [0.0, 1.0, 1.0, np.nextafter(1.0, 2.0)]
    assert rows["Class"].tolist() == [1, 0, 1, 0]


@pytest.mark.parametrize("case", ["empty", "sparse", "one_timestamp", "short_calibration"])
def test_impossible_chronology_is_diagnosed(case):
    frame = payment_frame(120, {10, 72, 90, 111})
    if case == "empty":
        frame = frame.iloc[:0]
    if case == "sparse":
        frame["Class"] = (frame["Time"] == 11).astype(int)
    if case == "one_timestamp":
        frame["Time"] = 0.0
    if case == "short_calibration":
        frame = payment_frame(13, {0, 3, 6, 9})
    with pytest.raises(SplitValidationError, match="empty dataset|cannot form 4 chronological partitions"):
        chronological_split(frame, calibration_fraction=0.20)


@pytest.mark.parametrize(("column", "value", "diagnostic"), [
    ("V1", np.nan, "missing values"),
    ("V1", np.inf, "infinite values"),
    ("V1", "invalid", "non-numeric"),
    ("Time", -1, "elapsed-seconds"),
    ("Time", 175000, "elapsed-seconds"),
    ("Amount", -1, "non-negative"),
    ("Class", 2, "invalid Class"),
])
def test_validation_rejects_invalid_values(column, value, diagnostic):
    frame = payment_frame(40, {5, 15, 25})
    if isinstance(value, str):
        frame[column] = frame[column].astype(object)
    frame.loc[0, column] = value
    with pytest.raises(DatasetValidationError, match=diagnostic) as error:
        validate_dataset_frame(frame)
    if column == "V1" and pd.isna(value):
        assert error.value.report.infinite_value_count == 0


@pytest.mark.parametrize(("change", "diagnostic"), [
    (lambda frame: frame.iloc[:0], "dataset is empty"),
    (lambda frame: frame.drop(columns="V1"), "missing required columns"),
    (lambda frame: frame.assign(row_id=frame.index), "unexpected columns"),
    (lambda frame: frame[frame.columns[::-1]], "wrong order"),
    (lambda frame: frame.assign(Class=0), "both fraud and legitimate"),
    (lambda frame: frame.assign(V1=True), "unsupported numeric"),
    (lambda frame: pd.concat([frame, frame[["V1"]]], axis=1), "duplicate column names"),
])
def test_validation_rejects_invalid_schema_or_class_coverage(change, diagnostic):
    with pytest.raises(DatasetValidationError, match=diagnostic):
        validate_dataset_frame(change(payment_frame(40, {5, 15, 25})))


def test_csv_checksum_matches_exact_bytes_and_parser_preserves_adjacent_floats(tmp_path):
    frame = payment_frame(40, {5, 15, 25})
    frame.loc[0, "V1"] = 1.0
    frame.loc[1, "V1"] = np.nextafter(1.0, 2.0)
    path = tmp_path / "fixture.csv"
    frame.to_csv(path, index=False)
    loaded, report = load_validated_dataset(path)
    assert loaded["V1"].iloc[0] < loaded["V1"].iloc[1]
    assert report.dataset_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert report.dataset_size_bytes == path.stat().st_size


class ModelSpy:
    def __init__(self, **config):
        self.config = config
        self.fitted_times = None

    def fit(self, features, labels):
        assert list(features.columns) == FEATURE_COLUMNS
        assert features.index.equals(labels.index)
        self.fitted_times = set(features["Time"])

    def predict_proba(self, features):
        assert list(features.columns) == FEATURE_COLUMNS
        assert self.fitted_times.isdisjoint(features["Time"])
        return np.tile([0.8, 0.2], (len(features), 1))


def test_candidate_fits_and_calibrates_separately_then_locks_thresholds_before_test(tmp_path, monkeypatch):
    frame = payment_frame(120, {10, 72, 90, 111})
    expected = chronological_split(frame, calibration_fraction=0.20)
    monkeypatch.setattr(lightgbm, "LGBMClassifier", ModelSpy)
    observed = []

    def calibrate(model, features, labels, raw_validation, y_validation, seed):
        assert model.fitted_times == set(expected.model_fit["Time"])
        assert list(features["Time"]) == expected.calibration["Time"].tolist()
        assert labels.tolist() == expected.calibration["Class"].tolist()
        assert y_validation.tolist() == expected.validation["Class"].tolist()
        observed.append("calibration")
        return None, raw_validation, {"used": False}

    def choose_thresholds(labels, probabilities):
        assert observed == ["calibration"]
        assert labels.index.equals(expected.validation.index)
        assert len(probabilities) == len(expected.validation)
        observed.append("thresholds")
        return {"review": 0.1, "block": 0.3}

    transform = train.transform_training_frame

    def transform_after_thresholds(part):
        if part.index.equals(expected.test.index):
            assert observed == ["calibration", "thresholds"]
            observed.append("test")
        return transform(part)

    monkeypatch.setattr(train, "_fit_calibrator", calibrate)
    monkeypatch.setattr(train, "choose_decision_thresholds", choose_thresholds)
    monkeypatch.setattr(train, "transform_training_frame", transform_after_thresholds)
    candidate = tmp_path / "candidate"
    result = train.train_and_evaluate(frame, "fixture", output_dir=candidate, seed=23, jobs=2)
    train.write_metrics(result, candidate)
    assert observed == ["calibration", "thresholds", "test"]
    artifact = Path(result["artifact_path"])
    sidecar = json.loads(artifact.with_suffix(".metadata.json").read_text())
    assert artifact.parent == candidate
    assert sidecar["artifact_sha256"] == hashlib.sha256(artifact.read_bytes()).hexdigest()
    assert sidecar["random_seed"] == 23
    assert sidecar["feature_columns"] == FEATURE_COLUMNS
    assert sidecar["feature_contract_version"] == "ulb-v1"
    assert sidecar["library_versions"]["lightgbm"]
    assert sidecar["lightgbm_config"]["n_jobs"] == 2
    assert sidecar["partition_verification"] == {
        "strict_time_order": True, "canonical_input_overlap": False, "all_rows_retained": True,
    }
    for name in ("model_fit", "calibration", "validation", "test"):
        part = getattr(expected, name)
        assert sidecar["partitions"][name] == {
            "rows": len(part), "fraud": int(part["Class"].sum()), "time_min": part["Time"].min(),
            "time_max": part["Time"].max(), "fraction_of_dataset": len(part) / len(frame),
        }
    assert Classifier.load(artifact).is_trained
    assert json.loads((candidate / "metrics.json").read_text())["test_metrics"]["brier_score"] >= 0


def test_synthetic_input_requires_isolated_outputs_and_uses_seed(tmp_path):
    frame, dataset, report = train.load_frame(tmp_path / "unused.csv", use_demo=True, seed=23)
    again, _, _ = train.load_frame(tmp_path / "unused.csv", use_demo=True, seed=23)
    pd.testing.assert_frame_equal(frame, again)
    assert report.dataset_sha256 is None
    with pytest.raises(ValueError, match="isolated output directory"):
        train.train_and_evaluate(frame, dataset, dataset_report=report)
