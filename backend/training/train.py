"""Train LightGBM with a time-based split and write measured evaluation artifacts."""

from __future__ import annotations

import argparse
import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_recall_curve,
    precision_score,
    recall_score,
)

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import (  # noqa: E402
    DATA_PATH,
    FALSE_NEGATIVE_COST,
    FALSE_POSITIVE_COST,
    METRICS_MARKDOWN_PATH,
    METRICS_PATH,
    ensure_artifact_dirs,
)
from app.risk.classifier import ULB_FEATURE_COLUMNS, save_model  # noqa: E402
from app.risk.decision import choose_cost_threshold, expected_cost  # noqa: E402


def demo_frame(rows: int = 6000) -> pd.DataFrame:
    """Generate clearly labeled local-only data for smoke testing the training pipeline."""

    rng = np.random.default_rng(7)
    frame = pd.DataFrame({"Time": np.arange(rows, dtype=float) * 2.0})
    for column in ULB_FEATURE_COLUMNS[1:-1]:
        frame[column] = rng.normal(0, 1, rows)
    frame["Amount"] = rng.exponential(65, rows).round(2)
    labels = (rng.random(rows) < 0.04).astype(int)
    fraud_indices = labels == 1
    frame.loc[fraud_indices, "V1"] += 2.8
    frame.loc[fraud_indices, "V2"] -= 2.2
    frame.loc[fraud_indices, "Amount"] += 180
    frame["Class"] = labels
    return frame


def load_frame(data_path: Path, use_demo: bool = False) -> tuple[pd.DataFrame, str]:
    """Load ULB data or opt into the labeled demo data explicitly."""

    if data_path.exists():
        return pd.read_csv(data_path), "Kaggle ULB creditcard.csv"
    if use_demo:
        return demo_frame(), "local synthetic demo data (not Kaggle metrics)"
    raise FileNotFoundError(f"Dataset not found at {data_path}; download creditcard.csv or pass --demo")


def evaluate(y_true: pd.Series, probabilities: np.ndarray, threshold: float, dataset: str, split: str) -> dict:
    """Calculate the required held-out metrics and compact chart data."""

    actual = y_true.to_numpy(dtype=int)
    predicted = (probabilities >= threshold).astype(int)
    matrix = confusion_matrix(actual, predicted, labels=[0, 1]).tolist()
    precision, recall, _ = precision_recall_curve(actual, probabilities)
    curve = [
        {"recall": round(float(recall[index]), 6), "precision": round(float(precision[index]), 6)}
        for index in np.linspace(0, len(precision) - 1, min(40, len(precision)), dtype=int)
    ]
    cost_thresholds = [0.10, 0.30, 0.50, 0.62, threshold, 0.80, 0.90]
    cost_table = []
    for candidate in sorted({round(float(value), 4) for value in cost_thresholds}):
        predictions = (probabilities >= candidate).astype(int)
        candidate_matrix = confusion_matrix(actual, predictions, labels=[0, 1])
        cost_table.append({
            "threshold": candidate,
            "false_positive_cost": float(candidate_matrix[0, 1] * FALSE_POSITIVE_COST),
            "false_negative_cost": float(candidate_matrix[1, 0] * FALSE_NEGATIVE_COST),
            "total_cost": float(expected_cost(actual, probabilities, candidate)),
        })
    return {
        "status": "demo" if dataset.startswith("local synthetic") else "trained",
        "dataset": dataset,
        "split": split,
        "threshold": round(float(threshold), 4),
        "precision": round(float(precision_score(actual, predicted, zero_division=0)), 6),
        "recall": round(float(recall_score(actual, predicted, zero_division=0)), 6),
        "f1": round(float(f1_score(actual, predicted, zero_division=0)), 6),
        "pr_auc": round(float(average_precision_score(actual, probabilities)), 6),
        "confusion_matrix": matrix,
        "cost_table": cost_table,
        "pr_curve": curve,
    }


def train_and_evaluate(frame: pd.DataFrame, dataset: str) -> dict:
    """Fit only on the earliest time block, calibrate on the next block, and test on the latest."""

    frame = frame.sort_values("Time", kind="stable").reset_index(drop=True)
    features = [column for column in ULB_FEATURE_COLUMNS if column in frame.columns]
    missing = set(ULB_FEATURE_COLUMNS) - set(features)
    if missing:
        raise ValueError(f"Dataset is missing required ULB columns: {sorted(missing)}")
    labels = frame["Class"].astype(int)
    first_cut = int(len(frame) * 0.70)
    second_cut = int(len(frame) * 0.85)
    x_train, y_train = frame.loc[: first_cut - 1, features], labels.loc[: first_cut - 1]
    x_cal, y_cal = frame.loc[first_cut : second_cut - 1, features], labels.loc[first_cut : second_cut - 1]
    x_test, y_test = frame.loc[second_cut:, features], labels.loc[second_cut:]

    from lightgbm import LGBMClassifier

    positive = max(int(y_train.sum()), 1)
    negative = max(int((y_train == 0).sum()), 1)
    model = LGBMClassifier(
        objective="binary",
        n_estimators=300,
        learning_rate=0.05,
        num_leaves=31,
        colsample_bytree=0.85,
        subsample=0.85,
        scale_pos_weight=negative / positive,
        random_state=7,
        verbosity=-1,
    )
    model.fit(x_train, y_train)
    calibration_probabilities = model.predict_proba(x_cal)[:, 1]
    threshold, _ = choose_cost_threshold(y_cal, calibration_probabilities)
    test_probabilities = model.predict_proba(x_test)[:, 1]
    save_model(model, features)
    result = evaluate(y_test, test_probabilities, threshold, dataset, "time-based 70% train / 15% calibration / 15% held-out test")
    result["cost_assumptions"] = {
        "false_negative_cost": FALSE_NEGATIVE_COST,
        "false_positive_cost": FALSE_POSITIVE_COST,
        "selection": "minimum calibration cost; metrics reported on later held-out test",
    }
    return result


def write_metrics(metrics: dict) -> None:
    """Persist JSON consumed by the API and Markdown consumed by reviewers."""

    ensure_artifact_dirs()
    METRICS_PATH.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    matrix = metrics["confusion_matrix"]
    lines = [
        "# Sentinel held-out metrics",
        "",
        f"- Dataset: **{metrics['dataset']}**",
        f"- Split: **{metrics['split']}**",
        f"- Selected threshold: **{metrics['threshold']:.4f}** (minimum calibration cost)",
        "",
        "| Precision | Recall | F1 | PR-AUC |",
        "|---:|---:|---:|---:|",
        f"| {metrics['precision']:.4f} | {metrics['recall']:.4f} | {metrics['f1']:.4f} | {metrics['pr_auc']:.4f} |",
        "",
        "## Confusion matrix",
        "",
        "Rows are actual [non-fraud, fraud]; columns are predicted [non-fraud, fraud].",
        "",
        f"`{matrix}`",
        "",
        "## Cost table",
        "",
        "| Threshold | False-positive cost | False-negative cost | Total cost |",
        "|---:|---:|---:|---:|",
    ]
    lines += [f"| {row['threshold']:.4f} | {row['false_positive_cost']:.0f} | {row['false_negative_cost']:.0f} | {row['total_cost']:.0f} |" for row in metrics["cost_table"]]
    if "cost_assumptions" in metrics:
        lines += ["", "Cost assumptions are explicit in `backend/app/config.py`: false negative = 25, false positive = 1."]
    METRICS_MARKDOWN_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    """CLI entrypoint used by the stage-gate verification command."""

    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=DATA_PATH)
    parser.add_argument("--demo", action="store_true", help="Use labeled synthetic data; never present it as Kaggle evaluation")
    args = parser.parse_args()
    frame, dataset = load_frame(args.data, args.demo)
    metrics = train_and_evaluate(frame, dataset)
    write_metrics(metrics)
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
