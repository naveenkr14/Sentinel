"""Run with PYTHONPATH=backend. Measures scoring against disposable fictional data."""

import argparse
import json
import logging
import os
import platform
import sqlite3
import statistics
import threading
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.api import routes_score
from app.models import db
from app.models.schemas import RuleResult, ScoreResponse, Transaction
from app.risk.classifier import Classifier


ORIGIN = datetime(2026, 1, 1, tzinfo=UTC)
LEGACY_SQL = """SELECT transaction_payload, score_payload, evidence_case_id, created_at, updated_at
                FROM transactions ORDER BY created_at DESC, transaction_id"""
MERCHANT = "merchant-0"
thread = threading.local()


class ConstantModel:
    def predict_proba(self, _frame):
        return [[0.6, 0.4]]


def transaction(index, merchant):
    return Transaction(
        transaction_id=f"seed-{index}", merchant_id=merchant, amount=10 + index % 137,
        timestamp=ORIGIN + timedelta(seconds=index), Time=float(index),
        **{f"V{i}": 0.0 for i in range(1, 29)},
    )


def seed(path, size):
    db.init_db(path)

    def records():
        for index in range(size):
            item = transaction(index, f"merchant-{index % 100}")
            score = ScoreResponse(
                **item.model_dump(include={"transaction_id", "merchant_id", "amount", "timestamp", "currency", "is_disputed"}),
                model_probability=0.4, risk_score=40, threshold=0.62, review_threshold=0.30,
                decision="REVIEW", reason="Fictional benchmark", rules=RuleResult(),
            )
            stamp = item.timestamp.isoformat()
            yield (item.transaction_id, item.model_dump_json(), 0.4, 40, "REVIEW", "benchmark",
                   score.rules.model_dump_json(), score.model_dump_json(), stamp, stamp)

    with db._connect(path) as connection:
        connection.executemany(
            """INSERT INTO transactions(transaction_id, transaction_payload, model_probability, risk_score,
                 decision, model_version, rule_results, score_payload, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", records(),
        )


def summary(values):
    ordered = sorted(values)
    return {
        "median": round(statistics.median(values), 3),
        "p95": round(ordered[(95 * len(ordered) + 99) // 100 - 1], 3),
    }


def run(size, samples, parallel):
    with TemporaryDirectory() as directory:
        path = Path(directory) / "benchmark.sqlite3"
        seed(path, size)
        history_name = "list_merchant_history" if hasattr(routes_score, "list_merchant_history") else "list_transaction_inputs"
        history = getattr(routes_score, history_name)
        sql = getattr(db, "_MERCHANT_HISTORY_SQL", LEGACY_SQL)
        parameters = (MERCHANT,) if history_name == "list_merchant_history" else ()
        connect = sqlite3.connect
        predict = Classifier.predict_probability

        def trace_connect(*args, **kwargs):
            connection = connect(*args, **kwargs)
            connection.set_trace_callback(lambda _: setattr(thread, "statements", getattr(thread, "statements", 0) + 1))
            return connection

        def time_history(*args, **kwargs):
            started = time.perf_counter()
            result = history(*args, **kwargs)
            thread.history = (time.perf_counter() - started) * 1000
            return result

        def time_model(self, *args, **kwargs):
            started = time.perf_counter()
            result = predict(self, *args, **kwargs)
            thread.inference = (time.perf_counter() - started) * 1000
            return result

        def score(index):
            item = transaction(size + index, MERCHANT)
            thread.statements = 0
            started = time.perf_counter()
            routes_score.score(item)
            return ((time.perf_counter() - started) * 1000, thread.history, thread.inference, thread.statements)

        classifier = Classifier(model=ConstantModel(), model_version="benchmark")
        if hasattr(routes_score, "runtime_model"):
            from app.config import METRICS_PATH
            from app.risk.runtime import RuntimeModel
            report = json.loads(METRICS_PATH.read_text(encoding="utf-8")) if METRICS_PATH.is_file() else {}
            model_patch = patch.object(routes_score, "runtime_model", RuntimeModel.from_sources(classifier, report))
        else:
            model_patch = patch.object(routes_score, "classifier", classifier)

        with (
            patch.object(db, "DATABASE_PATH", path),
            patch.object(routes_score, "DEMO_DATA", False),
            model_patch,
            patch.object(sqlite3, "connect", trace_connect),
            patch.object(routes_score, history_name, time_history),
            patch.object(Classifier, "predict_probability", time_model),
        ):
            score(0)
            sequential = [score(index) for index in range(1, samples + 1)]
            with ThreadPoolExecutor(max_workers=2) as executor:
                concurrent = list(executor.map(score, range(samples + 1, samples + parallel + 1)))
            tracemalloc.start()
            score(samples + parallel + 1)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()

        with db._connect(path) as connection:
            plan = [row[3] for row in connection.execute("EXPLAIN QUERY PLAN " + sql, parameters)]
            returned_rows = len(connection.execute(sql, parameters).fetchall())
            sql_times = []
            for _ in range(samples):
                started = time.perf_counter()
                connection.execute(sql, parameters).fetchall()
                sql_times.append((time.perf_counter() - started) * 1000)
        return {
            "seed_rows": size,
            "scoring_ms": summary([result[0] for result in sequential]),
            "history_ms": summary([result[1] for result in sequential]),
            "model_fixture_ms": summary([result[2] for result in sequential]),
            "sql_fetch_ms": summary(sql_times),
            "sql_statements": sorted({result[3] for result in sequential}),
            "two_worker_scoring_ms": summary([result[0] for result in concurrent]),
            "peak_traced_python_mib": round(peak / 1024 ** 2, 3),
            "history_rows_after_requests": returned_rows,
            "history_query_plan": plan,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[1000, 10000, 100000])
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--parallel", type=int, default=6)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    print(json.dumps({
        "platform": platform.platform(), "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
        "logical_cpus": os.cpu_count(), "samples": args.samples, "parallel_samples": args.parallel,
        "runs": [run(size, args.samples, args.parallel) for size in args.sizes],
    }, indent=2))


if __name__ == "__main__":
    main()
