"""Create a constant-probability model fixture only in an artifact-free CI checkout."""

import os
from pathlib import Path

import pandas as pd
from sklearn.dummy import DummyClassifier

from app.ml.features import FEATURE_COLUMNS
from app.risk.classifier import save_model


def main():
    if os.getenv("CI") != "true":
        raise SystemExit("This fixture builder is restricted to disposable CI workspaces")
    path = Path(__file__).resolve().parents[1] / "artifacts" / "sentinel-lgbm-ulb-v2.pkl"
    sidecar = path.with_suffix(".metadata.json")
    if path.exists() or sidecar.exists():
        raise SystemExit("Refusing to overwrite an existing artifact or sidecar")
    features = pd.DataFrame([[0.] * len(FEATURE_COLUMNS), [1.] * len(FEATURE_COLUMNS)], columns=FEATURE_COLUMNS)
    model = DummyClassifier(strategy="prior").fit(features, [0, 1])
    save_model(model, FEATURE_COLUMNS, path, model_version="sentinel-lgbm-ulb-v2",
               dataset="Fictional CI-only fixture", training_status="trained")


if __name__ == "__main__":
    main()
