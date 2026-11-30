"""Cost-sensitive decision layer for analyst-facing ALLOW, REVIEW, and BLOCK states."""

from __future__ import annotations

from typing import Iterable

import numpy as np
from sklearn.metrics import confusion_matrix

from app.config import (
    DEFAULT_MODEL_THRESHOLD,
    FALSE_NEGATIVE_COST,
    FALSE_POSITIVE_COST,
    MODEL_REVIEW_THRESHOLD,
    REVIEW_TARGET_RECALL,
    THRESHOLD_MAX,
    THRESHOLD_GRID_SIZE,
    THRESHOLD_MIN,
)
from app.models.schemas import FeatureContribution, RiskDecision, RuleResult


def expected_cost(y_true: Iterable[int], probabilities: Iterable[float], threshold: float) -> float:
    """Calculate false-negative plus false-positive cost at one threshold."""

    actual = np.asarray(list(y_true), dtype=int)
    predicted = (np.asarray(list(probabilities), dtype=float) >= threshold).astype(int)
    matrix = confusion_matrix(actual, predicted, labels=[0, 1])
    false_positive = int(matrix[0, 1])
    false_negative = int(matrix[1, 0])
    return FALSE_NEGATIVE_COST * false_negative + FALSE_POSITIVE_COST * false_positive


def choose_cost_threshold(y_true: Iterable[int], probabilities: Iterable[float]) -> tuple[float, float]:
    """Choose the threshold minimizing the explicitly configured fraud-review cost."""

    actual = list(y_true)
    scores = list(probabilities)
    candidates = np.linspace(THRESHOLD_MIN, THRESHOLD_MAX, THRESHOLD_GRID_SIZE)
    costs = [(float(threshold), expected_cost(actual, scores, float(threshold))) for threshold in candidates]
    threshold, cost = min(costs, key=lambda item: (item[1], -item[0]))
    return round(threshold, 4), float(cost)


def choose_decision_thresholds(
    y_true: Iterable[int],
    probabilities: Iterable[float],
    *,
    target_review_recall: float = REVIEW_TARGET_RECALL,
) -> dict[str, float | str]:
    """Select measured review and block thresholds without touching the test set.

    REVIEW is the highest threshold that still reaches the configured recall target.
    BLOCK minimizes the configured false-negative/false-positive cost among thresholds
    strictly above REVIEW, keeping the three decision states ordered.
    """

    if not 0.0 < target_review_recall <= 1.0:
        raise ValueError("target_review_recall must be in (0, 1]")
    actual = np.asarray(list(y_true), dtype=int)
    scores = np.asarray(list(probabilities), dtype=float)
    candidates = np.linspace(THRESHOLD_MIN, THRESHOLD_MAX, THRESHOLD_GRID_SIZE)
    review_candidates: list[float] = []
    for candidate in candidates:
        predicted = scores >= candidate
        positives = int(actual.sum())
        recall = float(((predicted == 1) & (actual == 1)).sum()) / positives if positives else 0.0
        if recall >= target_review_recall:
            review_candidates.append(float(candidate))
    review_threshold = max(review_candidates) if review_candidates else THRESHOLD_MIN
    block_candidates = [float(candidate) for candidate in candidates if candidate > review_threshold]
    if not block_candidates:
        block_candidates = [float(candidates[-1])]
    block_threshold, block_cost = min(
        ((candidate, expected_cost(actual, scores, candidate)) for candidate in block_candidates),
        key=lambda item: (item[1], -item[0]),
    )
    return {
        "review": round(float(review_threshold), 4),
        "block": round(float(block_threshold), 4),
        "review_target_recall": round(float(target_review_recall), 4),
        "block_validation_cost": float(block_cost),
    }


def decide(
    probability: float,
    rules: RuleResult,
    threshold: float | None = None,
    review_threshold: float | None = None,
) -> tuple[RiskDecision, str]:
    """Combine model probability and deterministic flags into an auditable decision."""

    selected_threshold = DEFAULT_MODEL_THRESHOLD if threshold is None else threshold
    selected_review_threshold = MODEL_REVIEW_THRESHOLD if review_threshold is None else review_threshold
    if probability >= selected_threshold:
        return "BLOCK", f"model probability {probability:.2f} exceeds block threshold {selected_threshold:.2f}"
    if rules.flags:
        return "REVIEW", "deterministic signal: " + "; ".join(rules.flags)
    if probability >= selected_review_threshold:
        return "REVIEW", f"model probability {probability:.2f} exceeds review threshold {selected_review_threshold:.2f}"
    return "ALLOW", f"model probability {probability:.2f} is below review threshold {selected_review_threshold:.2f}"


def explain_decision(probability: float, rules: RuleResult) -> list[FeatureContribution]:
    """Produce stable explanations for API clients when SHAP is unavailable at request time."""

    contributions: list[FeatureContribution] = []
    if rules.velocity_flag:
        contributions.append(FeatureContribution(feature="merchant_velocity", value=rules.velocity_count, direction="signal", explanation="Burst activity for this merchant in the configured time window."))
    if rules.amount_spike_flag:
        contributions.append(FeatureContribution(feature="merchant_amount_z_score", value=rules.amount_z_score, direction="increases_risk", explanation="Amount is materially above this merchant's observed history."))
    contributions.append(FeatureContribution(feature="model_probability", value=round(probability, 4), direction="increases_risk" if probability >= MODEL_REVIEW_THRESHOLD else "decreases_risk", explanation="Fraud probability from the LightGBM artifact or demo fallback."))
    return contributions[:3]
