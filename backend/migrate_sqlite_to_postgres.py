"""Rehearse or explicitly copy a SQLite v4–v8 snapshot into a fresh Sentinel PostgreSQL database."""

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import DATABASE_URL
from app.investigation_schema import CASE_TABLES
from app.models.db import DatabaseError
from app.models.schemas import EvidencePacket, RuleResult, ScoreResponse, Transaction
from app.security.policy import effective_role
from app.storage.postgres import TABLES, make_engine, require_schema

COLUMNS = {
    "transactions": ("transaction_id", "transaction_payload", "model_probability", "risk_score", "decision",
                     "model_version", "rule_results", "score_payload", "evidence_case_id", "created_at", "updated_at"),
    "evidence_drafts": ("case_id", "transaction_id", "payload", "created_at"),
    "users": ("id", "username", "password_hash", "role", "status", "created_at", "updated_at", "last_login_at"),
}
SECURITY_EVENT_COLUMNS = ("id", "event_type", "occurred_at", "actor_id", "target_id", "request_id", "result", "dedupe_key")
WEBHOOK_COLUMNS = ("source_id", "event_id", "body_hash", "transaction_id", "received_at")
CASE_COLUMNS = {
    "investigation_cases": ("id", "primary_transaction_id", "title", "reason", "priority", "status",
                            "created_by", "assigned_to", "created_at", "updated_at", "version", "resolved_at",
                            "resolution", "resolution_rationale", "resolved_by", "resolution_review_version"),
    "investigation_transactions": ("case_id", "transaction_id"),
    "investigation_notes": ("id", "case_id", "author_id", "created_at", "content"),
    "investigation_evidence": ("id", "case_id", "transaction_id", "source_draft_id", "generated_at", "linked_at",
                               "linked_by", "snapshot_sha256", "packet"),
    "investigation_reviews": ("case_id", "submitted_version", "submitted_by", "submitted_at", "findings", "rationale",
                              "proposed_resolution", "reviewer_id", "reviewed_at", "review_decision",
                              "review_rationale", "decision_version"),
    "investigation_review_evidence": ("case_id", "submitted_version", "evidence_id"),
    "investigation_events": ("id", "case_id", "version", "event_type", "actor_id", "actor_role", "occurred_at",
                             "previous_status", "new_status", "request_id", "rationale", "metadata", "note_id"),
}
COMPOSITE_ORDER = {
    "webhook_receipts": "source_id, event_id",
    "investigation_transactions": "case_id, transaction_id",
    "investigation_reviews": "case_id, submitted_version",
    "investigation_review_evidence": "case_id, submitted_version, evidence_id",
}
TIMESTAMPS = {"created_at", "updated_at", "last_login_at", "occurred_at"}
VALIDATORS = {
    "transaction_payload": Transaction, "score_payload": ScoreResponse, "rule_results": RuleResult, "payload": EvidencePacket,
    "packet": EvidencePacket,
}


def _utc(value):
    if value is None:
        return None
    when = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return when.astimezone(UTC) if when.tzinfo is not None else when.replace(tzinfo=UTC)


def _canonical(table, row, columns):
    timestamps = TIMESTAMPS if table not in CASE_COLUMNS else ()
    return {column: _utc(value) if column in timestamps else value for column, value in zip(columns, row)}


def _digest_update(digest, row):
    digest.update(json.dumps(list(row.values()), ensure_ascii=True, default=str, allow_nan=False).encode("ascii"))
    digest.update(b"\n")


def _validate_row(table, row):
    parsed = {}
    for column, value in row.items():
        if column in VALIDATORS:
            parsed[column] = VALIDATORS[column].model_validate_json(value)
        if isinstance(value, str) and "\x00" in value:
            raise DatabaseError(f"SQLite {table} contains text unsupported by PostgreSQL")
    if table == "users" and not effective_role(row["role"], row.get("access_role")):
        raise DatabaseError("SQLite contains an unsupported user role")
    if table == "transactions":
        transaction = parsed["transaction_payload"]
        score = parsed["score_payload"]
        if transaction.transaction_id != row["transaction_id"] or score.transaction_id != row["transaction_id"]:
            raise DatabaseError("SQLite transaction ID disagrees with its saved payloads")
    if table == "investigation_evidence":
        checksum = hashlib.sha256(row["packet"].encode()).hexdigest()
        if checksum != row["snapshot_sha256"] or parsed["packet"].case_id != row["source_draft_id"]:
            raise DatabaseError("SQLite investigation evidence failed provenance validation")


def _transfer_table(source, target, table, columns, apply):
    key = COMPOSITE_ORDER.get(table, columns[0])
    select = f"SELECT {', '.join(columns)} FROM {table} ORDER BY {key}"
    insert = text(f"INSERT INTO public.{table} ({', '.join(columns)}) VALUES ({', '.join(':' + column for column in columns)})")
    source_hash = hashlib.sha256()
    cursor = source.execute(select)
    target.execute(text(f"SELECT {', '.join(columns)} FROM public.{table} LIMIT 0"))
    count = 0
    while batch := cursor.fetchmany(1000):
        records = []
        for row in batch:
            record = _canonical(table, row, columns)
            _validate_row(table, record)
            _digest_update(source_hash, record)
            records.append(record)
        count += len(records)
        if apply:
            target.execute(insert, records)
    if apply:
        target_hash = hashlib.sha256()
        target_count = 0
        sql = f"SELECT {', '.join(columns)} FROM public.{table} ORDER BY {key}"
        with target.execute(text(sql).execution_options(stream_results=True)) as result:
            for row in result:
                _digest_update(target_hash, _canonical(table, row, columns))
                target_count += 1
        if target_count != count or target_hash.digest() != source_hash.digest():
            raise DatabaseError(f"PostgreSQL {table} row verification failed")
    return count


def _relationships(source):
    return {
        "drafts_with_no_source": source.execute("""
            SELECT count(*) FROM evidence_drafts e LEFT JOIN transactions t ON t.transaction_id = e.transaction_id
            WHERE t.transaction_id IS NULL
        """).fetchone()[0],
        "transactions_with_unmatched_draft": source.execute("""
            SELECT count(*) FROM transactions t
            LEFT JOIN evidence_drafts e ON e.case_id = t.evidence_case_id AND e.transaction_id = t.transaction_id
            WHERE t.evidence_case_id IS NOT NULL AND e.case_id IS NULL
        """).fetchone()[0],
    }


def migrate(source_path: Path, engine, *, apply=False):
    """Validate a stable source snapshot, then copy or report aggregate counts."""
    try:
        source_uri = source_path.resolve(strict=True).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True)) as source, engine.begin() as target:
            source.execute("BEGIN")
            if source.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise DatabaseError("SQLite integrity check failed")
            if source.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise DatabaseError("SQLite foreign key check failed")
            versions = {row[0] for row in source.execute("SELECT version FROM schema_migrations")}
            if versions not in tuple(set(range(1, version + 1)) for version in (4, 5, 6, 7, 8)):
                raise DatabaseError("Source must be a Sentinel SQLite v4 through v8 snapshot")
            require_schema(target)
            tables = (*TABLES, "security_events", "service_credentials", "webhook_receipts",
                      "background_jobs", "background_job_items", "background_outbox", *CASE_TABLES)
            if apply:
                target.execute(text("SELECT id FROM public.security_admin_guard WHERE id = 1 FOR UPDATE"))
                target.execute(text(f"LOCK TABLE {', '.join('public.' + table for table in tables)} IN SHARE ROW EXCLUSIVE MODE"))
            for table in tables:
                if target.scalar(text(f"SELECT EXISTS (SELECT 1 FROM public.{table})")):
                    raise DatabaseError("Destination tables must be empty")
            columns_by_table = dict(COLUMNS)
            if 5 in versions:
                columns_by_table["users"] = (*COLUMNS["users"], "access_role")
                columns_by_table["security_events"] = SECURITY_EVENT_COLUMNS
            if 6 in versions:
                columns_by_table["security_events"] += ("service_id", "details")
                columns_by_table["webhook_receipts"] = WEBHOOK_COLUMNS
            if 8 in versions:
                columns_by_table.update(CASE_COLUMNS)
            counts = {
                table: _transfer_table(source, target, table, columns, apply)
                for table, columns in columns_by_table.items()
            }
            for optional in ("security_events", "webhook_receipts", *CASE_TABLES):
                if counts.get(optional) == 0:
                    del counts[optional]
            if apply:
                sequence = source.execute("SELECT seq FROM sqlite_sequence WHERE name = 'users'").fetchone()
                largest_id = target.scalar(text("SELECT coalesce(max(id), 0) FROM public.users"))
                next_id = max(largest_id, sequence[0] if sequence else 0) + 1
                target.execute(text(f"ALTER TABLE public.users ALTER COLUMN id RESTART WITH {next_id:d}"))
            report = {
                "applied": apply, "rows": counts,
                "sessions_excluded": source.execute("SELECT count(*) FROM sessions").fetchone()[0],
                "legacy_relationships": _relationships(source),
            }
            if 6 in versions:
                excluded = source.execute("SELECT count(*) FROM service_credentials").fetchone()[0]
                if excluded:
                    report["service_credentials_excluded"] = excluded
            if 7 in versions:
                excluded = source.execute("SELECT count(*) FROM background_jobs").fetchone()[0]
                if excluded:
                    report["background_jobs_excluded"] = excluded
            return report
    except (OSError, sqlite3.Error, SQLAlchemyError, ValueError, TypeError, OverflowError):
        raise DatabaseError("Migration failed validation or storage checks; no destination data was committed") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Path to an authorized SQLite v4–v8 snapshot")
    parser.add_argument("--apply", action="store_true", help="Commit the verified copy into an empty destination")
    args = parser.parse_args()
    try:
        engine = make_engine(DATABASE_URL)
        try:
            result = migrate(args.source, engine, apply=args.apply)
        finally:
            engine.dispose()
    except DatabaseError as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
