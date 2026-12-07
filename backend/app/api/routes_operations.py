"""Private health and Prometheus endpoints, outside the public API schema."""

import hmac
import os
from functools import partial
from pathlib import Path
from time import time

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app import config, storage
from app.api import routes_score
from app.infrastructure import redis_support, telemetry
from app.security.persistence import security_write

router = APIRouter(include_in_schema=False)
_JOB_STATES = ("PENDING", "RETRYING", "RUNNING", "SUCCEEDED", "PARTIALLY_SUCCEEDED", "FAILED")


def private(request: Request):
    if not telemetry.enabled():
        raise HTTPException(404, "Not found")
    token = os.getenv("SENTINEL_OPS_TOKEN", "")
    if secret_file := os.getenv("SENTINEL_OPS_TOKEN_FILE"):
        try:
            token = Path(secret_file).read_text(encoding="utf-8").strip()
        except OSError:
            token = ""
    headers = request.headers.getlist("authorization")
    if len(token) < 32 or len(headers) != 1 or len(headers[0]) > 1024 or not hmac.compare_digest(
        headers[0].encode(), f"Bearer {token}".encode()
    ):
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})


def _db_checks(jobs):
    storage.init_db()
    if not jobs:
        return {}, 0, 0
    with security_write(read_only=True) as tx:
        if not tx.postgres:
            raise storage.DatabaseError("Jobs require PostgreSQL")
        tx.execute("SET LOCAL statement_timeout = 750")
        counts = {row[0]: row[1] for row in tx.execute("SELECT status, count(*) FROM background_jobs GROUP BY status")}
        oldest = tx.execute("""SELECT min(submitted_at) FROM background_jobs
            WHERE status IN ('PENDING', 'RETRYING')""").scalar_one()
        pending = tx.execute("""SELECT count(*) FROM background_outbox o JOIN background_jobs j ON j.id = o.job_id
            WHERE j.status IN ('PENDING', 'RETRYING') AND o.published_at IS NULL""").scalar_one()
        return counts, pending, max(0, time() - oldest / 1000) if oldest else 0


def _heartbeat(data):
    for row in data.splitlines():
        if row.startswith(b"sentinel_worker_heartbeat_timestamp_seconds "):
            return 0 <= time() - float(row.split()[1]) <= 15
    return False


def _readiness(usage=False):
    jobs = redis_support.enabled("SENTINEL_ENABLE_BACKGROUND_JOBS")
    checks = {"database": False, "model": routes_score.runtime_model.classifier.is_trained}
    stats = None
    memory = {}
    try:
        stats = _db_checks(jobs)
        checks["database"] = True
    except storage.DatabaseError:
        pass
    for purpose, required in (("quota", redis_support.enabled("SENTINEL_ENABLE_REDIS_QUOTA")), ("broker", jobs)):
        if required:
            try:
                checks[f"redis_{purpose}"] = bool(redis_support.call(purpose, "ping"))
                if usage and checks[f"redis_{purpose}"]:
                    try:
                        memory[purpose] = int(redis_support.call(purpose, "info", "memory")["used_memory"])
                    except (redis_support.RedisUnavailable, KeyError, TypeError, ValueError):
                        pass
            except redis_support.RedisUnavailable:
                checks[f"redis_{purpose}"] = False
    return checks, stats, memory


async def _bounded_checks(usage=False):
    with anyio.move_on_after(2.5) as deadline:
        checks, stats, memory = await anyio.to_thread.run_sync(partial(_readiness, usage), abandon_on_cancel=True)
    if deadline.cancel_called:
        return {"checks_within_deadline": False}, None, {}
    return checks, stats, memory


@router.get("/ops/readiness", dependencies=[Depends(private)])
async def operations_readiness():
    checks, _, _ = await _bounded_checks()
    if redis_support.enabled("SENTINEL_ENABLE_BACKGROUND_JOBS"):
        try:
            checks["worker"] = _heartbeat(telemetry.exposition())
        except (ImportError, OSError, ValueError):
            checks["worker"] = False
    result = all(checks.values())
    payload = {"ready": result, "checks": checks}
    if name := os.getenv("SENTINEL_REHEARSAL_ID"):
        if len(name) == 32 and all(char in "0123456789abcdef" for char in name):
            payload["rehearsal"] = name
    return JSONResponse(payload, status_code=200 if result else 503,
                        headers={"Cache-Control": "no-store"})


@router.get("/ops/metrics", dependencies=[Depends(private)])
async def prometheus_metrics():
    try:
        from prometheus_client import CollectorRegistry, CONTENT_TYPE_LATEST, generate_latest
        from prometheus_client.core import GaugeMetricFamily

        data = telemetry.exposition()
        checks, stats, memory = await _bounded_checks(usage=True)
        registry = CollectorRegistry()
        if redis_support.enabled("SENTINEL_ENABLE_BACKGROUND_JOBS"):
            checks["worker"] = _heartbeat(data)

        class Snapshot:
            def collect(self):
                dependencies = GaugeMetricFamily("sentinel_dependency_ready", "Configured dependency readiness.",
                                                 labels=["dependency"])
                for name, okay in checks.items():
                    dependencies.add_metric([name], int(okay))
                yield dependencies
                usage = GaugeMetricFamily("sentinel_redis_used_bytes", "Reported Redis memory.", labels=["purpose"])
                for purpose, value in memory.items():
                    usage.add_metric([purpose], value)
                yield usage
                if stats is not None and redis_support.enabled("SENTINEL_ENABLE_BACKGROUND_JOBS"):
                    counts, pending, oldest = stats
                    states = GaugeMetricFamily("sentinel_jobs_snapshot", "Retained jobs by state.", labels=["state"])
                    for state in _JOB_STATES:
                        states.add_metric([state.lower()], counts.get(state, 0))
                    yield states
                    yield GaugeMetricFamily("sentinel_outbox_pending", "Unpublished outbox intents.", value=pending)
                    yield GaugeMetricFamily("sentinel_oldest_pending_job_seconds", "Age of oldest queued job.", value=oldest)

        registry.register(Snapshot())
        return Response(data + generate_latest(registry), media_type=CONTENT_TYPE_LATEST,
                        headers={"Cache-Control": "no-store"})
    except (ImportError, OSError, ValueError):
        raise HTTPException(503, "Metrics unavailable") from None
