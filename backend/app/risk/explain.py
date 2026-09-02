"""Optional SHAP adapter with deterministic explanations as the safe default."""

from __future__ import annotations

from app.models.schemas import FeatureContribution, RuleResult, Transaction
from app.risk.decision import explain_decision


def top_features(transaction: Transaction, probability: float, rules: RuleResult, model=None) -> list[FeatureContribution]:
    """Return concise analyst explanations without exposing opaque model internals."""

    # SHAP can be added for a trained artifact; rule explanations remain available in all modes.
    return explain_decision(probability, rules)
