"""Back up and restore fictional Sentinel data in owned disposable databases."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.parse import urlsplit


TABLES = {
    "transactions": "transaction_id", "evidence_drafts": "case_id", "users": "id",
    "investigation_cases": "id", "investigation_transactions": "case_id,transaction_id",
    "investigation_notes": "id", "investigation_evidence": "id", "investigation_reviews": "case_id,submitted_version",
    "investigation_review_evidence": "case_id,submitted_version,evidence_id", "investigation_events": "case_id,version",
}


def data_signature(fetch):
    hashes = {}
    for table, order in TABLES.items():
        rows = [tuple(row) for row in fetch(f"SELECT * FROM {table} ORDER BY {order}")]
        digest = hashlib.sha256(json.dumps(rows, ensure_ascii=True, separators=(",", ":"), default=str).encode()).hexdigest()
        hashes[table] = (len(rows), digest)
    return hashes


def sqlite_backup(source, target):
    if target.exists():
        raise ValueError("The SQLite backup destination must be new")
    with closing(sqlite3.connect(source.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(target)) as copy:
            original.backup(copy, pages=128)
    with closing(sqlite3.connect(target)) as restored:
        if restored.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or restored.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Restored SQLite validation failed")
        return data_signature(lambda sql: restored.execute(sql).fetchall())


def rehearse_sqlite(path, backup, restored):
    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"
        writer.execute("CREATE TABLE rehearsal_checkpoint (value TEXT NOT NULL)")
        writer.execute("INSERT INTO rehearsal_checkpoint VALUES ('committed')")
        writer.commit()
        original = data_signature(lambda sql: writer.execute(sql).fetchall())
        writer.execute("UPDATE rehearsal_checkpoint SET value = 'uncommitted'")
        try:
            started = perf_counter()
            snapshot = sqlite_backup(path, backup)
            backup_seconds = perf_counter() - started
        finally:
            writer.rollback()
    now = perf_counter()
    copied = sqlite_backup(backup, restored)
    assert copied == snapshot == original
    with closing(sqlite3.connect(restored)) as connection:
        assert connection.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 8
        assert connection.execute("SELECT value FROM rehearsal_checkpoint").fetchone()[0] == "committed"
    return {"backup_seconds": round(backup_seconds, 4), "restore_seconds": round(perf_counter() - now, 4),
            "revision": 8, "rows": {table: outcome[0] for table, outcome in original.items()}}


def rehearse_postgres(url, container, source, archive):
    from sqlalchemy import text
    from app.storage.postgres import require_schema, SCHEMA_REVISION
    from benchmarks.pg_rehearsal import disposable_database
    from migrate_sqlite_to_postgres import migrate

    if re.fullmatch(r"sentinel-(?:p10-[a-z0-9-]+|phase8-redis-rehearsal)-postgres-1", container) is None:
        raise ValueError("Use the isolated Sentinel rehearsal container")
    endpoint = urlsplit(url)
    mapped = subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True, timeout=10)
    if endpoint.hostname != "127.0.0.1" or f"127.0.0.1:{endpoint.port}" not in mapped.splitlines():
        raise ValueError("PostgreSQL URL must match the named rehearsal container on loopback")
    with disposable_database(url) as (original, engine), disposable_database(url, upgrade=False) as (copy, restored):
        migrate(source, engine, apply=True)
        started = perf_counter()
        with archive.open("xb") as output:
            subprocess.run(["docker", "exec", container, "pg_dump", "-U", original.username, "-Fc",
                            "--no-owner", "--no-privileges", original.database], stdout=output, check=True, timeout=60)
        backup_seconds = perf_counter() - started
        started = perf_counter()
        with archive.open("rb") as data:
            subprocess.run(["docker", "exec", "-i", container, "pg_restore", "-U", copy.username,
                            "--exit-on-error", "--single-transaction", "--no-owner", "--no-privileges",
                            "-d", copy.database], stdin=data, check=True, timeout=60)
        restore_seconds = perf_counter() - started
        with engine.connect() as a, restored.connect() as b:
            require_schema(b)
            expected = data_signature(lambda sql: a.execute(text(sql)).fetchall())
            actual = data_signature(lambda sql: b.execute(text(sql)).fetchall())
        assert actual == expected
    return {"backup_seconds": round(backup_seconds, 4), "restore_seconds": round(restore_seconds, 4),
            "revision": SCHEMA_REVISION, "bytes": archive.stat().st_size,
            "rows": {table: outcome[0] for table, outcome in expected.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-container")
    args = parser.parse_args()
    from scripts.simulate_investigation import walkthrough

    with TemporaryDirectory(prefix="sentinel-p10-backup-") as directory:
        scratch = Path(directory)
        source = scratch / "fictional.sqlite3"
        os.environ.update(SENTINEL_STORAGE_BACKEND="sqlite", SENTINEL_DATABASE_PATH=str(source),
                          SENTINEL_ENABLE_INVESTIGATIONS="1", SENTINEL_HOSTED_DEMO="0", SENTINEL_LOCAL_PREVIEW="0",
                          SENTINEL_COOKIE_SECURE="false", SENTINEL_ENABLE_ANTHROPIC="false",
                          SENTINEL_ENABLE_OBSERVABILITY="0", SENTINEL_ENABLE_REDIS_QUOTA="0")
        walkthrough()
        backup = scratch / "sqlite-backup.sqlite3"
        result = {"sqlite": rehearse_sqlite(source, backup, scratch / "restored.sqlite3")}
        if args.postgres_container:
            result["postgresql"] = rehearse_postgres(os.environ["SENTINEL_POSTGRES_TEST_URL"], args.postgres_container,
                                                    backup, scratch / "fictional.dump")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
