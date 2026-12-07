"""Versioned LightGBM artifact loading and canonical inference."""

from __future__ import annotations

import hashlib
import json
import pickle
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import MODEL_METADATA_PATH, MODEL_PATH
from app.infrastructure import telemetry
from app.ml.features import FEATURE_COLUMNS, FEATURE_CONTRACT_VERSION, FeatureContractError, transform_transaction
from app.models.schemas import Transaction

ULB_FEATURE_COLUMNS = FEATURE_COLUMNS


class ModelUnavailableError(RuntimeError):
    """Raised when no compatible trained artifact is available for authoritative scoring."""


def metadata_path_for_artifact(artifact_path: Path) -> Path:
    """Resolve the sidecar metadata path for the configured or test artifact."""

    if artifact_path == MODEL_PATH:
        return MODEL_METADATA_PATH
    return artifact_path.with_suffix(".metadata.json")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class Classifier:
    """A validated model artifact used by the backend scoring path."""

    model: Any = None
    feature_columns: list[str] | None = None
    artifact_path: Path = MODEL_PATH
    model_version: str | None = None
    load_error: str | None = None
    calibrator: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_trained(self) -> bool:
        """Whether a serialized compatible trained model was loaded."""

        return self.model is not None

    @classmethod
    def load(cls, artifact_path: Path = MODEL_PATH) -> "Classifier":
        """Load only artifacts carrying a compatible contract and verified metadata."""

        metadata_path = metadata_path_for_artifact(artifact_path)
        if not artifact_path.exists():
            return cls(artifact_path=artifact_path, load_error="model artifact not found; retraining is required")
        if not metadata_path.exists():
            return cls(artifact_path=artifact_path, load_error="model metadata not found; retraining is required")
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            if not isinstance(metadata, dict):
                raise ValueError("model metadata is invalid")
            expected_hash = metadata.get("artifact_sha256")
            artifact_bytes = artifact_path.read_bytes()
            if not isinstance(expected_hash, str) or expected_hash != hashlib.sha256(artifact_bytes).hexdigest():
                raise ValueError("model artifact integrity check failed; retraining is required")
            if metadata.get("feature_contract_version") != FEATURE_CONTRACT_VERSION:
                raise ValueError("model metadata uses an incompatible feature contract; retraining is required")
            if metadata.get("feature_columns") != FEATURE_COLUMNS:
                raise ValueError("model metadata feature order is incompatible; retraining is required")
            if metadata.get("training_status") != "trained":
                raise ValueError("model metadata does not identify a real trained artifact")
            model_version = metadata.get("model_version")
            if not isinstance(model_version, str) or not model_version:
                raise ValueError("model metadata is missing model_version")
            payload = pickle.loads(artifact_bytes)
            if not isinstance(payload, dict) or "model" not in payload:
                raise ValueError("model artifact payload is invalid")
            if payload.get("feature_contract_version") != FEATURE_CONTRACT_VERSION:
                raise ValueError("model artifact uses an incompatible feature contract; retraining is required")
            if payload.get("feature_columns") != FEATURE_COLUMNS:
                raise ValueError("model artifact feature order is incompatible; retraining is required")
            if payload.get("model_version") != model_version or payload.get("training_status") != "trained":
                raise ValueError("model artifact metadata does not match the sidecar metadata")
            model = payload["model"]
            if not callable(getattr(model, "predict_proba", None)):
                raise ValueError("model artifact does not expose predict_proba")
            return cls(
                model=model,
                feature_columns=FEATURE_COLUMNS,
                artifact_path=artifact_path,
                model_version=model_version,
                calibrator=payload.get("calibrator"),
                metadata=metadata,
            )
        except (OSError, KeyError, TypeError, ValueError, pickle.PickleError, EOFError, AttributeError, ImportError) as exc:
            return cls(artifact_path=artifact_path, load_error=str(exc))

    def _feature_row(self, transaction: Transaction) -> list[float]:
        """Map a transaction through the shared canonical feature transformer."""

        if (self.feature_columns or ULB_FEATURE_COLUMNS) != FEATURE_COLUMNS:
            raise FeatureContractError("classifier feature order does not match the canonical contract")
        return transform_transaction(transaction).iloc[0].tolist()

    @telemetry.tracked("scoring", "inference")
    def predict_probability(self, transaction: Transaction, *, rule_signal: float = 0.0) -> float:
        """Return a calibrated or raw fraud probability from the validated LightGBM model."""

        if self.model is None:
            raise ModelUnavailableError(self.load_error or "model artifact is unavailable; retraining is required")
        import pandas as pd

        columns = self.feature_columns or ULB_FEATURE_COLUMNS
        feature_frame = pd.DataFrame([self._feature_row(transaction)], columns=columns)
        raw_probability = float(self.model.predict_proba(feature_frame)[0][1])
        if self.calibrator is not None:
            raw_probability = float(self.calibrator.predict_proba([[raw_probability]])[0][1])
        return max(0.0, min(1.0, raw_probability))


def save_model(
    model: Any,
    feature_columns: list[str],
    path: Path = MODEL_PATH,
    *,
    model_version: str,
    dataset: str,
    training_status: str,
    metadata: dict[str, Any] | None = None,
    calibrator: Any = None,
) -> dict[str, Any]:
    """Serialize a model and its independently verifiable metadata sidecar."""

    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "model": model,
        "calibrator": calibrator,
        "feature_columns": feature_columns,
        "feature_contract_version": FEATURE_CONTRACT_VERSION,
        "model_version": model_version,
        "dataset": dataset,
        "training_status": training_status,
    }
    with path.open("wb") as handle:
        pickle.dump(payload, handle, protocol=pickle.HIGHEST_PROTOCOL)
    sidecar = dict(metadata or {})
    sidecar.update({
        "model_version": model_version,
        "feature_contract_version": FEATURE_CONTRACT_VERSION,
        "feature_columns": feature_columns,
        "dataset": dataset,
        "training_status": training_status,
        "artifact_path": str(path),
        "artifact_sha256": _sha256(path),
    })
    metadata_path = metadata_path_for_artifact(path)
    metadata_path.write_text(json.dumps(sidecar, indent=2, sort_keys=True), encoding="utf-8")
    return sidecar
