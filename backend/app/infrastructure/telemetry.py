"""Optional telemetry with a fixed event vocabulary and no customer data."""

import json
import logging
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from functools import cache, wraps
from pathlib import Path
from time import perf_counter

from app import config

CONTEXT = ContextVar("sentinel_correlation", default=None)
_SERVICE = "api"
_TRACER = None
_PROVIDER = None
_LOG = logging.getLogger("sentinel.operations")
_ROUTES = {"/ops/metrics", "/ops/readiness"}
_ID = re.compile(r"(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})")
_PARENT = re.compile(r"00-(?!0{32})[0-9a-f]{32}-(?!0{16})[0-9a-f]{16}-0[01]")
_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"})
_EVENTS = frozenset({"http_request", "job_accepted", "outbox_publish", "job_execute", "telemetry_unavailable"})
_GROUPS = {
    "db": frozenset({"query", "connect"}),
    "redis": frozenset({"quota", "cache", "broker"}),
    "scoring": frozenset({"score", "inference", "rules"}),
    "auth": frozenset({"session", "login", "service", "webhook", "case"}),
    "jobs": frozenset({"publish", "execute", "evidence", "queue_wait"}),
    "investigation": frozenset({"create", "assign", "start", "add_note", "link_transaction", "link_evidence",
                               "submit_review", "review", "resolve", "audit"}),
}
_BUSINESS = {
    "job": frozenset({"accepted", "running", "succeeded", "partially_succeeded", "failed", "retrying"}),
    "case": frozenset({"case_created", "case_assigned", "case_reassigned", "investigation_started", "note_added",
                       "transaction_linked", "evidence_linked", "review_submitted", "review_approved",
                       "review_changes_requested", "case_resolved", "audit_failure", "conflict"}),
    "redis": frozenset({"hit", "miss", "unavailable", "rate_limited"}),
    "database": frozenset({"rollback", "pool_timeout"}),
    "scoring": frozenset({"allow", "review", "block"}),
}


def enabled():
    return not (config.DEMO_DATA or config.HOSTED_DEMO or config.LOCAL_PREVIEW) and os.getenv("SENTINEL_ENABLE_OBSERVABILITY") == "1"


def _identifier(value):
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


def trace_parent(value):
    return value if isinstance(value, str) and _PARENT.fullmatch(value) else None


def method(value):
    return value if value in _METHODS else "OTHER"


def route(template):
    return template if isinstance(template, str) and template in _ROUTES else "unmatched"


def register_routes(templates):
    _ROUTES.update(templates)


def request_route(scope):
    template = getattr(scope.get("route"), "path", None)
    if isinstance(template, str):
        path = scope.get("path", "")
        for prefix in ("/api/v1/system", "/api/v1"):
            if path.startswith(prefix + "/") and prefix + template in _ROUTES:
                return prefix + template
    return route(template)


class OperationalFormatter(logging.Formatter):
    def format(self, record):
        payload = {"timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
                   "level": record.levelname, "service": _SERVICE}
        fields = getattr(record, "sentinel", {})
        if isinstance(fields, dict) and fields.get("event") in _EVENTS:
            for key, value in fields.items():
                if key in {"request_id", "correlation_id", "job_id"}:
                    payload[key] = _identifier(value)
                elif key == "route":
                    payload[key] = route(value)
                elif key == "method":
                    payload[key] = method(value)
                elif key in {"status", "duration_ms"} and type(value) in (int, float):
                    payload[key] = value
                elif key == "event" or (key in {"error_category", "model_version"} and isinstance(value, str)
                                       and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", value)):
                    payload[key] = value
        else:
            payload["event"] = "library_event"
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=True)


def configure(role):
    global _SERVICE
    if not enabled():
        return
    _SERVICE = role if role in {"api", "worker", "dispatcher"} else "backend"
    handler = logging.StreamHandler()
    handler.setFormatter(OperationalFormatter())
    requested = os.getenv("SENTINEL_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(handlers=[handler], level=getattr(logging, requested, logging.INFO), force=True)
    # Uvicorn's own access message includes a raw path. Its application logs inherit the safe formatter.
    logging.getLogger("uvicorn.access").disabled = True
    for name in ("uvicorn", "uvicorn.error", "celery", "kombu"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    try:
        _metrics()
    except (ImportError, OSError, ValueError):
        log("telemetry_unavailable", error_category="metrics_configuration")


def log(event, *, request_id=None, job_id=None, **fields):
    if enabled() and event in _EVENTS:
        context = CONTEXT.get()
        _LOG.info(event, extra={"sentinel": {"event": event, "request_id": _identifier(request_id),
                  "job_id": _identifier(job_id), "correlation_id": _identifier(job_id or context or request_id),
                  **fields}})


def configure_tracing():
    global _PROVIDER, _TRACER
    if not enabled() or os.getenv("SENTINEL_ENABLE_TRACING") != "1" or _PROVIDER is not None:
        return
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

        endpoint = os.environ["SENTINEL_OTLP_TRACES_ENDPOINT"]
        if not endpoint.startswith(("https://", "http://")):
            raise ValueError("Invalid trace endpoint")
        ratio = float(os.getenv("SENTINEL_TRACE_SAMPLE_RATIO", "0.1"))
        if not 0 <= ratio <= 1:
            raise ValueError("Invalid sampling ratio")
        provider = TracerProvider(resource=Resource.create({"service.name": f"sentinel-{_SERVICE}"}),
                                  sampler=ParentBased(TraceIdRatioBased(ratio)))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, timeout=1),
                                                       max_queue_size=512, max_export_batch_size=64,
                                                       export_timeout_millis=1000))
        _PROVIDER = provider
        _TRACER = provider.get_tracer("sentinel")
    except (ImportError, KeyError, ValueError, OSError):
        log("telemetry_unavailable", error_category="tracing_configuration")


def close():
    global _PROVIDER, _TRACER
    if _PROVIDER is not None:
        _PROVIDER.shutdown()
        _PROVIDER = _TRACER = None
    if os.getenv("PROMETHEUS_MULTIPROC_DIR") and enabled():
        try:
            from prometheus_client.multiprocess import mark_process_dead
            mark_process_dead(os.getpid())
        except (ImportError, OSError):
            pass


def outgoing_parent():
    if _TRACER is None:
        return None
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    carrier = {}
    TraceContextTextMapPropagator().inject(carrier)
    return trace_parent(carrier.get("traceparent"))


@contextmanager
def trace(name, *, parent=None):
    if _TRACER is None:
        yield None
        return
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    valid_parent = trace_parent(parent)
    context = TraceContextTextMapPropagator().extract({"traceparent": valid_parent}) if valid_parent else None
    # The SDK normally records exception messages. Callers only report fixed categories.
    with _TRACER.start_as_current_span(name, context=context, record_exception=False, set_status_on_exception=False) as span:
        yield span


@cache
def _metrics():
    from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

    registry = CollectorRegistry()
    buckets = (.001, .005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 15, 60, 180)
    return registry, {
        "http": Histogram("sentinel_http_request_seconds", "HTTP response duration.", ("method", "route", "status"),
                          buckets=buckets, registry=registry),
        "inflight": Gauge("sentinel_http_in_flight", "HTTP requests in flight.", registry=registry, multiprocess_mode="livesum"),
        "operation": Histogram("sentinel_operation_seconds", "Duration of an internal operation.",
                               ("component", "operation", "result"), buckets=buckets, registry=registry),
        "events": Counter("sentinel_events", "Operational and business event counts.", ("component", "event"), registry=registry),
        "pool": Gauge("sentinel_db_pool_checked_out", "Checked-out PostgreSQL connections.", registry=registry,
                      multiprocess_mode="livesum"),
        "worker": Gauge("sentinel_worker_heartbeat_timestamp_seconds", "Latest Celery heartbeat timestamp.",
                        registry=registry, multiprocess_mode="livemax"),
    }


def metric(key, method_name, *args, labels=()):
    if enabled():
        try:
            _, metrics = _metrics()
            item = metrics[key].labels(*labels) if labels else metrics[key]
            getattr(item, method_name)(*args)
        except (ImportError, OSError, ValueError):
            pass


def count(component, event):
    if event in _BUSINESS.get(component, ()):
        metric("events", "inc", labels=(component, event))


def observe(component, name, result, seconds):
    if name in _GROUPS.get(component, ()) and result in {"ok", "error", "conflict", "denied", "limited"}:
        metric("operation", "observe", seconds, labels=(component, name, result))


@contextmanager
def operation(component, name):
    if not enabled() or name not in _GROUPS.get(component, ()):
        yield
        return
    start = perf_counter()
    result = "ok"
    with trace(f"{component}.{name}") as span:
        try:
            yield
        except Exception as error:
            result = {401: "denied", 403: "denied", 409: "conflict", 429: "limited"}.get(
                getattr(error, "status_code", None), "error")
            raise
        finally:
            if span is not None:
                span.set_attribute("sentinel.result", result)
            observe(component, name, result, perf_counter() - start)


def tracked(component, name):
    def decorate(function):
        @wraps(function)
        def measured(*args, **kwargs):
            with operation(component, name):
                return function(*args, **kwargs)
        return measured
    return decorate


def exposition():
    from prometheus_client import CollectorRegistry, generate_latest, multiprocess
    from prometheus_client.multiprocess import mark_process_dead

    directory = os.getenv("PROMETHEUS_MULTIPROC_DIR")
    if not directory:
        return generate_latest(_metrics()[0])
    # All writers in this deployment share one Linux PID namespace.
    if Path("/proc/self").exists():
        for path in Path(directory).glob("gauge_live*_*"):
            pid = path.stem.rsplit("_", 1)[-1]
            if pid.isdecimal() and not Path("/proc", pid).exists():
                mark_process_dead(int(pid))
    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry)
    return generate_latest(registry)
