"""Risk scoring endpoint and a small read-only demo queue for the dashboard."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter

from app.config import DEFAULT_MODEL_THRESHOLD, METRICS_PATH
from app.models.schemas import ScoreResponse, Transaction
from app.risk.classifier import Classifier
from app.risk.decision import decide
from app.risk.explain import top_features
from app.risk.rules import evaluate_rules

router = APIRouter(tags=["risk"])
classifier = Classifier.load()
history: list[Transaction] = []


def active_threshold() -> float:
    """Read the calibrated threshold produced by training, with a safe pre-training default."""

    if METRICS_PATH.exists():
        try:
            value = json.loads(METRICS_PATH.read_text(encoding="utf-8")).get("threshold")
            if value is not None:
                return float(value)
        except (OSError, ValueError, TypeError):
            pass
    return DEFAULT_MODEL_THRESHOLD


def score_transaction(transaction: Transaction, prior: list[Transaction] | None = None) -> ScoreResponse:
    """Apply rules, model, and decision policy to one transaction."""

    rules = evaluate_rules(transaction, prior if prior is not None else history)
    rule_signal = float(rules.velocity_flag) * 0.65 + float(rules.amount_spike_flag) * 0.35
    probability = classifier.predict_probability(transaction, rule_signal=rule_signal)
    threshold = active_threshold() if classifier.is_trained else DEFAULT_MODEL_THRESHOLD
    decision, reason = decide(probability, rules, threshold)
    return ScoreResponse(
        transaction_id=transaction.transaction_id,
        merchant_id=transaction.merchant_id,
        amount=transaction.amount,
        model_probability=probability,
        threshold=threshold,
        decision=decision,
        reason=reason,
        rules=rules,
        top_features=top_features(transaction, probability, rules, classifier.model),
        human_review_required=True,
    )


@router.post("/score", response_model=ScoreResponse)
def score(transaction: Transaction) -> ScoreResponse:
    """Score a transaction; the API never auto-submits or executes a risk action."""

    result = score_transaction(transaction)
    history.append(transaction)
    del history[:-1000]
    return result


def demo_transactions() -> list[Transaction]:
    """Return stable sample transactions for a first-run console experience."""

    base = datetime(2026, 9, 2, 10, 0, tzinfo=timezone.utc)
    return [
        Transaction(transaction_id="txn_8F2A", merchant_id="mrc_northstar", amount=42.80, timestamp=base - timedelta(minutes=3), currency="USD", country="US", merchant_country="US", is_disputed=False),
        Transaction(transaction_id="txn_51C9", merchant_id="mrc_northstar", amount=1840.00, timestamp=base - timedelta(minutes=2), currency="USD", country="NG", merchant_country="US", is_disputed=True, V1=2.8, V2=-2.2),
        Transaction(transaction_id="txn_2D17", merchant_id="mrc_helios", amount=318.40, timestamp=base - timedelta(minutes=1), currency="USD", country="US", merchant_country="US", is_disputed=False, V1=1.1, V2=-0.8),
        Transaction(transaction_id="txn_A930", merchant_id="mrc_helios", amount=76.25, timestamp=base, currency="USD", country="US", merchant_country="US", is_disputed=True),
    ]


@router.get("/transactions")
def transactions() -> list[ScoreResponse]:
    """Return scored demo rows for the dashboard when no transaction store is configured."""

    rows = demo_transactions()
    prior: list[Transaction] = []
    results: list[ScoreResponse] = []
    for item in rows:
        results.append(score_transaction(item, prior))
        prior.append(item)
    return results
