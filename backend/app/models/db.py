"""SQLite persistence for scored transactions and evidence drafts."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.config import DATABASE_PATH
from app.investigation_schema import APPEND_ONLY_TABLES, CREATE_CASE_TABLES, REVIEW_CAN_BE_DECIDED
from app.infrastructure import telemetry
from app.job_schema import CREATE_JOB_TABLES
from app.models.schemas import EvidencePacket, ScoreResponse, StoredEvidence, StoredTransaction, Transaction

_MERCHANT_ID_SQL = "json_extract(transaction_payload, '$.merchant_id')"
_MERCHANT_HISTORY_SQL = f"""
    SELECT transaction_id, json_extract(transaction_payload, '$.timestamp'),
           transaction_payload -> '$.amount'
    FROM transactions WHERE {_MERCHANT_ID_SQL} = ?
    ORDER BY created_at DESC, transaction_id
"""


class DatabaseError(RuntimeError):
    """Raised when durable application state cannot be read or written."""


class EvidenceSourceError(DatabaseError):
    """The evidence source disappeared or differs from the draft's source."""


class _ObservedConnection(sqlite3.Connection):
    def execute(self, sql, parameters=()):
        with telemetry.operation("db", "query"):
            return super().execute(sql, parameters)


def _path(path: Path | None) -> Path:
    return path or DATABASE_PATH


@contextmanager
def _connect(path: Path | None) -> Iterator[sqlite3.Connection]:
    resolved = _path(path)
    try:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        factory = _ObservedConnection if telemetry.enabled() else sqlite3.Connection
        connection = sqlite3.connect(resolved, timeout=5, factory=factory)
    except (OSError, sqlite3.Error) as exc:
        raise DatabaseError("database connection failed") from exc
    with closing(connection):
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
        except sqlite3.Error as exc:
            raise DatabaseError("database connection failed") from exc
        try:
            with connection:
                yield connection
        except Exception:
            telemetry.count("database", "rollback")
            raise


def _migration_001_base(connection: sqlite3.Connection) -> None:
    """Create the original Sentinel persistence tables additively."""

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS transactions (
            transaction_id TEXT PRIMARY KEY,
            transaction_payload TEXT NOT NULL,
            model_probability REAL NOT NULL,
            risk_score REAL NOT NULL,
            decision TEXT NOT NULL,
            model_version TEXT,
            rule_results TEXT NOT NULL,
            score_payload TEXT NOT NULL,
            evidence_case_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS evidence_drafts (
            case_id TEXT PRIMARY KEY,
            transaction_id TEXT,
            payload TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    evidence_columns = {row[1] for row in connection.execute("PRAGMA table_info(evidence_drafts)")}
    if "transaction_id" not in evidence_columns:
        connection.execute("ALTER TABLE evidence_drafts ADD COLUMN transaction_id TEXT")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_transactions_created_at ON transactions(created_at)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_evidence_transaction_id ON evidence_drafts(transaction_id)")


def _migration_002_users(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('ANALYST', 'ADMIN')),
            status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DISABLED')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_login_at TEXT
        )
        """
    )
    connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_nocase ON users(username COLLATE NOCASE)")


def _migration_003_sessions(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            token_hash TEXT NOT NULL UNIQUE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            revoked_at TEXT
        )
        """
    )
    connection.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at)")


def _migration_004_merchant_history(connection: sqlite3.Connection) -> None:
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS idx_transactions_merchant_history "
        f"ON transactions({_MERCHANT_ID_SQL}, created_at DESC, transaction_id)"
    )


def _migration_005_security(connection: sqlite3.Connection) -> None:
    connection.execute("""ALTER TABLE users ADD COLUMN access_role TEXT CHECK (
        access_role IS NULL OR (role = 'ANALYST' AND access_role IN ('SUPERVISOR', 'FRAUD_ANALYST', 'AUDITOR', 'VIEWER'))
    )""")
    connection.execute("""CREATE TABLE security_events (
        id TEXT PRIMARY KEY, event_type TEXT NOT NULL, occurred_at TEXT NOT NULL,
        actor_id INTEGER, target_id INTEGER, request_id TEXT, result TEXT NOT NULL,
        dedupe_key TEXT UNIQUE
    )""")
    connection.execute("CREATE INDEX idx_security_events_time ON security_events(occurred_at DESC, id)")
    connection.execute("CREATE TABLE security_admin_guard (id INTEGER PRIMARY KEY CHECK (id = 1))")
    connection.execute("INSERT INTO security_admin_guard(id) VALUES (1)")


def _migration_006_ingestion(connection: sqlite3.Connection) -> None:
    connection.execute("""CREATE TABLE service_credentials (
        id TEXT PRIMARY KEY, label TEXT NOT NULL, secret_hash TEXT NOT NULL,
        scopes TEXT NOT NULL, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
        revoked_at INTEGER, CHECK (expires_at > created_at)
    )""")
    connection.execute("""CREATE TABLE webhook_receipts (
        source_id TEXT NOT NULL, event_id TEXT NOT NULL, body_hash TEXT NOT NULL,
        transaction_id TEXT NOT NULL REFERENCES transactions(transaction_id) DEFERRABLE INITIALLY DEFERRED,
        received_at INTEGER NOT NULL,
        PRIMARY KEY (source_id, event_id)
    )""")
    connection.execute("CREATE INDEX idx_webhook_receipts_transaction ON webhook_receipts(transaction_id)")
    connection.execute("ALTER TABLE security_events ADD COLUMN service_id TEXT")
    connection.execute("ALTER TABLE security_events ADD COLUMN details TEXT")


def _migration_007_jobs(connection: sqlite3.Connection) -> None:
    for statement in CREATE_JOB_TABLES:
        connection.execute(statement)


def _migration_008_cases(connection: sqlite3.Connection) -> None:
    for statement in CREATE_CASE_TABLES:
        connection.execute(statement)
    for table in (*APPEND_ONLY_TABLES, "investigation_reviews"):
        for operation in ("UPDATE", "DELETE"):
            condition = (f"WHEN NOT ({REVIEW_CAN_BE_DECIDED})"
                         if table == "investigation_reviews" and operation == "UPDATE" else "")
            connection.execute(f"""CREATE TRIGGER {table}_guard_{operation.lower()} BEFORE {operation} ON {table}
                {condition} BEGIN SELECT RAISE(ABORT, 'Investigation history is append-only'); END""")


_MIGRATIONS: tuple[tuple[int, str, Any], ...] = (
    (1, "base", _migration_001_base),
    (2, "users", _migration_002_users),
    (3, "sessions", _migration_003_sessions),
    (4, "merchant_history", _migration_004_merchant_history),
    (5, "security", _migration_005_security),
    (6, "ingestion", _migration_006_ingestion),
    (7, "jobs", _migration_007_jobs),
    (8, "cases", _migration_008_cases),
)


def _applied_versions(connection: sqlite3.Connection) -> set[int]:
    try:
        return {int(row[0]) for row in connection.execute("SELECT version FROM schema_migrations")}
    except sqlite3.OperationalError as exc:
        if str(exc) != "no such table: schema_migrations":
            raise
        return set()


def init_db(path: Path | None = None) -> None:
    """Apply deterministic, additive, idempotent SQLite migrations."""

    try:
        with _connect(path) as connection:
            applied = _applied_versions(connection)
            if all(version in applied for version, _, _ in _MIGRATIONS):
                return
            # Serialize first startup and upgrades across processes, then recheck under the write lock.
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                )
                """
            )
            applied = _applied_versions(connection)
            for version, name, migration in _MIGRATIONS:
                if version in applied:
                    continue
                migration(connection)
                connection.execute(
                    "INSERT INTO schema_migrations(version, name, applied_at) VALUES (?, ?, ?)",
                    (version, name, datetime.now(UTC).isoformat()),
                )
    except sqlite3.Error as exc:
        raise DatabaseError("database migration failed") from exc


def save_transaction(transaction: Transaction, score: ScoreResponse, path: Path | None = None) -> StoredTransaction:
    """Insert a scored transaction once and return the authoritative row for its ID."""

    init_db(path)
    try:
        with _connect(path) as connection:
            stored, _ = save_transaction_on(connection, transaction, score)
            return stored
    except sqlite3.Error as exc:
        raise DatabaseError("transaction save failed") from exc


def save_transaction_on(connection, transaction: Transaction, score: ScoreResponse) -> tuple[StoredTransaction, bool]:
    now = datetime.now(UTC).isoformat()
    inserted = connection.execute("""
        INSERT INTO transactions(transaction_id, transaction_payload, model_probability, risk_score,
            decision, model_version, rule_results, score_payload, evidence_case_id, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?) ON CONFLICT(transaction_id) DO NOTHING
    """, (transaction.transaction_id, transaction.model_dump_json(), score.model_probability, score.risk_score,
          score.decision, score.model_version, score.rules.model_dump_json(), score.model_dump_json(), now, now)).rowcount == 1
    stored = _get_transaction(connection, transaction.transaction_id)
    if stored is None:
        raise DatabaseError("transaction was not available after save")
    return stored, inserted


def get_transaction(transaction_id: str, path: Path | None = None) -> StoredTransaction | None:
    """Retrieve one persisted transaction and its authoritative score."""

    init_db(path)
    try:
        with _connect(path) as connection:
            return _get_transaction(connection, transaction_id)
    except sqlite3.Error as exc:
        raise DatabaseError("transaction retrieval failed") from exc


def _get_transaction(connection: sqlite3.Connection, transaction_id: str) -> StoredTransaction | None:
    row = connection.execute(
        "SELECT transaction_payload, score_payload, evidence_case_id, created_at, updated_at FROM transactions WHERE transaction_id = ?",
        (transaction_id,),
    ).fetchone()
    if row is None:
        return None
    return StoredTransaction(
        transaction=Transaction.model_validate(json.loads(row[0])),
        score=ScoreResponse.model_validate(json.loads(row[1])),
        evidence_reference=row[2],
        created_at=datetime.fromisoformat(row[3]),
        updated_at=datetime.fromisoformat(row[4]),
    )


def list_transactions(path: Path | None = None) -> list[StoredTransaction]:
    """Return persisted transactions newest first for the analyst queue."""

    init_db(path)
    try:
        with _connect(path) as connection:
            rows = connection.execute(
                "SELECT transaction_payload, score_payload, evidence_case_id, created_at, updated_at FROM transactions ORDER BY created_at DESC, transaction_id"
            ).fetchall()
    except sqlite3.Error as exc:
        raise DatabaseError("transaction listing failed") from exc
    return [
        StoredTransaction(
            transaction=Transaction.model_validate(json.loads(row[0])),
            score=ScoreResponse.model_validate(json.loads(row[1])),
            evidence_reference=row[2],
            created_at=datetime.fromisoformat(row[3]),
            updated_at=datetime.fromisoformat(row[4]),
        )
        for row in rows
    ]


def list_transaction_inputs(path: Path | None = None) -> list[Transaction]:
    """Return persisted transaction inputs in event-time order for deterministic rules."""

    records = list_transactions(path)
    return sorted((record.transaction for record in records), key=lambda item: item.timestamp)


def list_merchant_history(merchant_id: str, path: Path | None = None) -> list[Transaction]:
    """Read only the merchant fields needed by scoring, in the legacy rule order."""

    init_db(path)
    try:
        with _connect(path) as connection:
            rows = connection.execute(_MERCHANT_HISTORY_SQL, (merchant_id,)).fetchall()
        # Decode the original JSON amount token using Python's existing float conversion.
        # SQLite's conversion to REAL or SQL aggregates could change boundary decisions.
        inputs = [
            Transaction(transaction_id=row[0], merchant_id=merchant_id, timestamp=row[1], amount=json.loads(row[2]))
            for row in rows
        ]
        return sorted(inputs, key=lambda item: item.timestamp)
    except (sqlite3.Error, json.JSONDecodeError, TypeError, ValidationError) as exc:
        raise DatabaseError("transaction listing failed") from exc


def link_evidence(transaction_id: str, case_id: str, path: Path | None = None) -> None:
    """Associate an existing case with the transaction that owns it."""

    init_db(path)
    try:
        with _connect(path) as connection:
            _link_evidence(connection, transaction_id, case_id, datetime.now(UTC))
    except sqlite3.Error as exc:
        raise DatabaseError("evidence association failed") from exc


def _link_evidence(
    connection: sqlite3.Connection, transaction_id: str, case_id: str, updated_at: datetime,
) -> None:
    try:
        cursor = connection.execute(
            """
            UPDATE transactions SET evidence_case_id = ?, updated_at = ?
            WHERE transaction_id = ? AND (evidence_case_id IS NULL OR evidence_case_id = ?)
              AND EXISTS (
                SELECT 1 FROM evidence_drafts
                WHERE case_id = ? AND transaction_id = transactions.transaction_id
              )
            """,
            (case_id, updated_at.isoformat(), transaction_id, case_id, case_id),
        )
    except sqlite3.Error as exc:
        raise DatabaseError("evidence association failed") from exc
    if cursor.rowcount != 1:
        raise DatabaseError("evidence association failed")


def validate_evidence_source(current: StoredTransaction | None, source: StoredTransaction | None) -> None:
    if current is None or not current.transaction.is_disputed:
        raise EvidenceSourceError("evidence association failed")
    if source is not None and (
        current.created_at != source.created_at
        or current.transaction != source.transaction
        or current.score != source.score
    ):
        raise EvidenceSourceError("evidence association failed")


def save_evidence(
    packet: EvidencePacket, path: Path | None = None, *, source: StoredTransaction | None = None,
) -> StoredEvidence:
    """Save a draft and its transaction link together, checking the source used for drafting."""

    init_db(path)
    payload = packet.model_dump_json()
    case_id = packet.case_id
    try:
        with _connect(path) as connection:
            # Claim the writer before reading the source so it cannot change before we link it.
            connection.execute("BEGIN IMMEDIATE")
            current = _get_transaction(connection, case_id)
            validate_evidence_source(current, source)

            created_at = datetime.now(UTC)
            cursor = connection.execute(
                """
                INSERT INTO evidence_drafts(case_id, transaction_id, payload, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(case_id) DO UPDATE SET
                    transaction_id = excluded.transaction_id,
                    payload = excluded.payload,
                    created_at = excluded.created_at
                WHERE evidence_drafts.transaction_id IS NULL
                   OR evidence_drafts.transaction_id = excluded.transaction_id
                """,
                (case_id, case_id, payload, created_at.isoformat()),
            )
            if cursor.rowcount != 1:
                raise DatabaseError("evidence association failed")
            _link_evidence(connection, case_id, case_id, created_at)
    except sqlite3.Error as exc:
        raise DatabaseError("evidence save failed") from exc
    return StoredEvidence(packet=packet, created_at=created_at)


def get_evidence(case_id: str, path: Path | None = None) -> StoredEvidence | None:
    """Retrieve one evidence packet from SQLite."""

    init_db(path)
    try:
        with _connect(path) as connection:
            row = connection.execute(
                "SELECT payload, created_at FROM evidence_drafts WHERE case_id = ?", (case_id,)
            ).fetchone()
    except sqlite3.Error as exc:
        raise DatabaseError("evidence retrieval failed") from exc
    if row is None:
        return None
    return StoredEvidence(
        packet=EvidencePacket.model_validate(json.loads(row[0])),
        created_at=datetime.fromisoformat(row[1]),
    )


def create_user(
    username: str,
    password_hash: str,
    role: str,
    status: str = "ACTIVE",
    path: Path | None = None,
) -> dict[str, object]:
    """Persist a user without ever accepting or storing a plaintext password."""

    init_db(path)
    now = datetime.now(UTC).isoformat()
    try:
        with _connect(path) as connection:
            cursor = connection.execute(
                """
                INSERT INTO users(username, password_hash, role, status, created_at, updated_at, last_login_at)
                VALUES (?, ?, ?, ?, ?, ?, NULL)
                """,
                (username.strip().lower(), password_hash, role, status, now, now),
            )
            user_id = int(cursor.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise DatabaseError("username already exists or user data is invalid") from exc
    except sqlite3.Error as exc:
        raise DatabaseError("user creation failed") from exc
    user = get_user_by_id(user_id, path)
    if user is None:
        raise DatabaseError("user was not available after creation")
    return user


def get_user_by_username(username: str, path: Path | None = None) -> dict[str, object] | None:
    """Retrieve one internal user record for credential verification."""

    init_db(path)
    try:
        with _connect(path) as connection:
            row = connection.execute("SELECT * FROM users WHERE username = ?", (username.strip().lower(),)).fetchone()
    except sqlite3.Error as exc:
        raise DatabaseError("user lookup failed") from exc
    return dict(row) if row is not None else None


def get_user_by_id(user_id: int, path: Path | None = None) -> dict[str, object] | None:
    """Retrieve one internal user record by primary key."""

    init_db(path)
    try:
        with _connect(path) as connection:
            row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    except sqlite3.Error as exc:
        raise DatabaseError("user lookup failed") from exc
    return dict(row) if row is not None else None


def update_last_login(user_id: int, path: Path | None = None) -> None:
    """Record successful authentication without logging authentication data."""

    init_db(path)
    try:
        with _connect(path) as connection:
            now = datetime.now(UTC).isoformat()
            connection.execute("UPDATE users SET last_login_at = ?, updated_at = ? WHERE id = ?", (now, now, user_id))
    except sqlite3.Error as exc:
        raise DatabaseError("login timestamp update failed") from exc


def create_session(
    user_id: int,
    token_hash: str,
    created_at: datetime,
    expires_at: datetime,
    path: Path | None = None,
) -> str:
    """Persist a session identifier and token hash, never the raw cookie token."""

    init_db(path)
    session_id = uuid.uuid4().hex
    try:
        with _connect(path) as connection:
            connection.execute(
                """
                INSERT INTO sessions(id, token_hash, user_id, created_at, expires_at, last_seen_at, revoked_at)
                VALUES (?, ?, ?, ?, ?, ?, NULL)
                """,
                (session_id, token_hash, user_id, created_at.isoformat(), expires_at.isoformat(), created_at.isoformat()),
            )
    except sqlite3.Error as exc:
        raise DatabaseError("session creation failed") from exc
    return session_id


def get_session_with_user(token_hash: str, path: Path | None = None) -> dict[str, object] | None:
    """Load a session and its user using only the hashed cookie token."""

    init_db(path)
    try:
        with _connect(path) as connection:
            row = connection.execute(
                """
                SELECT s.id, s.token_hash, s.user_id, s.created_at, s.expires_at,
                       s.last_seen_at, s.revoked_at, u.username, u.role, u.status, u.access_role
                FROM sessions AS s
                JOIN users AS u ON u.id = s.user_id
                WHERE s.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
    except sqlite3.Error as exc:
        raise DatabaseError("session lookup failed") from exc
    return dict(row) if row is not None else None


def touch_session(session_id: str, last_seen_at: datetime, path: Path | None = None) -> bool:
    """Update idle-expiration activity for a validated session."""

    init_db(path)
    try:
        with _connect(path) as connection:
            return connection.execute(
                "UPDATE sessions SET last_seen_at = max(last_seen_at, ?) WHERE id = ? AND revoked_at IS NULL",
                (last_seen_at.isoformat(), session_id),
            ).rowcount == 1
    except sqlite3.Error as exc:
        raise DatabaseError("session activity update failed") from exc


def revoke_session(token_hash: str, path: Path | None = None) -> None:
    """Revoke a session by its persisted token hash."""

    init_db(path)
    try:
        with _connect(path) as connection:
            connection.execute("UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL", (datetime.now(UTC).isoformat(), token_hash))
    except sqlite3.Error as exc:
        raise DatabaseError("session revocation failed") from exc


def list_schema_migrations(path: Path | None = None) -> list[dict[str, object]]:
    """Return applied migration metadata for diagnostics and tests."""

    init_db(path)
    try:
        with _connect(path) as connection:
            rows = connection.execute("SELECT version, name, applied_at FROM schema_migrations ORDER BY version").fetchall()
    except sqlite3.Error as exc:
        raise DatabaseError("migration history lookup failed") from exc
    return [dict(row) for row in rows]


def rotate_session(old_hash, user_id, token_hash, created_at, expires_at, path=None) -> bool:
    init_db(path)
    try:
        with _connect(path) as connection:
            updated = connection.execute("""
                UPDATE sessions SET revoked_at = ?
                WHERE token_hash = ? AND user_id = ? AND revoked_at IS NULL AND expires_at > ?
            """, (created_at.isoformat(), old_hash, user_id, created_at.isoformat())).rowcount
            if updated != 1:
                return False
            connection.execute("""
                INSERT INTO sessions(id, token_hash, user_id, created_at, expires_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (uuid.uuid4().hex, token_hash, user_id, created_at.isoformat(), expires_at.isoformat(), created_at.isoformat()))
            return True
    except sqlite3.Error as exc:
        raise DatabaseError("session rotation failed") from exc


def reset_admin_password(user_id, password_hash, path=None) -> None:
    init_db(path)
    try:
        with _connect(path) as connection:
            now = datetime.now(UTC).isoformat()
            updated = connection.execute("""
                UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ? AND role = 'ADMIN'
            """, (password_hash, now, user_id)).rowcount
            if updated != 1:
                raise DatabaseError("password reset failed")
            connection.execute("UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", (now, user_id))
    except sqlite3.Error as exc:
        raise DatabaseError("password reset failed") from exc
