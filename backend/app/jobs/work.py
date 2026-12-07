"""Submit and execute background work using the existing scoring and drafting services."""

import hashlib
import json
import logging
from functools import cache
from importlib.metadata import version
from pathlib import Path
from time import monotonic

from fastapi import HTTPException

from app import config, storage
from app.api import routes_score
from app.evidence.agent import EvidenceAgent
from app.evidence.drafting import draft_evidence
from app.ingestion import credentials, processing
from app.jobs import store
from app.ml.features import FEATURE_CONTRACT_VERSION, FeatureContractError
from app.models.db import EvidenceSourceError
from app.models.schemas import Transaction
from app.risk.classifier import ModelUnavailableError
from app.security import admin, policy
from app.security.persistence import security_write

logger = logging.getLogger("sentinel.jobs")
evidence_agent = EvidenceAgent(request_timeout=12)


@cache
def _scoring_code_version():
    root = Path(__file__).resolve().parents[1]
    sources = (
        "api/routes_score.py", "ml/features.py", "models/schemas.py", "risk/classifier.py",
        "risk/decision.py", "risk/explain.py", "risk/rules.py", "risk/runtime.py",
    )
    return store.fingerprint({name: (root / name).read_text(encoding="utf-8") for name in sources})


@cache
def _scoring_packages():
    packages = ("lightgbm", "scikit-learn", "numpy", "pandas", "scipy", "shap", "joblib", "pydantic")
    return {package: version(package) for package in packages}


def scoring_configuration():
    runtime = routes_score.runtime_model
    classifier = runtime.classifier
    artifact = classifier.metadata.get("artifact_sha256")
    if not classifier.is_trained or not artifact:
        raise HTTPException(503, "Compatible scoring model unavailable")
    return {
        "model_version": classifier.model_version, "artifact_sha256": artifact,
        "feature_contract": FEATURE_CONTRACT_VERSION, "scoring_code": _scoring_code_version(),
        "inference_packages": _scoring_packages(),
        "thresholds": {"review": runtime.effective.review, "block": runtime.effective.block},
        "rules": {"velocity_window_minutes": config.VELOCITY_WINDOW_MINUTES,
                  "velocity_review_count": config.VELOCITY_REVIEW_COUNT,
                  "amount_z_score_threshold": config.AMOUNT_ZSCORE_REVIEW_THRESHOLD},
    }


def submit_batch(items, *, service_id, key):
    model = scoring_configuration()
    payloads = []
    for item in items:
        try:
            transaction = processing.validate_transaction(item)
            payloads.append(transaction.model_dump_json(exclude={"customer_id", "card_id", "device_id"}))
        except HTTPException:
            payloads.append(None)
    # The hash binds the ordered original JSON, including invalid items, without storing them.
    try:
        request_hash = hashlib.sha256(json.dumps(items, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    except RecursionError:
        raise HTTPException(422, "Batch JSON nesting is too deep") from None
    with security_write() as tx:
        credentials.reauthorize(tx, service_id, credentials.BATCH)
        return store.create(tx, kind="BATCH", owner=service_id, key=key, submission_hash=request_hash,
                            items=payloads, model=model)


def _source_reference(record):
    return {"transaction_id": record.transaction.transaction_id,
            "source_hash": store.fingerprint({
                "transaction": record.transaction.model_dump(mode="json"),
                "score": record.score.model_dump(mode="json"),
                "created_at": record.created_at.isoformat(),
            })}


def submit_evidence(operator, transaction_id, key):
    store.require_enabled()

    def operation(tx):
        source = tx.store._get_transaction(tx.connection, transaction_id)
        if source is None:
            raise HTTPException(404, "Transaction not found")
        if not source.transaction.is_disputed:
            raise HTTPException(409, "Evidence requires a disputed transaction")
        return store.create(tx, kind="EVIDENCE", owner=operator.user_id, key=key,
                            submission_hash=store.fingerprint(transaction_id), items=[store.encode(_source_reference(source))])

    return admin._administer(operator, policy.EVIDENCE_GENERATE, operation)


class PermanentFailure(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _authorize(tx, job):
    try:
        store.authorize_owner(tx, job)
    except HTTPException:
        raise PermanentFailure("submitter_unauthorized") from None


def _check_model(job):
    try:
        current = scoring_configuration()
    except HTTPException:
        raise PermanentFailure("model_mismatch") from None
    if current != json.loads(job["model_config"]):
        raise PermanentFailure("model_mismatch")


def _batch_item(job, item):
    started = monotonic()
    try:
        transaction = Transaction.model_validate_json(item["payload"])
        candidate, _ = processing.score_candidate(transaction)
        with security_write() as tx:
            _authorize(tx, job)
            store.fence(tx, job)
            _, duplicate, _ = processing.persist_score(tx, transaction, candidate, service_id=job["service_id"],
                                                         request_id=job["id"], started=started)
            store.record_item(tx, job, item, status=200, result=transaction.transaction_id, duplicate=duplicate)
        return
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        status, error = 409, "transaction_conflict"
    except (FeatureContractError, OverflowError):
        status, error = 422, "invalid_transaction"
    with security_write() as tx:
        _authorize(tx, job)
        store.fence(tx, job)
        store.record_item(tx, job, item, status=status, error=error)


def _evidence_item(job, item):
    reference = json.loads(item["payload"])
    record = storage.get_transaction(reference["transaction_id"])
    if record is None or _source_reference(record) != reference:
        raise PermanentFailure("evidence_source_changed")
    packet = draft_evidence(record, evidence_agent)
    with security_write() as tx:
        _authorize(tx, job)
        store.fence(tx, job)
        try:
            tx.store.save_evidence_on(tx.connection, packet, source=record)
        except EvidenceSourceError:
            raise PermanentFailure("evidence_source_changed") from None
        store.record_item(tx, job, item, status=200, evidence=packet.case_id)


def _run(job):
    if job["kind"] == "BATCH":
        _check_model(job)
    process_item = _batch_item if job["kind"] == "BATCH" else _evidence_item
    while True:
        with security_write() as tx:
            _authorize(tx, job)
            current = store.fence(tx, job)
            item = store.next_item(tx, job)
            if item is None:
                if current["succeeded"] == current["total"]:
                    store.finish(tx, current, "SUCCEEDED")
                elif current["succeeded"]:
                    store.finish(tx, current, "PARTIALLY_SUCCEEDED", "some_items_failed")
                else:
                    store.finish(tx, current, "FAILED", "all_items_failed")
                return
        process_item(job, item)


def execute(identifier, *, timeout_error=TimeoutError):
    """Claim once, resume only incomplete items, and classify any failure."""
    store.require_enabled()
    if not isinstance(identifier, str) or not store.JOB_ID.fullmatch(identifier):
        return
    # If the database is unavailable here, the durable outbox will send the ID again.
    job = store.claim(identifier)
    if job is None:
        return
    try:
        _run(job)
        return
    except store.LeaseLost:
        return
    except PermanentFailure as exc:
        error = exc.code
    except ModelUnavailableError:
        error = "model_mismatch"
    except (storage.DatabaseError, timeout_error) as exc:
        error = "database_unavailable" if isinstance(exc, storage.DatabaseError) else "worker_interrupted"
    except Exception as exc:
        logger.error("job_execution_failed job_id=%s error_type=%s", identifier, type(exc).__name__)
        error = "execution_failed"
    try:
        with security_write() as tx:
            current = store.fence(tx, job)
            if error in {"database_unavailable", "worker_interrupted"}:
                store.interrupted(tx, current, error)
            else:
                store.finish(tx, current, "FAILED", error, keep_inputs=error == "model_mismatch" and not current["manual_retries"])
    except store.LeaseLost:
        return
