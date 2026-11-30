"""FastAPI application entrypoint for the Sentinel Trust Console."""

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.routes_evidence import router as evidence_router
from app.api.routes_auth import router as auth_router
from app.api.routes_metrics import router as metrics_router
from app.api.routes_score import router as score_router
from app.api.routes_system import model_router, router as system_router, settings_router
from app.config import CORS_ORIGINS, DEMO_DATA
from app import demo
from app.models.db import init_db

logger = logging.getLogger("sentinel.api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    if DEMO_DATA:
        demo.seed()
    yield


app = FastAPI(title="Sentinel Risk API", version="0.1.0", description="Defense-only fraud risk and evidence drafting.", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Request-ID", "X-CSRF-Token"],
)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(score_router)
app.include_router(metrics_router)
app.include_router(evidence_router)
app.include_router(system_router)
app.include_router(model_router)
app.include_router(score_router, prefix="/api/v1")
app.include_router(metrics_router, prefix="/api/v1")
app.include_router(evidence_router, prefix="/api/v1")
app.include_router(system_router, prefix="/api/v1/system")
app.include_router(settings_router, prefix="/api/v1/system")
app.include_router(model_router, prefix="/api/v1")


@app.middleware("http")
async def request_logging(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    request.state.request_id = request_id
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        logger.info(
            "request_complete request_id=%s method=%s path=%s status=%s latency_ms=%.2f",
            request_id,
            request.method,
            request.url.path,
            status_code,
            elapsed_ms,
        )
    response.headers["X-Request-ID"] = request_id
    return response


def _error_payload(request: Request, code: str, message: str, **extra: object) -> dict[str, object]:
    payload: dict[str, object] = {"code": code, "message": message, "request_id": getattr(request.state, "request_id", None)}
    payload.update(extra)
    return {"error": payload}


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    fields = [{"location": list(error.get("loc", [])), "message": error.get("msg", "invalid value")} for error in exc.errors()]
    return JSONResponse(status_code=422, content=_error_payload(request, "invalid_request", "Request validation failed", fields=fields))


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    message = exc.detail if isinstance(exc.detail, str) else "Request failed"
    code = {
        401: "authentication_required",
        403: "forbidden" if message == "Insufficient permissions" else "csrf_failed",
        429: "rate_limited",
    }.get(exc.status_code, "request_failed")
    return JSONResponse(status_code=exc.status_code, headers=exc.headers, content=_error_payload(request, code, message))


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled_request_error request_id=%s", getattr(request.state, "request_id", None))
    return JSONResponse(status_code=500, content=_error_payload(request, "internal_error", "Internal server error"))
