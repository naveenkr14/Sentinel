"""Relational job state. Every job mutation uses a short PostgreSQL transaction."""

import hashlib
import json
import os
import re
from datetime import UTC, datetime
from random import uniform
from uuid import uuid4

from fastapi import HTTPException

from app import config
from app.infrastructure import redis_support, telemetry
from app.ingestion import credentials
from app.security import admin, policy
from app.security.persistence import security_write

JOB_ID = re.compile(r"[0-9a-f]{32}")
IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9._:-]{1,80}")
MAX_JOBS = 1_000
MAX_ATTEMPTS = 4
JOB_DEADLINE_MS = 24 * 60 * 60 * 1000
RETENTION_MS = 7 * JOB_DEADLINE_MS
LEASE_MS = 120_000
TRANSIENT_FAILURES = frozenset({"database_unavailable", "worker_interrupted", "model_mismatch"})
ACTIVE = "('PENDING', 'RUNNING', 'RETRYING')"


def require_enabled():
    if not redis_support.enabled("SENTINEL_ENABLE_BACKGROUND_JOBS"):
        raise HTTPException(403, "Insufficient permissions")
    if config.STORAGE_BACKEND != "postgresql":
        raise HTTPException(503, "Background jobs require PostgreSQL")
    try:
        redis_support.namespace()
        redis_support.url("broker")
    except redis_support.RedisUnavailable:
        raise HTTPException(503, "Background jobs require a configured namespace and broker") from None


def clock(tx):
    return tx.execute("SELECT CAST(floor(extract(epoch FROM clock_timestamp()) * 1000) AS bigint)").scalar_one()


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def _job(tx, identifier, *, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return tx.execute("SELECT * FROM background_jobs WHERE id = :id" + suffix, id=identifier).mappings().first()


def authorize_owner(tx, job):
    if job["kind"] == "BATCH":
        if not config.INGESTION_ENABLED:
            raise HTTPException(403, "Insufficient permissions")
        credentials.reauthorize(tx, job["service_id"], credentials.BATCH)
        return
    user = tx.user(job["user_id"], lock=True)
    if user is None or user["status"] != "ACTIVE" or not policy.permits(
        policy.effective_role(user["role"], user["access_role"]), policy.EVIDENCE_GENERATE
    ):
        raise HTTPException(403, "Insufficient permissions")


def create(tx, *, kind, owner, key, submission_hash, items, model=None):
    """Insert a job, its ordered inputs, and its publish intent or replay the original ID."""
    if not IDEMPOTENCY_KEY.fullmatch(key):
        raise HTTPException(422, "Invalid Idempotency-Key")
    tx.execute("SELECT pg_advisory_xact_lock(731894812)")
    service_id, user_id = (owner, None) if kind == "BATCH" else (None, owner)
    owner_field = "service_id" if kind == "BATCH" else "user_id"
    key_hash = hashlib.sha256(key.encode("ascii")).hexdigest()
    existing = tx.execute(f"""SELECT id, submission_hash FROM background_jobs
        WHERE {owner_field} = :owner AND idempotency_key_hash = :key""", owner=owner, key=key_hash).first()
    if existing is not None:
        if existing.submission_hash != submission_hash:
            raise HTTPException(409, "Idempotency-Key already used for a different request")
        return existing.id
    if tx.execute("SELECT count(*) FROM background_jobs").scalar_one() >= MAX_JOBS:
        raise HTTPException(503, "Background job storage is at capacity")
    now, job_id = clock(tx), uuid4().hex
    invalid = sum(payload is None for payload in items)
    tx.execute("""INSERT INTO background_jobs (
        id, kind, service_id, user_id, idempotency_key_hash, submission_hash, model_config,
        status, submitted_at, available_at, deadline_at, total, processed)
        VALUES (:id, :kind, :service_id, :user_id, :key, :digest, :model, 'PENDING',
                :now, :now, :deadline, :total, :invalid)
    """, id=job_id, kind=kind, service_id=service_id, user_id=user_id, key=key_hash, digest=submission_hash,
        model=encode(model) if model is not None else None, now=now, deadline=now + JOB_DEADLINE_MS,
        total=len(items), invalid=invalid)
    for position, payload in enumerate(items):
        tx.execute("""INSERT INTO background_job_items (job_id, position, payload, status_code, error_code)
            VALUES (:id, :position, :payload, :status, :error)
        """, id=job_id, position=position, payload=payload, status=422 if payload is None else None,
            error="invalid_transaction" if payload is None else None)
    tx.execute("INSERT INTO background_outbox (job_id, available_at) VALUES (:id, :now)", id=job_id, now=now)
    details = {"job_id": job_id, "type": kind}
    if parent := telemetry.outgoing_parent():
        details["traceparent"] = parent
    tx.event("BACKGROUND_JOB_SUBMITTED", actor_id=user_id, service_id=service_id, details=details, event_id=job_id,
             request_id=telemetry.CONTEXT.get())
    def accepted():
        telemetry.count("job", "accepted")
        telemetry.log("job_accepted", request_id=telemetry.CONTEXT.get(), job_id=job_id)
    tx.after_commit(accepted)
    return job_id


def _timestamp(value):
    return datetime.fromtimestamp(value / 1000, UTC).isoformat() if value is not None else None


def _public(job):
    return {
        "job_id": job["id"], "type": job["kind"], "status": job["status"],
        "submitted_at": _timestamp(job["submitted_at"]), "started_at": _timestamp(job["started_at"]),
        "completed_at": _timestamp(job["completed_at"]), "attempts": job["attempts"],
        "progress": {key: job[key] for key in ("total", "processed", "succeeded")},
        "model_configuration": json.loads(job["model_config"]) if job["model_config"] is not None else None,
        "error": {"code": job["error_code"]} if job["error_code"] is not None else None,
    }


def _results(tx, identifier):
    rows = tx.execute("""SELECT i.position, i.status_code, i.error_code, i.duplicate,
              t.score_payload, i.evidence_case_id
        FROM background_job_items i LEFT JOIN transactions t ON t.transaction_id = i.transaction_id
        WHERE i.job_id = :id AND i.status_code IS NOT NULL ORDER BY i.position
    """, id=identifier).mappings().all()
    results = []
    for row in rows:
        item = {"index": row["position"], "status": row["status_code"]}
        if row["error_code"] is not None:
            item["error"] = {"code": row["error_code"]}
        elif row["evidence_case_id"] is not None:
            item["evidence_case_id"] = row["evidence_case_id"]
        elif row["score_payload"] is not None:
            item.update(score=json.loads(row["score_payload"]), duplicate=bool(row["duplicate"]))
        results.append(item)
    return results


def owned(tx, identifier, *, service_id=None, user_id=None):
    if not JOB_ID.fullmatch(identifier):
        raise HTTPException(404, "Background job not found")
    job = tx.execute("SELECT * FROM background_jobs WHERE id = :id FOR SHARE", id=identifier).mappings().first()
    field, owner = ("service_id", service_id) if service_id is not None else ("user_id", user_id)
    if owner is None or job is None or job[field] != owner:
        raise HTTPException(404, "Background job not found")
    authorize_owner(tx, job)
    return {**_public(job), "results": _results(tx, identifier)}


def inspect(actor, identifier):
    def operation(tx):
        job = _job(tx, identifier)
        if job is None:
            raise HTTPException(404, "Background job not found")
        delivery = tx.execute("""SELECT published_at, failures, available_at
            FROM background_outbox WHERE job_id = :id""", id=identifier).mappings().first()
        return {**_public(job), "delivery": {
            "last_published_at": _timestamp(delivery["published_at"]), "consecutive_errors": delivery["failures"],
            "next_check_at": _timestamp(delivery["available_at"]),
        } if delivery is not None else None}

    return admin._administer(actor, policy.SERVICE_CREDENTIALS_MANAGE, operation, write=False)


def claim(identifier):
    token = uuid4().hex
    with security_write() as tx:
        now = clock(tx)
        job = tx.execute("""UPDATE background_jobs SET status = 'RUNNING', lease_token = :token,
                   lease_until = least(:lease, deadline_at), started_at = coalesce(started_at, :now),
                   attempts = attempts + 1, error_code = NULL
            WHERE id = :id AND status IN ('PENDING', 'RETRYING') AND available_at <= :now
              AND deadline_at > :now AND attempts < (:attempts * (manual_retries + 1))
            RETURNING *
        """, id=identifier, token=token, now=now, lease=now + LEASE_MS, attempts=MAX_ATTEMPTS).mappings().first()
        if job is not None:
            def started():
                telemetry.count("job", "running")
                telemetry.observe("jobs", "queue_wait", "ok", max(0, now - job["available_at"]) / 1000)
            tx.after_commit(started)
        return job


class LeaseLost(RuntimeError):
    """Another attempt owns the job, or its execution window has ended."""


def fence(tx, job):
    current = _job(tx, job["id"], lock=True)
    if (current is None or current["lease_token"] != job["lease_token"]
            or current["lease_until"] <= clock(tx)):
        raise LeaseLost()
    return current


def next_item(tx, job):
    return tx.execute("""SELECT position, payload FROM background_job_items
        WHERE job_id = :id AND status_code IS NULL ORDER BY position LIMIT 1
    """, id=job["id"]).mappings().first()


def record_item(tx, job, item, *, status, result=None, duplicate=False, error=None, evidence=None):
    changed = tx.execute("""UPDATE background_job_items
        SET status_code = :status, payload = NULL, transaction_id = :result, duplicate = :duplicate,
            error_code = :error, evidence_case_id = :evidence
        WHERE job_id = :id AND position = :position AND status_code IS NULL
    """, id=job["id"], position=item["position"], status=status, result=result, duplicate=int(duplicate),
        error=error, evidence=evidence).rowcount
    if changed != 1:
        raise LeaseLost()
    tx.execute("""UPDATE background_jobs SET processed = processed + 1, succeeded = succeeded + :success
        WHERE id = :id
    """, id=job["id"], success=int(status == 200))


def finish(tx, job, status, error=None, *, keep_inputs=False):
    tx.execute("""UPDATE background_jobs SET status = :status, completed_at = :now,
        error_code = :error, lease_token = NULL, lease_until = NULL WHERE id = :id
    """, id=job["id"], status=status, now=clock(tx), error=error)
    if not keep_inputs:
        tx.execute("UPDATE background_job_items SET payload = NULL WHERE job_id = :id AND payload IS NOT NULL",
                   id=job["id"])
    tx.event("BACKGROUND_JOB_FINISHED", service_id=job["service_id"], actor_id=job["user_id"], result=status,
             details={"job_id": job["id"], "error_code": error})
    tx.after_commit(lambda: telemetry.count("job", status.lower()))


def backoff_ms(failures):
    return int(1000 * (min(60, 2 ** min(failures, 6)) + uniform(0, 1)))


def _schedule(tx, job, when, error):
    tx.execute("""UPDATE background_jobs SET status = 'RETRYING', available_at = :when, completed_at = NULL,
        error_code = :error, lease_token = NULL, lease_until = NULL WHERE id = :id
    """, id=job["id"], when=when, error=error)
    tx.execute("""INSERT INTO background_outbox (job_id, available_at) VALUES (:id, :when)
        ON CONFLICT (job_id) DO UPDATE SET available_at = excluded.available_at, claim_token = NULL,
            claim_until = NULL, published_at = NULL, failures = 0
    """, id=job["id"], when=when)
    tx.after_commit(lambda: telemetry.count("job", "retrying"))


def interrupted(tx, job, error):
    now = clock(tx)
    when = now + backoff_ms(job["attempts"])
    if job["attempts"] >= MAX_ATTEMPTS * (1 + job["manual_retries"]) or when >= job["deadline_at"]:
        finish(tx, job, "FAILED", error, keep_inputs=job["manual_retries"] == 0)
    else:
        _schedule(tx, job, when, error)


def retry_failed(actor, identifier):
    def operation(tx):
        job = _job(tx, identifier, lock=True)
        if (job is None or job["status"] != "FAILED" or job["error_code"] not in TRANSIENT_FAILURES
                or job["manual_retries"] or job["completed_at"] <= clock(tx) - RETENTION_MS):
            raise HTTPException(409, "Background job is not eligible for retry")
        authorize_owner(tx, job)
        now = clock(tx)
        tx.execute("""UPDATE background_jobs SET deadline_at = :deadline, manual_retries = 1 WHERE id = :id
        """, deadline=now + JOB_DEADLINE_MS, id=identifier)
        _schedule(tx, job, now, job["error_code"])
        tx.event("BACKGROUND_JOB_RETRIED", actor_id=actor.user_id, details={"job_id": identifier})
        return {"job_id": identifier, "status": "RETRYING"}

    return admin._administer(actor, policy.SERVICE_CREDENTIALS_MANAGE, operation)


def recover():
    """Expire old jobs, recover lost leases, and delete expired terminal records."""
    with security_write() as tx:
        now = clock(tx)
        stale = tx.execute(f"""SELECT * FROM background_jobs WHERE
            (status = 'RUNNING' AND lease_until <= :now)
            OR (status IN ('PENDING', 'RETRYING') AND deadline_at <= :now)
            ORDER BY deadline_at, id LIMIT 20 FOR UPDATE SKIP LOCKED
        """, now=now).mappings().all()
        for job in stale:
            if job["deadline_at"] <= now:
                finish(tx, job, "FAILED", "job_deadline_exceeded")
            else:
                interrupted(tx, job, "worker_interrupted")
        tx.execute(f"""DELETE FROM background_jobs WHERE id IN (
            SELECT id FROM background_jobs WHERE status NOT IN {ACTIVE} AND completed_at <= :cutoff
            ORDER BY completed_at, id LIMIT 20 FOR UPDATE SKIP LOCKED)
        """, cutoff=now - RETENTION_MS)
    return len(stale)
