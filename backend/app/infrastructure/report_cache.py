"""Optional cache-aside for the encoded, non-sensitive static metrics report."""

import json
from collections import Counter
from threading import Lock

from app.infrastructure import redis_support as redis
from app.infrastructure import telemetry

TTL_SECONDS = 300
MAX_REPORT_BYTES = 128 * 1024
_diagnostics = Counter()
_lock = Lock()


def _count(outcome):
    telemetry.count("redis", outcome)
    with _lock:
        _diagnostics[outcome] += 1


def diagnostics():
    with _lock:
        return dict(_diagnostics)


def report_bytes(report):
    # Limit cache contents to the two published numerical series. Other report
    # fields can include local provenance such as the dataset path.
    series = {"pr_curve": report.pr_curve, "cost_table": report.cost_table}
    try:
        authoritative = json.dumps(series, separators=(",", ":"), allow_nan=False).encode()
    except ValueError:
        return report.model_dump_json().encode()
    if len(authoritative) > MAX_REPORT_BYTES:
        return report.model_dump_json().encode()
    checksum = redis.digest(authoritative)
    try:
        key = f"{redis.namespace()}:cache:metrics:v1:{checksum}"
        existing = redis.call("cache", "get", key)
        if existing is not None and len(existing) <= MAX_REPORT_BYTES and redis.digest(existing) == checksum:
            _count("hit")
            return report.model_copy(update=json.loads(existing)).model_dump_json().encode()
        _count("miss")
        redis.call("cache", "set", key, authoritative, ex=TTL_SECONDS)
    except redis.RedisUnavailable:
        _count("unavailable")
    return report.model_dump_json().encode()
