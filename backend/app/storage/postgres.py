"""PostgreSQL business operations using short, synchronous SQLAlchemy Core transactions."""

import json
import os
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from time import perf_counter

from pydantic import ValidationError
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, IntegrityError, SQLAlchemyError, TimeoutError

from app.investigation_schema import CASE_TABLES
from app.infrastructure import telemetry
from app.models.db import DatabaseError, validate_evidence_source
from app.models.schemas import EvidencePacket, ScoreResponse, StoredEvidence, StoredTransaction, Transaction

SCHEMA_REVISION = "0005_cases"
TABLES = ("transactions", "evidence_drafts", "users", "sessions")
TRANSACTION_COLUMNS = "transaction_payload, score_payload, evidence_case_id, created_at, updated_at"
MERCHANT_HISTORY_SQL = """
    SELECT transaction_id, CAST(transaction_payload AS json) ->> 'timestamp',
           CAST((CAST(transaction_payload AS json) -> 'amount') AS text)
    FROM public.transactions WHERE merchant_id = :merchant_id
    ORDER BY created_at DESC, transaction_id
"""
SESSION_INSERT = """
    INSERT INTO public.sessions(id, token_hash, user_id, created_at, expires_at, last_seen_at)
    VALUES (:id, :token_hash, :user_id, :created_at, :expires_at, :created_at)
"""


def postgres_url(raw):
    try:
        url = make_url(raw)
    except (ArgumentError, ValueError, TypeError):
        raise DatabaseError("SENTINEL_DATABASE_URL must be a valid PostgreSQL URL") from None
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or not url.database:
        raise DatabaseError("SENTINEL_DATABASE_URL must select a PostgreSQL database using Psycopg")
    return url.set(drivername="postgresql+psycopg")


def make_engine(url):
    try:
        size = int(os.getenv("SENTINEL_POSTGRES_POOL_SIZE", "5"))
        overflow = int(os.getenv("SENTINEL_POSTGRES_MAX_OVERFLOW", "5"))
        if not 1 <= size <= 10 or not 0 <= overflow <= 10:
            raise ValueError
    except ValueError:
        raise DatabaseError("PostgreSQL pool size must be 1–10 and overflow 0–10") from None
    engine = create_engine(
        postgres_url(url), pool_size=size, max_overflow=overflow, pool_timeout=5,
        pool_pre_ping=True, pool_recycle=1800, hide_parameters=True,
        isolation_level="READ COMMITTED",
        connect_args={"connect_timeout": 5, "options": "-c timezone=UTC -c statement_timeout=30000 -c lock_timeout=5000"},
    )
    if telemetry.enabled():
        @event.listens_for(engine, "before_cursor_execute")
        def before_query(_connection, _cursor, _statement, _params, context, _many):
            context.sentinel_query_start = perf_counter()

        @event.listens_for(engine, "after_cursor_execute")
        def after_query(_connection, _cursor, _statement, _params, context, _many):
            telemetry.observe("db", "query", "ok", perf_counter() - context.sentinel_query_start)

        @event.listens_for(engine, "handle_error")
        def on_error(context):
            start = getattr(context.execution_context, "sentinel_query_start", None)
            if start is not None:
                telemetry.observe("db", "query", "error", perf_counter() - start)

        @event.listens_for(engine.pool, "checkout")
        def checkout(*_):
            telemetry.metric("pool", "inc")

        @event.listens_for(engine.pool, "checkin")
        def checkin(*_):
            telemetry.metric("pool", "dec")

        @event.listens_for(engine, "rollback")
        def rollback(_):
            telemetry.count("database", "rollback")
    return engine


def require_schema(connection):
    revision = connection.execute(text(
        "SELECT version_num FROM public.sentinel_alembic_version"
    )).scalars().all()
    if revision != [SCHEMA_REVISION]:
        raise DatabaseError("PostgreSQL schema requires the Sentinel Alembic head revision")
    for table in (*TABLES, "security_events", "security_admin_guard", "service_credentials", "webhook_receipts",
                  "background_jobs", "background_job_items", "background_outbox", *CASE_TABLES):
        if connection.scalar(text("SELECT to_regclass(:name)"), {"name": f"public.{table}"}) is None:
            raise DatabaseError("PostgreSQL schema is missing a Sentinel table")


def _stored(row):
    if row is None:
        return None
    return StoredTransaction(
        transaction=Transaction.model_validate(json.loads(row[0])), score=ScoreResponse.model_validate(json.loads(row[1])),
        evidence_reference=row[2], created_at=row[3], updated_at=row[4],
    )


def _user(row):
    if row is None:
        return None
    return {key: value.isoformat() if isinstance(value, datetime) else value for key, value in row.items()}


def _session_values(user_id, token_hash, created_at, expires_at):
    return dict(id=uuid.uuid4().hex, user_id=user_id, token_hash=token_hash,
                created_at=created_at, expires_at=expires_at)


class PostgresStore:
    def __init__(self, url):
        self.engine = make_engine(url)

    @contextmanager
    def _transaction(self, message, *, integrity_message=None):
        try:
            with telemetry.operation("db", "connect"), self.engine.begin() as connection:
                yield connection
        except TimeoutError:
            telemetry.count("database", "pool_timeout")
            raise DatabaseError(message) from None
        except IntegrityError:
            raise DatabaseError(integrity_message or message) from None
        except SQLAlchemyError:
            raise DatabaseError(message) from None

    def _one(self, sql, message, **params):
        with self._transaction(message) as connection:
            return connection.execute(text(sql), params).mappings().first()

    def _write(self, sql, message, **params):
        with self._transaction(message) as connection:
            return connection.execute(text(sql), params).rowcount

    def init_db(self):
        with self._transaction("PostgreSQL unavailable or schema missing; run Alembic upgrade head") as connection:
            require_schema(connection)

    def save_transaction(self, transaction, score):
        with self._transaction("transaction save failed") as connection:
            stored, _ = self.save_transaction_on(connection, transaction, score)
            return stored

    def save_transaction_on(self, connection, transaction, score):
        inserted = connection.execute(text("""
            INSERT INTO public.transactions(transaction_id, transaction_payload, model_probability, risk_score,
                decision, model_version, rule_results, score_payload, created_at, updated_at)
            VALUES (:id, :transaction, :probability, :risk, :decision, :model, :rules, :score, :now, :now)
            ON CONFLICT (transaction_id) DO NOTHING
        """), dict(id=transaction.transaction_id, transaction=transaction.model_dump_json(),
                   probability=score.model_probability, risk=score.risk_score, decision=score.decision,
                   model=score.model_version, rules=score.rules.model_dump_json(), score=score.model_dump_json(),
                   now=datetime.now(UTC))).rowcount == 1
        # READ COMMITTED gives this separate statement a snapshot that sees the winning insert.
        stored = self._get_transaction(connection, transaction.transaction_id)
        if stored is None:
            raise DatabaseError("transaction was not available after save")
        return stored, inserted

    @staticmethod
    def _get_transaction(connection, transaction_id, *, lock=False):
        sql = f"SELECT {TRANSACTION_COLUMNS} FROM public.transactions WHERE transaction_id = :id"
        if lock:
            sql += " FOR UPDATE"
        return _stored(connection.execute(text(sql), {"id": transaction_id}).first())

    def get_transaction(self, transaction_id):
        with self._transaction("transaction retrieval failed") as connection:
            return self._get_transaction(connection, transaction_id)

    def list_transactions(self):
        with self._transaction("transaction listing failed") as connection:
            rows = connection.execute(text(
                f"SELECT {TRANSACTION_COLUMNS} FROM public.transactions ORDER BY created_at DESC, transaction_id"
            )).all()
        return [_stored(row) for row in rows]

    def list_merchant_history(self, merchant_id):
        with self._transaction("transaction listing failed") as connection:
            rows = connection.execute(text(MERCHANT_HISTORY_SQL), {"merchant_id": merchant_id}).all()
        try:
            records = [
                Transaction(transaction_id=row[0], merchant_id=merchant_id, timestamp=row[1], amount=json.loads(row[2]))
                for row in rows
            ]
        except (TypeError, ValueError, ValidationError):
            raise DatabaseError("transaction listing failed") from None
        return sorted(records, key=lambda item: item.timestamp)

    @staticmethod
    def _link(connection, transaction_id, case_id, now):
        try:
            written = connection.execute(text("""
                UPDATE public.transactions SET evidence_case_id = :case_id, updated_at = :now
                WHERE transaction_id = :id AND (evidence_case_id IS NULL OR evidence_case_id = :case_id)
                  AND EXISTS (SELECT 1 FROM public.evidence_drafts WHERE case_id = :case_id AND transaction_id = :id)
            """), dict(id=transaction_id, case_id=case_id, now=now)).rowcount
        except SQLAlchemyError:
            raise DatabaseError("evidence association failed") from None
        if written != 1:
            raise DatabaseError("evidence association failed")

    def link_evidence(self, transaction_id, case_id):
        with self._transaction("evidence association failed") as connection:
            self._link(connection, transaction_id, case_id, datetime.now(UTC))

    def save_evidence(self, packet, *, source=None):
        with self._transaction("evidence save failed") as connection:
            return self.save_evidence_on(connection, packet, source=source)

    def save_evidence_on(self, connection, packet, *, source):
        case_id = packet.case_id
        current = self._get_transaction(connection, case_id, lock=True)
        validate_evidence_source(current, source)
        now = datetime.now(UTC)
        written = connection.execute(text("""
            INSERT INTO public.evidence_drafts(case_id, transaction_id, payload, created_at)
            VALUES (:id, :id, :payload, :now)
            ON CONFLICT(case_id) DO UPDATE SET transaction_id = excluded.transaction_id,
                payload = excluded.payload, created_at = excluded.created_at
            WHERE evidence_drafts.transaction_id IS NULL
               OR evidence_drafts.transaction_id = excluded.transaction_id
        """), dict(id=case_id, payload=packet.model_dump_json(), now=now)).rowcount
        if written != 1:
            raise DatabaseError("evidence association failed")
        self._link(connection, case_id, case_id, now)
        return StoredEvidence(packet=packet, created_at=now)

    def get_evidence(self, case_id):
        row = self._one("SELECT payload, created_at FROM public.evidence_drafts WHERE case_id = :id",
                        "evidence retrieval failed", id=case_id)
        if row is None:
            return None
        return StoredEvidence(packet=EvidencePacket.model_validate(json.loads(row["payload"])), created_at=row["created_at"])

    def create_user(self, username, password_hash, role, status="ACTIVE"):
        with self._transaction("user creation failed", integrity_message="username already exists or user data is invalid") as connection:
            row = connection.execute(text("""
                INSERT INTO public.users(username, password_hash, role, status, created_at, updated_at)
                VALUES (:username, :password_hash, :role, :status, :now, :now) RETURNING *
            """), dict(username=username.strip().lower(), password_hash=password_hash, role=role, status=status,
                       now=datetime.now(UTC))).mappings().one()
            return _user(row)

    def get_user_by_username(self, username):
        return _user(self._one("SELECT * FROM public.users WHERE lower(username) = :username",
                               "user lookup failed", username=username.strip().lower()))

    def get_user_by_id(self, user_id):
        return _user(self._one("SELECT * FROM public.users WHERE id = :id", "user lookup failed", id=user_id))

    def update_last_login(self, user_id):
        self._write("UPDATE public.users SET last_login_at = greatest(last_login_at, :now), "
                    "updated_at = greatest(updated_at, :now) WHERE id = :id",
                    "login timestamp update failed", now=datetime.now(UTC), id=user_id)

    def create_session(self, user_id, token_hash, created_at, expires_at):
        values = _session_values(user_id, token_hash, created_at, expires_at)
        self._write(SESSION_INSERT, "session creation failed", **values)
        return values["id"]

    def get_session_with_user(self, token_hash):
        return _user(self._one("""
            SELECT s.id, s.token_hash, s.user_id, s.created_at, s.expires_at,
                   s.last_seen_at, s.revoked_at, u.username, u.role, u.status, u.access_role
            FROM public.sessions s JOIN public.users u ON u.id = s.user_id WHERE s.token_hash = :token
        """, "session lookup failed", token=token_hash))

    def touch_session(self, session_id, last_seen_at):
        return self._write("UPDATE public.sessions SET last_seen_at = greatest(last_seen_at, :seen) "
                           "WHERE id = :id AND revoked_at IS NULL", "session activity update failed",
                           id=session_id, seen=last_seen_at) == 1

    def revoke_session(self, token_hash):
        self._write("UPDATE public.sessions SET revoked_at = :now WHERE token_hash = :token AND revoked_at IS NULL",
                    "session revocation failed", now=datetime.now(UTC), token=token_hash)

    def rotate_session(self, old_hash, user_id, token_hash, created_at, expires_at):
        values = _session_values(user_id, token_hash, created_at, expires_at)
        with self._transaction("session rotation failed") as connection:
            owner = connection.scalar(text(
                "SELECT id FROM public.users WHERE id = :id AND status = 'ACTIVE' FOR NO KEY UPDATE"
            ), {"id": user_id})
            if owner is None:
                return False
            updated = connection.execute(text("""
                UPDATE public.sessions SET revoked_at = :now
                WHERE token_hash = :old AND user_id = :user AND revoked_at IS NULL AND expires_at > :now
            """), dict(old=old_hash, user=user_id, now=created_at)).rowcount
            if updated != 1:
                return False
            connection.execute(text(SESSION_INSERT), values)
            return True

    def reset_admin_password(self, user_id, password_hash):
        with self._transaction("password reset failed") as connection:
            now = datetime.now(UTC)
            updated = connection.execute(text("""
                UPDATE public.users SET password_hash = :password, updated_at = :now WHERE id = :id AND role = 'ADMIN'
            """), dict(password=password_hash, now=now, id=user_id)).rowcount
            if updated != 1:
                raise DatabaseError("password reset failed")
            connection.execute(text("""
                UPDATE public.sessions SET revoked_at = :now WHERE user_id = :id AND revoked_at IS NULL
            """), dict(now=now, id=user_id))
