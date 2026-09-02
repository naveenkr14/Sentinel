"""LightGBM train/load/predict helpers with an explicit demo fallback."""

from __future__ import annotations

import pickle
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import MODEL_PATH
from app.models.schemas import Transaction

ULB_FEATURE_COLUMNS = ["Time", *[f"V{i}" for i in range(1, 29)], "Amount"]


@dataclass
class Classifier:
    """A loaded model or deterministic fallback used when no artifact is present."""

    model: Any = None
    feature_columns: list[str] | None = None
    artifact_path: Path = MODEL_PATH

    @property
    def is_trained(self) -> bool:
        """Whether a serialized LightGBM model was loaded."""

        return self.model is not None

    @classmethod
    def load(cls, artifact_path: Path = MODEL_PATH) -> "Classifier":
        """Load a pickle artifact if it exists; otherwise use demo scoring."""

        if not artifact_path.exists():
            return cls(artifact_path=artifact_path)
        try:
            with artifact_path.open("rb") as handle:
                payload = pickle.load(handle)
            return cls(
                model=payload["model"],
                feature_columns=payload.get("feature_columns", ULB_FEATURE_COLUMNS),
                artifact_path=artifact_path,
            )
        except (OSError, KeyError, pickle.PickleError, EOFError):
            return cls(artifact_path=artifact_path)

    def _feature_row(self, transaction: Transaction) -> list[float]:
        """Map a transaction into the ULB feature order, preserving absent features as zero."""

        values = transaction.model_dump()
        timestamp = transaction.timestamp
        epoch_seconds = timestamp.timestamp() if isinstance(timestamp, datetime) else float(timestamp)
        row: list[float] = []
        for column in self.feature_columns or ULB_FEATURE_COLUMNS:
            if column == "Time":
                row.append(epoch_seconds)
            elif column == "Amount":
                row.append(float(transaction.amount))
            else:
                row.append(float(values.get(column, 0.0) or 0.0))
        return row

    def predict_probability(self, transaction: Transaction, *, rule_signal: float = 0.0) -> float:
        """Return a fraud probability from LightGBM or a clearly marked demo heuristic."""

        if self.model is not None:
            import pandas as pd

            columns = self.feature_columns or ULB_FEATURE_COLUMNS
            feature_frame = pd.DataFrame([self._feature_row(transaction)], columns=columns)
            probability = float(self.model.predict_proba(feature_frame)[0][1])
            return max(0.0, min(1.0, probability))

        # This fallback keeps the console usable before a local ULB artifact is trained.
        amount_signal = min(float(transaction.amount) / 500.0, 1.0)
        country_signal = 0.12 if transaction.country and transaction.merchant_country and transaction.country != transaction.merchant_country else 0.0
        probability = 0.015 + 0.34 * amount_signal + 0.42 * min(max(rule_signal, 0.0), 1.0) + country_signal
        return round(max(0.001, min(0.98, probability)), 6)


def save_model(model: Any, feature_columns: list[str], path: Path = MODEL_PATH) -> None:
    """Serialize the trained estimator and its feature contract."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        pickle.dump({"model": model, "feature_columns": feature_columns}, handle)
