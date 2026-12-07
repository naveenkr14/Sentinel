"""Authoritative transaction scoring and persisted analyst-queue endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException

from app import demo
from app.config import DEMO_DATA
from app.infrastructure import telemetry
from app.storage import DatabaseError, get_transaction, list_merchant_history, list_transactions, save_transaction
from app.models.schemas import ScoreResponse, StoredTransaction, Transaction
from app.ml.features import FeatureContractError
from app.risk.classifier import Classifier, ModelUnavailableError
from app.risk.decision import decide
from app.risk.explain import top_features
from app.risk.rules import evaluate_rules
from app.risk.runtime import RuntimeModel
from app.security.csrf import require_csrf
from app.security.dependencies import require_permission
from app.security.policy import TRANSACTIONS_READ, TRANSACTIONS_SCORE

router = APIRouter(tags=["risk"])
score_access = [Depends(require_permission(TRANSACTIONS_SCORE)), Depends(require_csrf)]
read_access = [Depends(require_permission(TRANSACTIONS_READ))]
runtime_model = RuntimeModel.from_sources(Classifier(), {}) if DEMO_DATA else RuntimeModel.load()
logger = logging.getLogger("sentinel.risk")


def score_transaction(transaction: Transaction, prior: list[Transaction] | None = None) -> ScoreResponse:
    """Apply rules, model, and decision policy to one transaction."""

    release = runtime_model
    classifier = release.classifier
    if not classifier.is_trained:
        raise ModelUnavailableError(classifier.load_error or "model artifact is unavailable; retraining is required")
    rules = evaluate_rules(transaction, prior if prior is not None else list_merchant_history(transaction.merchant_id))
    rule_signal = float(rules.velocity_flag) * 0.65 + float(rules.amount_spike_flag) * 0.35
    probability = classifier.predict_probability(transaction, rule_signal=rule_signal)
    thresholds = release.effective
    decision, reason = decide(probability, rules, thresholds.block, thresholds.review)
    telemetry.count("scoring", decision.lower())
    return ScoreResponse(
        transaction_id=transaction.transaction_id,
        merchant_id=transaction.merchant_id,
        amount=transaction.amount,
        timestamp=transaction.timestamp,
        currency=transaction.currency,
        is_disputed=transaction.is_disputed,
        model_probability=probability,
        risk_score=round(probability * 100, 4),
        threshold=thresholds.block,
        review_threshold=thresholds.review,
        model_version=classifier.model_version,
        decision=decision,
        reason=reason,
        rules=rules,
        top_features=top_features(transaction, probability, rules, classifier.model),
        human_review_required=True,
    )


def matching_score(transaction: Transaction, stored: StoredTransaction) -> ScoreResponse:
    if stored.transaction.model_dump(mode="json") != transaction.model_dump(mode="json"):
        raise HTTPException(status_code=409, detail="transaction_id already exists with different data")
    return stored.score


@telemetry.tracked("scoring", "score")
def score_candidate(transaction: Transaction) -> tuple[ScoreResponse, bool]:
    """Reuse the existing merchant history, inference and policy before any write."""
    existing = get_transaction(transaction.transaction_id)
    if existing is not None:
        return matching_score(transaction, existing), True
    prior = list_merchant_history(transaction.merchant_id)
    result = demo.score(transaction, prior) if DEMO_DATA else score_transaction(transaction, prior)
    return result, False


@router.post("/score", response_model=ScoreResponse, dependencies=score_access)
@router.post("/transactions/score", response_model=ScoreResponse, dependencies=score_access)
def score(transaction: Transaction) -> ScoreResponse:
    """Score and persist a transaction; the API never executes a risk action."""

    try:
        result, exists = score_candidate(transaction)
        if exists:
            return result
        stored = save_transaction(transaction, result)
        result = matching_score(transaction, stored)
        logger.info(
            "transaction_scored decision=%s model_version=%s",
            result.decision,
            result.model_version or "unversioned",
        )
        return result
    except ModelUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except FeatureContractError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/transactions", response_model=list[ScoreResponse], dependencies=read_access)
def transactions() -> list[ScoreResponse]:
    """Return persisted scored transactions for the analyst queue."""

    try:
        return [record.score for record in list_transactions()]
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/transactions/{transaction_id}", response_model=StoredTransaction, dependencies=read_access)
def transaction_detail(transaction_id: str) -> StoredTransaction:
    """Return the original transaction and authoritative score."""

    try:
        record = get_transaction(transaction_id)
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(status_code=404, detail="transaction not found")
    return record
