"""Compare both stores on the Phase 4 fictional scoring workload."""

import argparse
import json
import logging
import os
import platform
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from sqlalchemy import event, text

from app import storage
from app.api import routes_score
from app.config import METRICS_PATH
from app.models.schemas import RuleResult, ScoreResponse
from app.risk.classifier import Classifier
from app.risk.runtime import RuntimeModel
from app.storage.postgres import MERCHANT_HISTORY_SQL, PostgresStore
from benchmarks.pg_rehearsal import disposable_database
from benchmarks.scoring import ConstantModel, MERCHANT, ORIGIN, run as sqlite_run, summary, transaction


def seed_postgres(engine, size):
    item = transaction(0, MERCHANT)
    example = ScoreResponse(
        **item.model_dump(include={"transaction_id", "merchant_id", "amount", "timestamp", "currency", "is_disputed"}),
        model_probability=0.4, risk_score=40, threshold=0.62, review_threshold=0.30,
        decision="REVIEW", reason="Fictional benchmark", rules=RuleResult(),
    )
    with engine.begin() as connection:
        connection.execute(text("""
            WITH sample AS (
                SELECT 'seed-' || i AS id, 'merchant-' || (i % 100) AS merchant, 10 + i % 137 AS amount,
                       :origin + i * interval '1 second' AS stamp, i
                FROM generate_series(0, :last) AS g(i)
            ), payload AS (
                SELECT *, jsonb_build_object('transaction_id', id, 'merchant_id', merchant,
                                             'amount', amount, 'timestamp', stamp) AS fields
                FROM sample
            )
            INSERT INTO public.transactions(transaction_id, transaction_payload, score_payload, model_probability,
                                            risk_score, decision, model_version, rule_results, created_at, updated_at)
            SELECT id, CAST(CAST(:transaction AS jsonb) || fields || jsonb_build_object('Time', i) AS text),
                CAST(CAST(:score AS jsonb) || fields AS text), 0.4, 40, 'REVIEW', 'benchmark', :rules, stamp, stamp
            FROM payload
        """), dict(origin=ORIGIN, last=size - 1, transaction=item.model_dump_json(),
                   score=example.model_dump_json(), rules=example.rules.model_dump_json()))
        connection.execute(text("ANALYZE public.transactions"))


def postgres_run(raw_url, size, samples, parallel):
    with disposable_database(raw_url) as (url, engine):
        seed_postgres(engine, size)
        store = PostgresStore(url)
        try:
            return measure_postgres(store, size, samples, parallel)
        finally:
            store.engine.dispose()


def measure_postgres(store, size, samples, parallel):
    local = threading.local()
    seen_connections = set()
    peak_checkouts = 0
    mutex = threading.Lock()

    @event.listens_for(store.engine, "checkout")
    def checkout(_connection, record, _proxy):
        nonlocal peak_checkouts
        with mutex:
            seen_connections.add(id(record))
            peak_checkouts = max(peak_checkouts, store.engine.pool.checkedout())

    @event.listens_for(store.engine, "before_cursor_execute")
    def count_statement(*_args):
        local.count = getattr(local, "count", 0) + 1

    def history(merchant):
        started = time.perf_counter()
        result = store.list_merchant_history(merchant)
        local.history = (time.perf_counter() - started) * 1000
        return result

    def score(index):
        item = transaction(size + index, MERCHANT)
        local.count = 0
        started = time.perf_counter()
        routes_score.score(item)
        return (1000 * (time.perf_counter() - started), local.history, local.count)

    classifier = Classifier(model=ConstantModel(), model_version="benchmark")
    report = json.loads(METRICS_PATH.read_text(encoding="utf-8"))
    with (
        patch.object(storage, "active_store", return_value=store),
        patch.object(routes_score, "list_merchant_history", side_effect=history),
        patch.object(routes_score, "DEMO_DATA", False),
        patch.object(routes_score, "runtime_model", RuntimeModel.from_sources(classifier, report)),
    ):
        score(0)
        serial = [score(index) for index in range(1, samples + 1)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            concurrent = list(pool.map(score, range(samples + 1, samples + parallel + 1)))
        score(samples + parallel + 1)  # Match the extra sample in the SQLite harness.

    parameters = {"merchant_id": MERCHANT}
    with store.engine.connect() as connection:
        sql = text(MERCHANT_HISTORY_SQL)
        plan = [row[0] for row in connection.execute(text("EXPLAIN (ANALYZE, BUFFERS) " + MERCHANT_HISTORY_SQL), parameters)]
        rows = len(connection.execute(sql, parameters).all())
        version = connection.exec_driver_sql("SHOW server_version").scalar_one()
        sql_times = []
        for _ in range(samples):
            started = time.perf_counter()
            connection.execute(sql, parameters).all()
            sql_times.append((time.perf_counter() - started) * 1000)
    return {
        "seed_rows": size, "server_version": version, "scoring_ms": summary([point[0] for point in serial]),
        "history_ms": summary([point[1] for point in serial]), "sql_fetch_ms": summary(sql_times),
        "application_sql_statements": sorted({point[2] for point in serial}),
        "two_worker_scoring_ms": summary([point[0] for point in concurrent]),
        "history_rows_after_requests": rows, "history_query_plan": plan,
        "pool_connections_observed": len(seen_connections), "pool_peak_checked_out": peak_checkouts,
        "pool_checked_out_after": store.engine.pool.checkedout(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[1000, 10000, 100000])
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--parallel", type=int, default=6)
    args = parser.parse_args()
    url = os.getenv("SENTINEL_POSTGRES_TEST_URL")
    if not url:
        parser.error("Set SENTINEL_POSTGRES_TEST_URL to a dedicated loopback rehearsal server")
    logging.disable(logging.CRITICAL)
    result = {
        "platform": platform.platform(), "python": platform.python_version(),
        "samples": args.samples, "parallel_samples": args.parallel,
        "sqlite": [sqlite_run(size, args.samples, args.parallel) for size in args.sizes],
        "postgresql": [postgres_run(url, size, args.samples, args.parallel) for size in args.sizes],
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
