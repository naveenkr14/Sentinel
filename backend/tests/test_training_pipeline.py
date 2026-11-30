"""Deterministic tests for Phase B validation, splitting, thresholds, and artifacts."""

from pathlib import Path

import pandas as pd
import pytest

from app.ml.features import FEATURE_COLUMNS
from app.risk.classifier import Classifier, save_model
from app.risk.decision import choose_decision_thresholds
from training.splitting import chronological_split
from training.validation import DatasetValidationError, validate_dataset_frame


class TinyModel:
    def predict_proba(self, frame):
        return [[0.8, 0.2] for _ in range(len(frame))]


def valid_frame(rows: int = 30) -> pd.DataFrame:
    frame = pd.DataFrame({"Time": [float(index) for index in range(rows)]})
    for column in FEATURE_COLUMNS[1:-1]:
        frame[column] = 0.0
    frame["Amount"] = 10.0
    frame["Class"] = [1 if index in {2, 12, 22, 28} else 0 for index in range(rows)]
    return frame[[*FEATURE_COLUMNS, "Class"]]


def test_dataset_validation_reports_quality_and_rejects_invalid_class() -> None:
    frame = valid_frame()
    frame.loc[0, "Class"] = 2
    with pytest.raises(DatasetValidationError, match="invalid Class") as error:
        validate_dataset_frame(frame, source="fixture")
    assert error.value.report.duplicate_rows_after_first == 0


def test_chronological_split_is_deterministic_and_keeps_duplicate_groups_together() -> None:
    frame = valid_frame()
    frame = pd.concat([frame, frame.iloc[[5]]], ignore_index=True)
    first = chronological_split(frame)
    second = chronological_split(frame)
    assert first.boundaries == second.boundaries
    assert [len(part) for part in (first.train, first.validation, first.test)] == [
        len(part) for part in (second.train, second.validation, second.test)
    ]
    duplicate_key = tuple(frame.iloc[5][[*FEATURE_COLUMNS, "Class"]])
    locations = []
    for name, part in (("train", first.train), ("validation", first.validation), ("test", first.test)):
        if any(tuple(row) == duplicate_key for row in part[[*FEATURE_COLUMNS, "Class"]].itertuples(index=False, name=None)):
            locations.append(name)
    assert len(locations) == 1
    assert all(int(part["Class"].sum()) > 0 for part in (first.train, first.validation, first.test))


def test_threshold_selection_is_ordered_and_deterministic() -> None:
    thresholds = choose_decision_thresholds(
        [0, 0, 0, 1, 1, 1],
        [0.01, 0.04, 0.20, 0.50, 0.70, 0.90],
        target_review_recall=0.66,
    )
    assert thresholds == choose_decision_thresholds(
        [0, 0, 0, 1, 1, 1],
        [0.01, 0.04, 0.20, 0.50, 0.70, 0.90],
        target_review_recall=0.66,
    )
    assert thresholds["review"] < thresholds["block"]


def test_model_artifact_requires_and_loads_sidecar_metadata(tmp_path: Path) -> None:
    artifact = tmp_path / "sentinel-test.pkl"
    metadata = save_model(
        TinyModel(),
        FEATURE_COLUMNS,
        artifact,
        model_version="sentinel-test-v1",
        dataset="fixture",
        training_status="trained",
        metadata={"test_metrics": {"pr_auc": 0.5}},
    )
    classifier = Classifier.load(artifact)
    assert classifier.is_trained is True
    assert classifier.model_version == "sentinel-test-v1"
    assert metadata["artifact_sha256"]
