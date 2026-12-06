"""A startup snapshot of the verified classifier and its scoring configuration."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from app.config import DEFAULT_MODEL_THRESHOLD, METRICS_PATH, MODEL_PATH, MODEL_REVIEW_THRESHOLD
from app.models.schemas import MetricsResponse, ModelMetadataResponse
from app.risk.classifier import Classifier

logger = logging.getLogger("sentinel.risk")


@dataclass(frozen=True)
class ThresholdPair:
    review: float
    block: float


def _probability(value: object) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if isfinite(parsed) and 0 <= parsed <= 1 else None


def _mapping(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _selected_pair(thresholds: dict) -> ThresholdPair | None:
    raw_review, raw_block = thresholds.get("review"), thresholds.get("block")
    if any(type(value) not in (float, int) for value in (raw_review, raw_block)):
        return None
    review, block = _probability(raw_review), _probability(raw_block)
    if review is None or block is None or review >= block:
        return None
    return ThresholdPair(review, block)


@dataclass(frozen=True)
class RuntimeModel:
    classifier: Classifier
    effective: ThresholdPair
    selected: ThresholdPair | None
    metadata: ModelMetadataResponse
    report: MetricsResponse
    issues: tuple[str, ...]

    @classmethod
    def load(cls, artifact_path: Path = MODEL_PATH, metrics_path: Path = METRICS_PATH) -> RuntimeModel:
        classifier = Classifier.load(artifact_path)
        try:
            payload = _mapping(json.loads(metrics_path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            payload = {}
        snapshot = cls.from_sources(classifier, payload)
        if classifier.is_trained and snapshot.issues:
            logger.warning("Runtime model configuration requires review. %s", ". ".join(snapshot.issues))
        return snapshot

    @classmethod
    def from_sources(cls, classifier: Classifier, payload: dict) -> RuntimeModel:
        """Preserve legacy threshold precedence while detecting mismatched releases."""

        report_thresholds = _mapping(payload.get("decision_thresholds"))
        raw_review = report_thresholds.get("review")
        raw_block = report_thresholds.get("block", payload.get("threshold"))
        review, block = _probability(raw_review), _probability(raw_block)
        effective = ThresholdPair(
            MODEL_REVIEW_THRESHOLD if review is None else review,
            DEFAULT_MODEL_THRESHOLD if block is None else block,
        )
        sidecar = classifier.metadata
        sidecar_thresholds = _mapping(sidecar.get("decision_thresholds"))
        selected = _selected_pair(sidecar_thresholds)
        issues = []
        if selected is None:
            issues.append("model sidecar thresholds missing or invalid")
        if review is None or block is None:
            issues.append("metrics thresholds missing or invalid, legacy defaults applied")
        if isinstance(raw_review, bool) or isinstance(raw_block, bool):
            issues.append("metrics thresholds contain legacy boolean inputs")
        if effective.review >= effective.block:
            issues.append("effective review/block ordering is invalid")
        if selected is not None and effective != selected:
            issues.append("legacy metrics/default override differs from model-selected thresholds")
        report_block = _probability(payload.get("threshold"))
        if report_block is not None and block is not None and report_block != block:
            issues.append("metrics block cutoff differs from the report evaluation threshold")
        if payload:
            identities = {
                "model_version": classifier.model_version,
                "feature_contract_version": sidecar.get("feature_contract_version"),
                "artifact_sha256": sidecar.get("artifact_sha256"),
            }
            for key, actual in identities.items():
                if actual is not None and payload.get(key) != actual:
                    issues.append(f"metrics {key} does not match the verified artifact")

        try:
            report = MetricsResponse.model_validate(payload)
        except ValueError:
            report = MetricsResponse(
                status="not_trained", dataset="ULB creditcard.csv",
                split="chronological 70/15/15; exact duplicate groups kept atomic",
            )
        metadata = ModelMetadataResponse(status="unavailable")
        if classifier.is_trained:
            test_metrics = _mapping(sidecar.get("test_metrics"))
            metadata = ModelMetadataResponse(
                status="trained",
                model_version=classifier.model_version,
                feature_contract_version=sidecar.get("feature_contract_version"),
                training_timestamp=sidecar.get("training_timestamp"),
                decision_thresholds={
                    key: float(value) for key, value in sidecar_thresholds.items() if type(value) in (int, float)
                },
                evaluation_summary={
                    key: test_metrics[key]
                    for key in ("roc_auc", "pr_auc", "precision", "recall", "f1", "confusion_matrix")
                    if key in test_metrics
                },
            )
        return cls(classifier, effective, selected, metadata, report, tuple(issues))
