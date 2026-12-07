"""Compare synchronous and queued fictional batches in a disposable local database."""

import argparse
import json
import os
import platform
import statistics
from collections import Counter
from datetime import UTC, datetime
from threading import Event, Lock, Thread
from time import perf_counter
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import event, text

from app import config, storage
from app.api import routes_score
from app.infrastructure import redis_support, report_cache
from app.ingestion import credentials
from app.jobs import outbox
from app.jobs.worker import TASK, create_app
from app.main import app
from app.risk.runtime import RuntimeModel
from app.security.admin import Operator
from app.security.passwords import hash_password
from benchmarks.background_runtime import linux_worker, wait_until, worker_ready
from benchmarks.pg_rehearsal import disposable_database
from scripts.simulate_transactions import generate

PATH = "/api/v1/ingestion/batch"


def summary(values):
    return {"samples": len(values), "median_ms": round(statistics.median(values), 3),
            "p95_ms": round(statistics.quantiles(values, n=100, method="inclusive")[94], 3)}


def sample(operation, count):
    durations = []
    for _ in range(count):
        start = perf_counter()
        operation()
        durations.append((perf_counter() - start) * 1000)
    return summary(durations)


def fictional_batches(count, size):
    settings = SimpleNamespace(
        seed=817, merchants="fictional-market,fictional-books", count=count * size, burst_size=3, burst_interval=12,
        start=datetime(2026, 1, 1, tzinfo=UTC), min_amount=5, max_amount=250,
        conflict_every=0, duplicate_every=0, invalid_every=0,
    )
    rows = list(generate(settings))
    return [rows[index:index + size] for index in range(0, len(rows), size)]


def benchmark_metrics_api(client, password):
    csrf = client.get("/api/v1/auth/csrf").json()["csrf_token"]
    client.post("/api/v1/auth/login", json={"username": "bench@example.invalid", "password": password},
                headers={"X-CSRF-Token": csrf}).raise_for_status()
    path = "/api/v1/metrics"
    baseline = client.get(path)
    baseline.raise_for_status()
    count = 50
    local = sample(lambda: client.get(path).raise_for_status(), count)
    os.environ["SENTINEL_ENABLE_REDIS_CACHE"] = "1"
    try:
        cached = client.get(path)
        cached.raise_for_status()
        assert cached.json() == baseline.json()
        shared = sample(lambda: client.get(path).raise_for_status(), count)
    finally:
        os.environ["SENTINEL_ENABLE_REDIS_CACHE"] = "0"
    return {"uncached_authenticated_http": local, "cached_authenticated_http": shared}


def isolated_payload(items, label):
    return {"transactions": [{**row, "transaction_id": label + row["transaction_id"],
                              "merchant_id": label + row["merchant_id"]} for row in items]}


def benchmark(client, headers, batches, engine, pool):
    observations = {metric: [] for metric in ("sync", "accept", "queue_wait", "worker", "end_to_end")}
    failures = Counter()
    peak_server_connections = 0
    sync_elapsed, async_elapsed = 0., 0.
    for index, items in enumerate(batches):
        start = perf_counter()
        response = client.post(PATH, headers=headers, json=isolated_payload(items, "sync-"))
        sync_seconds = perf_counter() - start
        response.raise_for_status()
        sync_results = response.json()["results"]
        assert all(item["status"] == 200 for item in sync_results)
        start = perf_counter()
        response = client.post(PATH + "/async", headers={**headers, "Idempotency-Key": f"bench-{index}"},
                               json=isolated_payload(items, "async-"))
        accept_seconds = perf_counter() - start
        assert response.status_code == 202, response.text
        location = response.headers["Location"]

        def completed():
            response = client.get(location, headers=headers)
            response.raise_for_status()
            job = response.json()
            return job if job["status"] in {"SUCCEEDED", "PARTIALLY_SUCCEEDED", "FAILED"} else None

        job = wait_until(completed, seconds=45, interval=.05)
        end_seconds = perf_counter() - start
        assert job["status"] == "SUCCEEDED", job["error"]
        for synchronous, queued in zip(sync_results, job["results"], strict=True):
            expected, actual = synchronous["score"], queued["score"]
            for key in ("amount", "decision", "rules", "model_version"):
                assert expected[key] == actual[key]
            assert abs(expected["model_probability"] - actual["model_probability"]) < 1e-9
        times = {field: datetime.fromisoformat(job[field]) for field in ("submitted_at", "started_at", "completed_at")}
        if index:
            sync_elapsed += sync_seconds
            async_elapsed += end_seconds
            observations["sync"].append(sync_seconds * 1000)
            observations["accept"].append(accept_seconds * 1000)
            observations["end_to_end"].append(end_seconds * 1000)
            observations["queue_wait"].append((times["started_at"] - times["submitted_at"]).total_seconds() * 1000)
            observations["worker"].append((times["completed_at"] - times["started_at"]).total_seconds() * 1000)
            failures["retries"] += job["attempts"] - 1
            failures["failed"] += job["status"] != "SUCCEEDED"
            with engine.connect() as conn:
                count = conn.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"))
            peak_server_connections = max(peak_server_connections, count)
    sync_count = len(batches) - 1
    return {**{key: summary(values) for key, values in observations.items()},
            "serial_completed_batches_per_second": {"sync": round(sync_count / sync_elapsed, 2),
                                                     "async": round(sync_count / async_elapsed, 2)},
            "retries_and_failures": dict(failures), "api_and_dispatcher_peak_checked_out": pool["peak"],
            "sampled_postgres_sessions_including_monitor": peak_server_connections}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=24)
    parser.add_argument("--batch-size", type=int, default=5)
    args = parser.parse_args()
    if not 2 <= args.jobs <= 40 or not 1 <= args.batch_size <= 10:
        parser.error("Use 2–40 jobs and 1–10 fictional records per batch")
    if config.DEMO_DATA or config.HOSTED_DEMO or config.LOCAL_PREVIEW:
        parser.error("Use an isolated authenticated rehearsal environment")
    os.environ.update(SENTINEL_ENABLE_BACKGROUND_JOBS="1", SENTINEL_ENABLE_REDIS_QUOTA="0",
                      SENTINEL_ENABLE_REDIS_CACHE="0", SENTINEL_INFRA_NAMESPACE="bench-" + uuid4().hex)
    config.INGESTION_ENABLED = True
    report = routes_score.runtime_model = RuntimeModel.load(config.ARTIFACT_DIR / "sentinel-lgbm-ulb-v2.pkl", config.METRICS_PATH)
    assert report.classifier.is_trained
    samples = 200
    cache_diagnostics_before = report_cache.diagnostics()
    cache_latency = {"local_serialization": sample(lambda: report.report.model_dump_json(), samples),
                     "redis_cache_aside": sample(lambda: report_cache.report_bytes(report.report), samples)}
    cache_diagnostics_after = report_cache.diagnostics()
    cache_latency["outcomes"] = {key: value - cache_diagnostics_before.get(key, 0)
                                 for key, value in cache_diagnostics_after.items()}
    cache_latency["redis_ping"] = sample(lambda: redis_support.call("cache", "ping"), samples)
    with disposable_database(os.environ["SENTINEL_POSTGRES_TEST_URL"]) as (url, engine):
        config.STORAGE_BACKEND = "postgresql"
        config.DATABASE_URL = url.render_as_string(hide_password=False)
        network = os.environ["SENTINEL_TEST_DOCKER_NETWORK"]
        broker = os.environ["SENTINEL_BROKER_REDIS_URL"]
        pool = Counter()
        pool_lock = Lock()

        @event.listens_for(storage.active_store().engine, "checkout")
        def checkout(*_):
            with pool_lock:
                pool["live"] += 1
                pool["peak"] = max(pool["peak"], pool["live"])

        @event.listens_for(storage.active_store().engine, "checkin")
        def checkin(*_):
            with pool_lock:
                pool["live"] -= 1

        with TestClient(app) as client, linux_worker(network, config.DATABASE_URL, broker) as worker, create_app() as celery:
            password = uuid4().hex
            operator_hash = hash_password(password)
            user = storage.create_user("bench@example.invalid", operator_hash, "ADMIN")
            credential = credentials.create(Operator(user["id"], operator_hash), "benchmark", [credentials.BATCH], 1)
            headers = {"Authorization": "Bearer " + credential["key"]}
            wait_until(lambda: worker_ready(worker))
            cache_latency.update(benchmark_metrics_api(client, password))
            stop = Event()
            dispatch_counts = Counter()

            def dispatch():
                while not stop.is_set():
                    dispatch_counts.update(outbox.dispatch(lambda key: celery.send_task(TASK, args=[key], retry=False)))
                    stop.wait(.25)

            thread = Thread(target=dispatch)
            thread.start()
            try:
                result = benchmark(client, headers, fictional_batches(args.jobs + 1, args.batch_size), engine, pool)
            finally:
                stop.set()
                thread.join()
            result["outbox"] = dict(dispatch_counts)
    print(json.dumps({"host": platform.platform(), "logical_cpus": os.cpu_count(),
                      "batch_size": args.batch_size, "worker_processes": 1, "dispatcher_poll_ms": 250,
                      "cache": cache_latency, "batches": result}, indent=2))


if __name__ == "__main__":
    main()
