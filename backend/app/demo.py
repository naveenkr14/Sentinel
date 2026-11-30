"""Fictional payment cases for the isolated local preview."""

from datetime import UTC, datetime, timedelta
from functools import cache

import numpy as np
import pandas as pd

from app.evidence.templates import fallback_packet
from app.models import db
from app.models.schemas import MetricsResponse, ScoreResponse, Transaction, transaction_dict
from app.risk.decision import decide, explain_decision
from app.risk.evaluation import evaluate
from app.risk.rules import evaluate_rules

MODEL_NAME = "Scenario baseline"
REVIEW_THRESHOLD = 0.35
BLOCK_THRESHOLD = 0.72
THRESHOLDS = {"review": REVIEW_THRESHOLD, "block": BLOCK_THRESHOLD}
MERCHANTS = {
    "market": ("Cedar Market", "5411"),
    "transit": ("Harbor Transit", "4111"),
    "audio": ("Northline Audio", "5732"),
    "travel": ("Juniper Travel", "4722"),
    "games": ("Lantern Games", "5816"),
}

# Minutes after opening, merchant, amount, scenario score, known fraud, disputed.
# Routine spending establishes context before the later bursts and high-value cases.
CASES = (
    (0, "market", 42.80, .06, 0, False), (9, "transit", 12.50, .04, 0, False),
    (18, "audio", 129.00, .09, 0, False), (27, "travel", 228.00, .18, 0, False),
    (35, "games", 9.99, .12, 0, False), (52, "market", 64.20, .08, 0, False),
    (65, "audio", 149.00, .15, 0, False), (79, "transit", 25.00, .07, 0, False),
    (92, "travel", 314.00, .21, 0, False), (103, "games", 14.99, .17, 0, False),
    (121, "market", 32.60, .10, 0, False), (134, "audio", 159.00, .14, 0, False),
    (165, "travel", 616.00, .54, 0, True), (176, "transit", 18.75, .12, 0, False),
    (198, "games", 8.99, .19, 0, False), (199, "games", 9.99, .24, 0, False),
    (200, "games", 12.99, .27, 0, False), (201, "games", 11.99, .32, 1, False),
    (202, "games", 15.99, .33, 1, False), (203, "games", 19.99, .62, 1, True),
    (242, "market", 117.40, .29, 0, False), (258, "travel", 1_180.00, .83, 1, True),
    (274, "audio", 748.00, .77, 0, False), (298, "transit", 15.00, .05, 0, False),
    (317, "market", 78.90, .16, 0, False), (344, "audio", 1_329.00, .94, 1, True),
    (361, "travel", 488.00, .41, 0, False), (378, "transit", 22.50, .09, 0, False),
)


def score(transaction: Transaction, history: list[Transaction], probability: float | None = None) -> ScoreResponse:
    rules = evaluate_rules(transaction, [prior for prior in history if prior.timestamp <= transaction.timestamp])
    if probability is None:
        cross_border = bool(transaction.country and transaction.merchant_country and transaction.country != transaction.merchant_country)
        probability = min(0.98, 0.06 + 0.42 * cross_border + 0.30 * rules.amount_spike_flag + 0.22 * rules.velocity_flag)
    probability = round(probability, 4)
    decision, reason = decide(probability, rules, BLOCK_THRESHOLD, REVIEW_THRESHOLD)
    factors = explain_decision(probability, rules)
    factors[-1].explanation = "Score from the synthetic scenario baseline."
    return ScoreResponse(
        **transaction.model_dump(include={"transaction_id", "merchant_id", "amount", "timestamp", "currency", "is_disputed"}),
        model_probability=probability, risk_score=round(probability * 100, 2), threshold=BLOCK_THRESHOLD,
        review_threshold=REVIEW_THRESHOLD, model_version=MODEL_NAME, decision=decision,
        reason=reason.replace("model probability", "scenario probability"), rules=rules, top_features=factors,
    )


def seed() -> None:
    start = datetime(2026, 11, 30, 9, tzinfo=UTC)
    history: list[Transaction] = []
    for index, (minute, merchant_key, amount, probability, fraud, disputed) in enumerate(CASES, 1):
        merchant, category = MERCHANTS[merchant_key]
        transaction = Transaction(
            transaction_id=f"DEMO-{index:03}", merchant_id=merchant, amount=amount,
            timestamp=start + timedelta(minutes=minute), country="CA" if fraud else "US",
            merchant_country="US", mcc=category, is_disputed=disputed,
            customer_id=f"Demo customer {index:03}", device_id=f"Demo device {index:03}",
        )
        record = db.get_transaction(transaction.transaction_id)
        if record is None:
            record = db.save_transaction(transaction, score(transaction, history, probability))
        history.append(record.transaction)
        if disputed and not record.evidence_reference:
            packet = fallback_packet(transaction_dict(record.transaction)).model_copy(update={
                "disposition": "disputed_transaction", "decision": record.score.decision,
                "risk_score": record.score.risk_score, "model_probability": record.score.model_probability,
                "rule_results": record.score.rules, "model_factors": record.score.top_features,
                "model_version": MODEL_NAME,
            })
            db.save_evidence(packet)
            db.link_evidence(transaction.transaction_id, packet.case_id)


@cache
def metrics() -> MetricsResponse:
    labels = pd.Series([case[4] for case in CASES])
    scores = np.array([case[3] for case in CASES])
    result = evaluate(labels, scores, BLOCK_THRESHOLD, "local synthetic payment scenarios", "Fixed, labeled scenarios", decision_thresholds=THRESHOLDS)
    return MetricsResponse.model_validate({**result, "model_version": MODEL_NAME, "dataset_row_count": len(CASES)})
