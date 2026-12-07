"""Machine workflow around the shared scoring and insert-once persistence."""

import hmac
import logging
from dataclasses import dataclass
from time import monotonic, time

from fastapi import HTTPException
from pydantic import ValidationError

from app.api.routes_score import matching_score, score_candidate
from app.ingestion.credentials import reauthorize
from app.ml.features import FEATURE_COLUMNS, FeatureContractError, transaction_features
from app.models.schemas import Transaction
from app.risk.classifier import ModelUnavailableError
from app.security.audit import record_rejection
from app.security.persistence import security_write
from app.storage import DatabaseError

logger = logging.getLogger("sentinel.ingestion")
ALLOWED_FIELDS = (set(Transaction.model_fields) - {"customer_id", "card_id", "device_id"}) | set(FEATURE_COLUMNS[:-1])
BATCH_BUDGET_SECONDS = 5


@dataclass(frozen=True)
class Receipt:
    source: str
    event_id: str
    digest: str


def validate_transaction(payload):
    if not isinstance(payload, dict) or payload.keys() - ALLOWED_FIELDS:
        raise HTTPException(422, "Invalid transaction fields")
    # Reject text that cannot be represented consistently by the JSON and SQL adapters.
    for value in payload.values():
        if isinstance(value, str):
            if "\x00" in value:
                raise HTTPException(422, "Invalid transaction text")
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                raise HTTPException(422, "Invalid transaction text") from None
    try:
        transaction = Transaction.model_validate(payload)
        transaction_features(transaction)
    except ValidationError:
        raise HTTPException(422, "Invalid transaction data") from None
    except (FeatureContractError, OverflowError):
        raise HTTPException(422, "Invalid or missing model features") from None
    if max(len(transaction.transaction_id), len(transaction.merchant_id)) > 128:
        raise HTTPException(422, "Transaction and merchant identifiers must be at most 128 characters")
    return transaction


def _elapsed(started):
    return round((monotonic() - started) * 1000, 2)


def _replay(transaction, receipt):
    row = transaction.execute("""
        SELECT body_hash, transaction_id FROM webhook_receipts WHERE source_id = :source AND event_id = :event
    """, source=receipt.source, event=receipt.event_id).fetchone()
    if row is None:
        return None
    if not hmac.compare_digest(row[0], receipt.digest):
        raise HTTPException(409, "Webhook event ID already exists with different data")
    saved = transaction.store._get_transaction(transaction.connection, row[1])
    if saved is None:
        raise DatabaseError("Webhook receipt has no committed transaction")
    return saved.score


def persist_score(tx, transaction, candidate, *, service_id, request_id, started):
    stored, inserted = tx.store.save_transaction_on(tx.connection, transaction, candidate)
    result = matching_score(transaction, stored)
    details = {"category": "inserted" if inserted else "duplicate", "latency_ms": _elapsed(started)}
    tx.event("TRANSACTION_INGESTED" if inserted else "DUPLICATE_TRANSACTION", service_id=service_id,
             request_id=request_id, sampled=not inserted, details=details)
    return result, not inserted, details


def process(payload, *, service_id, request_id, scope=None, receipt=None):
    started = monotonic()
    try:
        transaction = validate_transaction(payload)
        if receipt is not None:
            with security_write(read_only=True) as tx:
                saved = _replay(tx, receipt)
            if saved is not None:
                record_rejection("WEBHOOK_REPLAY_DETECTED", service_id=service_id, request_id=request_id,
                                 details={"category": "duplicate", "latency_ms": _elapsed(started)}, result="DUPLICATE")
                return saved, True
        candidate, _ = score_candidate(transaction)
        with security_write() as tx:
            if scope is not None:
                reauthorize(tx, service_id, scope)
            if receipt is not None:
                booked = tx.execute("""
                    INSERT INTO webhook_receipts(source_id, event_id, body_hash, transaction_id, received_at)
                    VALUES (:source, :event, :digest, :transaction, :now)
                    ON CONFLICT (source_id, event_id) DO NOTHING
                """, source=receipt.source, event=receipt.event_id, digest=receipt.digest,
                   transaction=transaction.transaction_id, now=int(time())).rowcount == 1
                if not booked:
                    saved = _replay(tx, receipt)
                    if saved is None:
                        raise DatabaseError("Webhook receipt was not available after insert")
                    tx.event("WEBHOOK_REPLAY_DETECTED", service_id=service_id, request_id=request_id, sampled=True,
                             result="DUPLICATE",
                             details={"category": "duplicate", "latency_ms": _elapsed(started)})
                    return saved, True
            result, duplicate, details = persist_score(tx, transaction, candidate, service_id=service_id,
                                                       request_id=request_id, started=started)
            if receipt is not None:
                tx.event("WEBHOOK_RECEIVED", service_id=service_id, request_id=request_id, details=details)
            return result, False if receipt is not None else duplicate
    except HTTPException as exc:
        if exc.status_code == 409:
            replay_conflict = exc.detail == "Webhook event ID already exists with different data"
            record_rejection("WEBHOOK_REPLAY_DETECTED" if replay_conflict else "TRANSACTION_CONFLICT",
                             service_id=service_id, request_id=request_id,
                             details={"category": "conflict", "latency_ms": _elapsed(started)})
        elif receipt is not None:
            record_rejection("WEBHOOK_REJECTED", service_id=service_id, request_id=request_id,
                             details={"category": "invalid_transaction", "latency_ms": _elapsed(started)})
        elif exc.status_code == 422:
            record_rejection("TRANSACTION_REJECTED", service_id=service_id, request_id=request_id,
                             details={"category": "invalid_transaction", "latency_ms": _elapsed(started)})
        raise
    except (ModelUnavailableError, DatabaseError):
        raise HTTPException(503, "Scoring or persistence unavailable") from None
    except (FeatureContractError, OverflowError):
        raise HTTPException(422, "Invalid transaction data") from None


def batch(items, *, service_id, scope, request_id):
    started = monotonic()
    results = []
    authorization_error = None
    for index, item in enumerate(items):
        try:
            if authorization_error is not None:
                raise authorization_error
            if monotonic() - started >= BATCH_BUDGET_SECONDS:
                raise HTTPException(503, "Batch processing budget reached")
            score, duplicate = process(item, service_id=service_id, scope=scope, request_id=request_id)
            results.append({"index": index, "status": 200, "duplicate": duplicate, "score": score.model_dump(mode="json")})
        except HTTPException as exc:
            if exc.status_code in {401, 403}:
                authorization_error = exc
            results.append({"index": index, "status": exc.status_code, "error": {"message": exc.detail}})
    stats = {"items": len(results), "succeeded": sum(row["status"] == 200 for row in results),
             "duplicates": sum(row.get("duplicate", False) for row in results), "latency_ms": _elapsed(started)}
    stats["failed"] = stats["items"] - stats["succeeded"]
    try:
        with security_write() as tx:
            tx.event("BATCH_PROCESSED", result="PARTIAL" if stats["failed"] else "SUCCESS",
                     request_id=request_id, service_id=service_id, details=stats)
    except DatabaseError:
        logger.warning("batch_audit_unavailable request_id=%s", request_id)
    return {"results": results}
