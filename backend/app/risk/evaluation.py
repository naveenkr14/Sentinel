"""Shared evaluation of labeled risk probabilities and thresholds."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_recall_curve,
    precision_score,
    recall_score,
    roc_auc_score,
)

from app.config import FALSE_NEGATIVE_COST, FALSE_POSITIVE_COST
from app.risk.decision import expected_cost


def evaluate(
    y_true: pd.Series,
    probabilities: np.ndarray,
    threshold: float,
    dataset: str,
    split: str,
    *,
    decision_thresholds: dict[str, float | str] | None = None,
) -> dict[str, object]:
    """Calculate required fraud metrics for one untouched evaluation partition."""

    actual = y_true.to_numpy(dtype=int)
    scores = np.asarray(probabilities, dtype=float)
    predicted = (scores >= threshold).astype(int)
    matrix = confusion_matrix(actual, predicted, labels=[0, 1])
    true_negative, false_positive, false_negative, true_positive = matrix.ravel()
    precision_curve, recall_curve, _ = precision_recall_curve(actual, scores)
    curve_indices = np.linspace(0, len(precision_curve) - 1, min(40, len(precision_curve)), dtype=int)
    curve = [
        {"recall": round(float(recall_curve[index]), 6), "precision": round(float(precision_curve[index]), 6)}
        for index in curve_indices
    ]
    cost_candidates = [0.10, 0.30, 0.50, threshold, 0.80, 0.90]
    cost_table = []
    for candidate in sorted({round(float(value), 4) for value in cost_candidates}):
        candidate_predictions = (scores >= candidate).astype(int)
        candidate_matrix = confusion_matrix(actual, candidate_predictions, labels=[0, 1])
        cost_table.append({
            "threshold": candidate,
            "false_positive_cost": float(candidate_matrix[0, 1] * FALSE_POSITIVE_COST),
            "false_negative_cost": float(candidate_matrix[1, 0] * FALSE_NEGATIVE_COST),
            "total_cost": float(expected_cost(actual, scores, candidate)),
        })
    result: dict[str, object] = {
        "status": "demo" if dataset.startswith("local synthetic") else "trained",
        "dataset": dataset,
        "split": split,
        "threshold": round(float(threshold), 4),
        "precision": round(float(precision_score(actual, predicted, zero_division=0)), 6),
        "recall": round(float(recall_score(actual, predicted, zero_division=0)), 6),
        "f1": round(float(f1_score(actual, predicted, zero_division=0)), 6),
        "roc_auc": round(float(roc_auc_score(actual, scores)), 6) if len(np.unique(actual)) == 2 else None,
        "pr_auc": round(float(average_precision_score(actual, scores)), 6),
        "brier_score": round(float(brier_score_loss(actual, scores)), 8),
        "confusion_matrix": matrix.tolist(),
        "false_positive_rate": round(float(false_positive / max(true_negative + false_positive, 1)), 6),
        "true_positive_rate": round(float(true_positive / max(true_positive + false_negative, 1)), 6),
        "fraud_count": int((actual == 1).sum()),
        "legitimate_count": int((actual == 0).sum()),
        "cost_table": cost_table,
        "pr_curve": curve,
    }
    if decision_thresholds is not None:
        result["decision_thresholds"] = decision_thresholds
    return result
