"""Lease pending publication, send the job ID, then confirm the same lease."""

import logging
import json
from uuid import uuid4

from app.jobs import store
from app import storage
from app.infrastructure import telemetry
from app.security.persistence import security_write

logger = logging.getLogger("sentinel.jobs")
PUBLICATION_LEASE_MS = 15_000
REDRIVE_MS = 120_000


def claim():
    with security_write() as tx:
        now = store.clock(tx)
        item = tx.execute("""SELECT o.job_id, o.failures FROM background_outbox o
            JOIN background_jobs j ON j.id = o.job_id
            WHERE o.available_at <= :now AND (o.claim_until IS NULL OR o.claim_until <= :now)
              AND j.status IN ('PENDING', 'RETRYING') AND j.available_at <= :now AND j.deadline_at > :now
            ORDER BY o.available_at, o.job_id LIMIT 1 FOR UPDATE OF o SKIP LOCKED
        """, now=now).mappings().first()
        if item is None:
            return None
        token = uuid4().hex
        tx.execute("""UPDATE background_outbox SET claim_token = :token, claim_until = :expiry WHERE job_id = :id
        """, id=item["job_id"], token=token, expiry=now + PUBLICATION_LEASE_MS)
        return item["job_id"], token, item["failures"]


def settle(publication, *, sent):
    identifier, token, failures = publication
    with security_write() as tx:
        now = store.clock(tx)
        delay = REDRIVE_MS if sent else store.backoff_ms(failures + 1)
        return tx.execute("""UPDATE background_outbox
            SET claim_token = NULL, claim_until = NULL, available_at = :due,
                published_at = coalesce(:published, published_at), failures = :failures
            WHERE job_id = :id AND claim_token = :token
        """, due=now + delay, published=now if sent else None, failures=0 if sent else failures + 1,
            id=identifier, token=token).rowcount == 1


def _trace_parent(identifier):
    if telemetry.enabled():
        try:
            with security_write(read_only=True) as tx:
                row = tx.execute("""SELECT details FROM security_events
                    WHERE id = :id AND event_type = 'BACKGROUND_JOB_SUBMITTED'""", id=identifier).fetchone()
            if row is not None:
                return telemetry.trace_parent(json.loads(row[0]).get("traceparent"))
        except (storage.DatabaseError, AttributeError, TypeError, ValueError):
            pass
    return None


def dispatch(publish, *, limit=20):
    store.require_enabled()
    counts = {"recovered": store.recover(), "published": 0, "failed": 0}
    for _ in range(limit):
        publication = claim()
        if publication is None:
            break
        identifier = publication[0]
        correlation = telemetry.CONTEXT.set(identifier)
        try:
            with telemetry.trace("outbox.publish", parent=_trace_parent(identifier)), telemetry.operation("jobs", "publish"):
                publish(identifier)
        except Exception as exc:
            settle(publication, sent=False)
            counts["failed"] += 1
            logger.warning("job_publish_failed job_id=%s error_type=%s", publication[0], type(exc).__name__)
            telemetry.log("outbox_publish", job_id=identifier, error_category="broker_unavailable")
            break
        finally:
            telemetry.CONTEXT.reset(correlation)
        settle(publication, sent=True)
        telemetry.log("outbox_publish", job_id=identifier)
        counts["published"] += 1
    return counts
