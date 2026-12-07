"""Additive service and webhook endpoints. Browser cookies do not authenticate them."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app import config
from app.ingestion import credentials, processing, webhook
from app.infrastructure import quotas
from app.models.schemas import ScoreResponse
from app.security.audit import record_rejection
from app.security.persistence import demo_mode
from app.storage import DatabaseError

router = APIRouter(tags=["ingestion"])
bearer = HTTPBearer(auto_error=False, scheme_name="ServiceBearer")
MAX_BODY_BYTES = 256 * 1024
BODY_TIMEOUT_SECONDS = 5
TRANSACTION_SCHEMA = {"$ref": "#/components/schemas/Transaction"}


def _body_schema(schema):
    return {"requestBody": {"required": True, "content": {"application/json": {"schema": schema}}}}


def _assert_enabled():
    if demo_mode() or config.LOCAL_PREVIEW or not config.INGESTION_ENABLED:
        raise HTTPException(403, "Insufficient permissions")


def _request_id(request):
    return getattr(request.state, "security_request_id", None)


def _require_scope(scope):
    async def authorize(request: Request, authorization: HTTPAuthorizationCredentials | None = Depends(bearer)):
        _assert_enabled()
        try:
            if authorization is None or len(request.headers.getlist("Authorization")) != 1:
                raise HTTPException(401, "Invalid service credential", headers={"WWW-Authenticate": "Bearer"})
            return await run_in_threadpool(credentials.authorize_key, authorization.credentials, scope)
        except HTTPException as exc:
            await run_in_threadpool(record_rejection, "SERVICE_AUTH_DENIED", request_id=_request_id(request),
                                    details={"category": "invalid_credential" if exc.status_code == 401 else "scope"})
            raise
        except DatabaseError:
            raise HTTPException(503, "Service authentication unavailable") from None

    return authorize


async def _bounded_body(request):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "Expected application/json")
    length = request.headers.get("content-length")
    if length is not None:
        if len(length) > 20 or not length.isascii() or not length.isdecimal():
            raise HTTPException(400, "Invalid content length")
        if int(length) > MAX_BODY_BYTES:
            raise HTTPException(413, "Request body too large")
    body = bytearray()
    try:
        async with asyncio.timeout(BODY_TIMEOUT_SECONDS):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BODY_BYTES:
                    raise HTTPException(413, "Request body too large")
                body.extend(chunk)
    except TimeoutError:
        raise HTTPException(408, "Request body timeout") from None
    except ClientDisconnect:
        raise HTTPException(400, "Incomplete request body") from None
    return bytes(body)


@router.post("/ingestion/transactions", response_model=ScoreResponse, openapi_extra=_body_schema(TRANSACTION_SCHEMA))
async def ingest_transaction(request: Request, service_id: str = Depends(_require_scope(credentials.INGEST))):
    """Submit a complete scoring transaction using transactions:ingest."""
    await run_in_threadpool(quotas.enforce, "transaction", service_id, items=1)
    payload = await run_in_threadpool(webhook.parse_json, await _bounded_body(request))
    result, _ = await run_in_threadpool(processing.process, payload, service_id=service_id,
                                        scope=credentials.INGEST, request_id=_request_id(request))
    return result


@router.post("/ingestion/batch", openapi_extra=_body_schema({
    "type": "object", "required": ["transactions"], "additionalProperties": False,
    "properties": {"transactions": {"type": "array", "items": TRANSACTION_SCHEMA, "minItems": 1}},
}))
async def ingest_batch(request: Request, service_id: str = Depends(_require_scope(credentials.BATCH))):
    """Submit independently atomic, ordered items using transactions:batch_ingest."""
    items = await _batch_items(request)
    await run_in_threadpool(quotas.enforce, "batch", service_id, items=len(items))
    return await run_in_threadpool(processing.batch, items, service_id=service_id,
                                   scope=credentials.BATCH, request_id=_request_id(request))


async def _batch_items(request):
    payload = await run_in_threadpool(webhook.parse_json, await _bounded_body(request))
    if not isinstance(payload, dict) or payload.keys() != {"transactions"}:
        raise HTTPException(422, "Expected a transactions array")
    items = payload["transactions"]
    if not isinstance(items, list) or not items:
        raise HTTPException(422, "Expected a non-empty transactions array")
    if len(items) > config.INGESTION_MAX_BATCH:
        raise HTTPException(413, "Batch item limit exceeded")
    return items


WEBHOOK_OPENAPI = _body_schema({
    "type": "object", "required": ["event_id", "source_id", "event_type", "transaction"], "additionalProperties": False,
    "properties": {"event_id": {"type": "string"}, "source_id": {"type": "string"},
                   "event_type": {"type": "string", "enum": ["transaction.submitted"]}, "transaction": TRANSACTION_SCHEMA},
})
WEBHOOK_HEADERS = ("X-Sentinel-Source", "X-Sentinel-Timestamp", "X-Sentinel-Signature")
WEBHOOK_OPENAPI["parameters"] = [
    {"name": name, "in": "header", "required": True, "schema": {"type": "string"}} for name in WEBHOOK_HEADERS
]


def _verified_event(source, stamp, signature, body):
    webhook.verify(source, stamp, signature, body)
    return webhook.parse_event(source, body)


@router.post("/webhooks/transactions", openapi_extra=WEBHOOK_OPENAPI)
async def receive_webhook(request: Request):
    """Accept a freshly signed transaction.submitted event."""
    _assert_enabled()
    try:
        values = [request.headers.getlist(name) for name in WEBHOOK_HEADERS]
        if any(len(value) != 1 for value in values):
            raise HTTPException(401, "Invalid webhook signature or timestamp")
        source, stamp, signature = (value[0] for value in values)
        body = await _bounded_body(request)
        receipt, payload = await run_in_threadpool(_verified_event, source, stamp, signature, body)
    except HTTPException as exc:
        await run_in_threadpool(record_rejection, "WEBHOOK_REJECTED", request_id=_request_id(request),
                                details={"category": "request_validation", "status": exc.status_code})
        raise
    await run_in_threadpool(quotas.enforce, "webhook", receipt.source, items=1)
    result, duplicate = await run_in_threadpool(processing.process, payload, service_id=receipt.source,
                                                  request_id=_request_id(request), receipt=receipt)
    return {"event_id": receipt.event_id, "duplicate": duplicate, "score": result.model_dump(mode="json")}
