"""FastAPI application entrypoint for the Sentinel Trust Console."""

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.api.routes_evidence import router as evidence_router
from app.api.routes_auth import router as auth_router
from app.api.routes_cases import router as cases_router
from app.api.routes_ingestion import router as ingestion_router
from app.api.routes_jobs import router as jobs_router
from app.api.routes_metrics import router as metrics_router
from app.api.routes_operations import router as operations_router
from app.api.routes_score import router as score_router
from app.api.routes_system import model_router, router as system_router, settings_router
from app.config import CORS_ORIGINS, DEMO_DATA, MODEL_VERSION
from app.infrastructure import redis_support, telemetry
from app import demo
from app.storage import dispose, init_db

logger = logging.getLogger("sentinel.api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        if telemetry.enabled():
            telemetry.register_routes(_app.openapi()["paths"])
            telemetry.configure("api")
            telemetry.configure_tracing()
        await run_in_threadpool(init_db)
        if DEMO_DATA:
            await run_in_threadpool(demo.seed)
        yield
    finally:
        await run_in_threadpool(redis_support.close)
        await run_in_threadpool(dispose)
        await run_in_threadpool(telemetry.close)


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
if not DEMO_DATA:
    app.include_router(ingestion_router, prefix="/api/v1")
    app.include_router(jobs_router, prefix="/api/v1")
    app.include_router(cases_router, prefix="/api/v1")
    app.include_router(operations_router)


@app.middleware("http")
async def request_logging(request: Request, call_next):
    security_request_id = str(uuid.uuid4())
    request_id = request.headers.get("X-Request-ID") or security_request_id
    request.state.request_id = request_id
    request.state.security_request_id = security_request_id
    started = time.perf_counter()
    status_code = 500
    correlation = telemetry.CONTEXT.set(security_request_id)
    telemetry.metric("inflight", "inc")
    try:
        with telemetry.trace("http.request", parent=request.headers.get("traceparent")) as span:
            try:
                response = await call_next(request)
                status_code = response.status_code
            finally:
                if span is not None:
                    span.set_attribute("http.request.method", telemetry.method(request.method))
                    span.set_attribute("http.route", telemetry.request_route(request.scope))
                    span.set_attribute("http.response.status_code", status_code)
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        telemetry.metric("inflight", "dec")
        if telemetry.enabled():
            method = telemetry.method(request.method)
            route = telemetry.request_route(request.scope)
            telemetry.metric("http", "observe", elapsed_ms / 1000, labels=(method, route, str(status_code)))
            telemetry.log("http_request", request_id=security_request_id, method=method, route=route,
                          status=status_code, duration_ms=round(elapsed_ms, 3),
                          model_version=MODEL_VERSION)
        else:
            logger.info("request_complete request_id=%s method=%s path=%s status=%s latency_ms=%.2f",
                        security_request_id, request.method, getattr(request.scope.get("route"), "path", "<unmatched>"),
                        status_code, elapsed_ms)
        telemetry.CONTEXT.reset(correlation)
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
    logger.error("unhandled_request_error request_id=%s error_type=%s",
                 getattr(request.state, "security_request_id", None), type(exc).__name__)
    return JSONResponse(status_code=500, content=_error_payload(request, "internal_error", "Internal server error"))
