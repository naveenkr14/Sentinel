"""Bounded Redis clients for isolated quota and cache workloads."""

import hashlib
import os
import re
from pathlib import Path
from threading import Lock
from urllib.parse import unquote, urlsplit

from app import config
from app.infrastructure import telemetry


class RedisUnavailable(RuntimeError):
    """An opted-in Redis workload cannot access its server."""


_clients = {}
_client_lock = Lock()


def enabled(flag):
    return not (config.DEMO_DATA or config.HOSTED_DEMO or config.LOCAL_PREVIEW) and os.getenv(flag) == "1"


def namespace():
    value = os.getenv("SENTINEL_INFRA_NAMESPACE", "")
    if re.fullmatch(r"[a-z0-9][a-z0-9_-]{2,47}", value) is None:
        raise RedisUnavailable("Set SENTINEL_INFRA_NAMESPACE uniquely for this environment and database")
    if config.STORAGE_BACKEND == "postgresql":
        # The API and Docker worker reach the same database through different host names.
        try:
            database = unquote(urlsplit(config.DATABASE_URL).path)
        except ValueError:
            raise RedisUnavailable("The PostgreSQL namespace requires a valid database URL") from None
    else:
        database = os.path.normcase(str(Path(config.DATABASE_PATH).absolute()))
    database_hash = digest(f"{config.STORAGE_BACKEND}:{database}".encode())[:16]
    return f"sentinel:{value}:{database_hash}"


def url(purpose):
    value = os.getenv(f"SENTINEL_{purpose.upper()}_REDIS_URL", "")
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"redis", "rediss"} and parsed.hostname and parsed.password and not parsed.query:
            return value
    except ValueError:
        pass
    raise RedisUnavailable(f"Configure an authenticated Redis URL for {purpose}")


def _client(url, timeout, connections):
    try:
        from redis import Redis
        from redis.backoff import NoBackoff
        from redis.retry import Retry
    except ImportError:
        raise RedisUnavailable("Install backend/requirements-background.txt") from None
    key = url, timeout, connections
    with _client_lock:
        if key not in _clients:
            _clients[key] = Redis.from_url(
                url, socket_timeout=timeout, socket_connect_timeout=timeout, max_connections=connections,
                health_check_interval=15, retry=Retry(NoBackoff(), 0), decode_responses=False,
            )
        return _clients[key]


def call(purpose, method, *args, **kwargs):
    with telemetry.operation("redis", purpose):
        return _call(purpose, method, *args, **kwargs)


def _call(purpose, method, *args, **kwargs):
    try:
        from redis.exceptions import RedisError
    except ImportError:
        raise RedisUnavailable("Install backend/requirements-background.txt") from None
    try:
        timeout = float(os.getenv("SENTINEL_REDIS_TIMEOUT_SECONDS", "0.5"))
        connections = int(os.getenv("SENTINEL_REDIS_MAX_CONNECTIONS", "16"))
        if not 0.05 <= timeout <= 5 or not 1 <= connections <= 64:
            raise ValueError
        client = _client(url(purpose), timeout, connections)
        return getattr(client, method)(*args, **kwargs)
    except (RedisError, OSError, ValueError):
        raise RedisUnavailable(f"Redis {purpose} unavailable") from None


def close():
    with _client_lock:
        clients = list(_clients.values())
        _clients.clear()
    for client in clients:
        client.close()


def digest(value):
    return hashlib.sha256(value).hexdigest()
