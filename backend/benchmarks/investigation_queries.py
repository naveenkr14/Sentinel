"""Measure bounded case and audit queries using identical disposable fixtures."""

import argparse
import json
import os
import platform
import statistics
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from uuid import uuid4

from app import config, storage
from app.investigations.access import utc_text
from app.models import db
from app.models.schemas import RuleResult, ScoreResponse, Transaction
from app.security.passwords import hash_password
from app.security.persistence import security_write
from benchmarks.pg_rehearsal import disposable_database
from scripts.simulate_investigation import fictional_transaction

CASES_BY_STATUS = """SELECT * FROM investigation_cases WHERE status = :status
    ORDER BY created_at DESC, id DESC LIMIT :limit"""
VISIBLE_CASES = """SELECT * FROM investigation_cases WHERE (created_by = :viewer OR assigned_to = :viewer)
    ORDER BY created_at DESC, id DESC LIMIT :limit"""
AUDIT_PAGE = """SELECT e.*, n.content AS note_content, n.created_at AS note_at, n.author_id AS note_author
    FROM investigation_events e LEFT JOIN investigation_notes n ON n.id = e.note_id
    WHERE e.case_id = :id AND e.version > :after ORDER BY e.version LIMIT :limit"""


def insert_many(tx, table, rows):
    columns = tuple(rows[0])
    sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join(':' + key for key in columns)})"
    if tx.postgres:
        tx.connection.execute(tx.statement(sql), rows)
    else:
        tx.connection.executemany(sql, rows)


def fixture(count):
    password_hash = hash_password(uuid4().hex)
    supervisor = storage.create_user("fixture-admin@example.invalid", password_hash, "ADMIN")["id"]
    analysts = [storage.create_user(f"fixture-{index}@example.invalid", password_hash, "ANALYST")["id"]
                for index in range(64)]
    transactions, cases, links, audits, notes = [], [], [], [], []
    base = datetime(2026, 1, 1, tzinfo=UTC)
    selected_case = None
    with security_write() as tx:
        for index in range(count):
            identifier = f"{index + 1:032x}"
            transaction_id = f"FICTIONAL-P9-{index + 1}"
            analyst = analysts[index % len(analysts)]
            moment = base + timedelta(minutes=index)
            timestamp = utc_text(moment)
            transaction = Transaction.model_validate(fictional_transaction(transaction_id))
            score = ScoreResponse(transaction_id=transaction_id, merchant_id=transaction.merchant_id,
                                  amount=transaction.amount, timestamp=transaction.timestamp, currency="USD",
                                  is_disputed=True, model_probability=.18, risk_score=18, threshold=.5,
                                  decision="REVIEW", reason="Fictional query fixture", rules=RuleResult())
            time_value = tx.timestamp(moment)
            transactions.append(dict(transaction_id=transaction_id,
                                     transaction_payload=transaction.model_dump_json(), score_payload=score.model_dump_json(),
                                     model_probability=.18, risk_score=18, decision="REVIEW",
                                     rule_results=score.rules.model_dump_json(), created_at=time_value, updated_at=time_value))
            events = [("CASE_CREATED", None, "OPEN", analyst, "FRAUD_ANALYST", None)]
            if index % 4 != 0:
                events.append(("CASE_ASSIGNED", "OPEN", "ASSIGNED", supervisor, "ADMIN", None))
            if index % 4 == 1:
                selected_case = identifier
                events.append(("INVESTIGATION_STARTED", "ASSIGNED", "IN_PROGRESS", analyst, "FRAUD_ANALYST", None))
                for item in range(40):
                    note_id = f"{index * 40 + item + 1:032x}"
                    notes.append(dict(id=note_id, case_id=identifier, author_id=analyst, created_at=timestamp,
                                      content=f"Fictional investigation observation {item + 1}."))
                    events.append(("NOTE_ADDED", "IN_PROGRESS", "IN_PROGRESS", analyst, "FRAUD_ANALYST", note_id))
            cases.append(dict(id=identifier, primary_transaction_id=transaction_id, title="Fictional review",
                              reason="Investigate a fictional example", priority="HIGH" if index % 3 == 0 else "NORMAL",
                              status=events[-1][2], created_by=analyst, assigned_to=analyst if len(events) > 1 else None,
                              created_at=timestamp, updated_at=timestamp, version=len(events)))
            links.append(dict(case_id=identifier, transaction_id=transaction_id))
            for version, (name, previous, status, actor, role, note_id) in enumerate(events, start=1):
                audits.append(dict(id=f"{len(audits) + 1:032x}", case_id=identifier, version=version, event_type=name,
                                   actor_id=actor, actor_role=role, occurred_at=timestamp, previous_status=previous,
                                   new_status=status, request_id=f"fixture-{index}-{version}", metadata="{}", note_id=note_id))
        for table, rows in (("transactions", transactions), ("investigation_cases", cases),
                            ("investigation_transactions", links), ("investigation_notes", notes),
                            ("investigation_events", audits)):
            insert_many(tx, table, rows)
        for table in ("investigation_cases", "investigation_events", "investigation_notes"):
            tx.execute("ANALYZE " + table)
    return selected_case, analysts[1], len(audits)


def measure(tx, sql, params, samples):
    prefix = "EXPLAIN (ANALYZE, BUFFERS)" if tx.postgres else "EXPLAIN QUERY PLAN"
    plan = [str(row[0] if tx.postgres else row[3]) for row in tx.execute(prefix + " " + sql, **params).fetchall()]
    for _ in range(10):
        tx.execute(sql, **params).fetchall()
    elapsed = []
    for _ in range(samples):
        start = perf_counter_ns()
        rows = tx.execute(sql, **params).fetchall()
        elapsed.append((perf_counter_ns() - start) / 1_000_000)
    return {"median_ms": round(statistics.median(elapsed), 3),
            "p95_ms": round(statistics.quantiles(elapsed, n=100, method="inclusive")[94], 3),
            "rows": len(rows), "plan": plan}


def benchmark(count, samples):
    storage.init_db()
    case_id, viewer, audit_count = fixture(count)
    with security_write(read_only=True) as tx:
        tests = (
            ("status_page", CASES_BY_STATUS, {"status": "IN_PROGRESS", "limit": 31}),
            ("analyst_page", VISIBLE_CASES, {"viewer": viewer, "limit": 31}),
            ("audit_page", AUDIT_PAGE, {"id": case_id, "after": 5, "limit": 21}),
        )
        return {"audit_events": audit_count, **{key: measure(tx, sql, params, samples) for key, sql, params in tests}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=1200)
    parser.add_argument("--samples", type=int, default=100)
    args = parser.parse_args()
    if not 40 <= args.cases <= 4000 or not 20 <= args.samples <= 500:
        parser.error("Use 40–4,000 cases and 20–500 iterations per query")
    url = os.getenv("SENTINEL_POSTGRES_TEST_URL")
    if not url or config.DEMO_DATA or config.HOSTED_DEMO or config.LOCAL_PREVIEW:
        parser.error("Set a loopback rehearsal PostgreSQL URL in an isolated authenticated environment")
    with TemporaryDirectory(prefix="sentinel-p9-query-") as scratch:
        config.STORAGE_BACKEND = "sqlite"
        db.DATABASE_PATH = Path(scratch) / "queries.sqlite3"
        sqlite = benchmark(args.cases, args.samples)
    with disposable_database(url) as (destination, _):
        config.STORAGE_BACKEND = "postgresql"
        config.DATABASE_URL = destination.render_as_string(hide_password=False)
        try:
            postgres = benchmark(args.cases, args.samples)
        finally:
            storage.dispose()
    print(json.dumps({"host": platform.platform(), "cases": args.cases, "samples": args.samples,
                      "sqlite": sqlite, "postgresql": postgres}, indent=2))


if __name__ == "__main__":
    main()
