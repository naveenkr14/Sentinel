"""Run a disposable Linux Celery worker on the local rehearsal network."""

import os
import subprocess
from contextlib import contextmanager
from time import monotonic, sleep
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4


def _internal_url(value, server):
    parsed = urlsplit(value)
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.query:
        raise ValueError("Use authenticated loopback-only rehearsal URLs")
    return urlunsplit(parsed._replace(netloc=parsed.netloc.rsplit("@", 1)[0] + "@" + server))


@contextmanager
def linux_worker(network, database, broker, *, crash_after_first=False):
    environment = {
        "SENTINEL_DATABASE_URL": _internal_url(database, "postgres:5432"),
        "SENTINEL_BROKER_REDIS_URL": _internal_url(broker, "redis-broker:6379"),
        "SENTINEL_INFRA_NAMESPACE": os.environ["SENTINEL_INFRA_NAMESPACE"],
        "SENTINEL_ENABLE_BACKGROUND_JOBS": "1", "SENTINEL_ENABLE_INGESTION": "1",
        "SENTINEL_STORAGE_BACKEND": "postgresql", "SENTINEL_POSTGRES_POOL_SIZE": "2",
        "SENTINEL_POSTGRES_MAX_OVERFLOW": "0",
    }
    name = "sentinel-p8-test-" + uuid4().hex[:12]
    arguments = ["docker", "run", "-d", "--rm", "--network", network, "--name", name]
    for variable in environment:
        arguments.extend(("--env", variable))
    command = ["python", "-m", "app.jobs.worker", "worker"]
    if crash_after_first:
        command = ["python", "-c", """
import os
import sys
from app.jobs import work, worker
original = work._batch_item
def crash_once(job, item):
    original(job, item)
    if job['attempts'] == 1:
        os._exit(7)
work._batch_item = crash_once
sys.argv = ['worker', 'worker']
raise SystemExit(worker.main())
"""]
    subprocess.run(arguments + ["sentinel-background:phase8", *command],
                   env={**os.environ, **environment}, check=True, capture_output=True, timeout=60)
    try:
        yield name
    except Exception:
        result = subprocess.run(["docker", "logs", "--tail", "25", name], capture_output=True, text=True, timeout=15)
        print(result.stdout, result.stderr)
        raise
    finally:
        subprocess.run(["docker", "stop", "-t", "15", name], capture_output=True, timeout=30)


def wait_until(predicate, seconds=45, *, interval=.15):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        value = predicate()
        if value:
            return value
        sleep(interval)
    raise AssertionError("The background rehearsal did not reach its expected state")


def worker_ready(name):
    return subprocess.run(["docker", "exec", name, "python", "-m", "app.jobs.worker", "health"],
                          capture_output=True, timeout=15).returncode == 0
