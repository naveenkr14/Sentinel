"""Additive service APIs for submitting and retrieving background batches."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.api.routes_ingestion import TRANSACTION_SCHEMA, _batch_items, _body_schema, _require_scope
from app.infrastructure import quotas
from app.ingestion import credentials
from app.jobs import store, work
from app.security.persistence import security_write
from app.storage import DatabaseError

router = APIRouter(tags=["background jobs"])
batch_access = _require_scope(credentials.BATCH)
_BATCH_SCHEMA = _body_schema({
    "type": "object", "required": ["transactions"], "additionalProperties": False,
    "properties": {"transactions": {"type": "array", "items": TRANSACTION_SCHEMA, "minItems": 1}},
})
_BATCH_SCHEMA["parameters"] = [
    {"name": "Idempotency-Key", "in": "header", "required": True,
     "schema": {"type": "string", "minLength": 1, "maxLength": 80}},
]


@router.post("/ingestion/batch/async", status_code=202, openapi_extra=_BATCH_SCHEMA)
async def submit_batch(request: Request, response: Response, service_id: str = Depends(batch_access)):
    """Accept a durable batch and return its job ID and status URL."""
    store.require_enabled()
    keys = request.headers.getlist("Idempotency-Key")
    if len(keys) != 1 or not store.IDEMPOTENCY_KEY.fullmatch(keys[0]):
        raise HTTPException(422, "A valid Idempotency-Key header is required")
    items = await _batch_items(request)
    await run_in_threadpool(quotas.enforce, "async-batch", service_id, items=len(items))
    try:
        job_id = await run_in_threadpool(work.submit_batch, items, service_id=service_id, key=keys[0])
    except DatabaseError:
        raise HTTPException(503, "Background job storage unavailable") from None
    location = f"/api/v1/jobs/{job_id}"
    response.headers["Location"] = location
    response.headers["Cache-Control"] = "no-store"
    return {"job_id": job_id, "status_url": location}


def _read_job(job_id, service_id):
    with security_write(read_only=True) as tx:
        return store.owned(tx, job_id, service_id=service_id)


@router.get("/jobs/{job_id}")
def get_job(job_id: str, response: Response, service_id: str = Depends(batch_access)):
    """Retrieve status and completed results only for the submitting credential."""
    store.require_enabled()
    quotas.enforce("job-read", service_id)
    try:
        job = _read_job(job_id, service_id)
    except DatabaseError:
        raise HTTPException(503, "Background job storage unavailable") from None
    response.headers["Cache-Control"] = "no-store"
    return job
