"""Authoritative transaction scoring and persisted analyst-queue endpoints."""

from __future__ import annotations

import json
import logging
import math

from fastapi import APIRouter, Depends, HTTPException

from app import demo
from app.config import DEFAULT_MODEL_THRESHOLD, DEMO_DATA, METRICS_PATH, MODEL_REVIEW_THRESHOLD
from app.models.db import DatabaseError, get_transaction, list_transaction_inputs, list_transactions, save_transaction
from app.models.schemas import ScoreResponse, StoredTransaction, Transaction
from app.ml.features import FeatureContractError
from app.risk.classifier import Classifier, ModelUnavailableError
from app.risk.decision import decide
from app.risk.explain import top_features
from app.risk.rules import evaluate_rules
from app.security.csrf import require_csrf
from app.security.dependencies import require_authenticated_user

router = APIRouter(
    tags=["risk"],
    dependencies=[Depends(require_authenticated_user), Depends(require_csrf)],
)
classifier = Classifier.load()
logger = logging.getLogger("sentinel.risk")


def active_threshold() -> float:
    """Read the calibrated threshold produced by training, with a safe pre-training default."""

    if METRICS_PATH.exists():
        try:
            payload = json.loads(METRICS_PATH.read_text(encoding="utf-8"))
            decision_thresholds = payload.get("decision_thresholds")
            value = decision_thresholds.get("block", payload.get("threshold")) if isinstance(decision_thresholds, dict) else payload.get("threshold")
            if value is not None:
                threshold = float(value)
                if math.isfinite(threshold) and 0.0 <= threshold <= 1.0:
                    return threshold
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    return DEFAULT_MODEL_THRESHOLD


def active_review_threshold() -> float:
    """Read the measured review threshold, falling back to the Phase A policy value."""

    if METRICS_PATH.exists():
        try:
            payload = json.loads(METRICS_PATH.read_text(encoding="utf-8"))
            decision_thresholds = payload.get("decision_thresholds")
            value = decision_thresholds.get("review") if isinstance(decision_thresholds, dict) else None
            threshold = float(value)
            if math.isfinite(threshold) and 0.0 <= threshold <= 1.0:
                return threshold
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    return MODEL_REVIEW_THRESHOLD


def score_transaction(transaction: Transaction, prior: list[Transaction] | None = None) -> ScoreResponse:
    """Apply rules, model, and decision policy to one transaction."""

    if not classifier.is_trained:
        raise ModelUnavailableError(classifier.load_error or "model artifact is unavailable; retraining is required")
    rules = evaluate_rules(transaction, prior if prior is not None else list_transaction_inputs())
    rule_signal = float(rules.velocity_flag) * 0.65 + float(rules.amount_spike_flag) * 0.35
    probability = classifier.predict_probability(transaction, rule_signal=rule_signal)
    threshold = active_threshold() if classifier.is_trained else DEFAULT_MODEL_THRESHOLD
    decision, reason = decide(probability, rules, threshold, active_review_threshold())
    return ScoreResponse(
        transaction_id=transaction.transaction_id,
        merchant_id=transaction.merchant_id,
        amount=transaction.amount,
        timestamp=transaction.timestamp,
        currency=transaction.currency,
        is_disputed=transaction.is_disputed,
        model_probability=probability,
        risk_score=round(probability * 100, 4),
        threshold=threshold,
        review_threshold=active_review_threshold(),
        model_version=classifier.model_version,
        decision=decision,
        reason=reason,
        rules=rules,
        top_features=top_features(transaction, probability, rules, classifier.model),
        human_review_required=True,
    )


def _matching_score(transaction: Transaction, stored: StoredTransaction) -> ScoreResponse:
    if stored.transaction.model_dump(mode="json") != transaction.model_dump(mode="json"):
        raise HTTPException(status_code=409, detail="transaction_id already exists with different data")
    return stored.score


@router.post("/score", response_model=ScoreResponse)
@router.post("/transactions/score", response_model=ScoreResponse)
def score(transaction: Transaction) -> ScoreResponse:
    """Score and persist a transaction; the API never executes a risk action."""

    try:
        existing = get_transaction(transaction.transaction_id)
        if existing is not None:
            return _matching_score(transaction, existing)
        prior = list_transaction_inputs()
        result = demo.score(transaction, prior) if DEMO_DATA else score_transaction(transaction, prior)
        stored = save_transaction(transaction, result)
        result = _matching_score(transaction, stored)
        logger.info(
            "transaction_scored transaction_id=%s decision=%s model_version=%s",
            transaction.transaction_id,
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


@router.get("/transactions", response_model=list[ScoreResponse])
def transactions() -> list[ScoreResponse]:
    """Return persisted scored transactions for the analyst queue."""

    try:
        return [record.score for record in list_transactions()]
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/transactions/{transaction_id}", response_model=StoredTransaction)
def transaction_detail(transaction_id: str) -> StoredTransaction:
    """Return the original transaction and authoritative score."""

    try:
        record = get_transaction(transaction_id)
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(status_code=404, detail="transaction not found")
    return record
