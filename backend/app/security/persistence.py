"""Short security transactions shared by SQLite and PostgreSQL."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

from app import config, storage
from app.models import db as sqlite


def demo_mode() -> bool:
    return config.DEMO_DATA or config.HOSTED_DEMO


class SecurityTransaction:
    def __init__(self, connection, statement, postgres: bool, store):
        self.connection = connection
        self.statement = statement
        self.postgres = postgres
        self.store = store
        self.callbacks = []

    def execute(self, sql, **params):
        return self.connection.execute(self.statement(sql), params)

    def after_commit(self, callback):
        self.callbacks.append(callback)

    def timestamp(self, value: datetime):
        return value if self.postgres else value.isoformat()

    def user(self, user_id: int, *, lock=False):
        suffix = " FOR NO KEY UPDATE" if lock and self.postgres else ""
        row = self.execute(
            "SELECT id, username, password_hash, role, access_role, status FROM users WHERE id = :id" + suffix,
            id=user_id,
        ).fetchone()
        if row is None:
            return None
        return dict(row._mapping if self.postgres else row)

    def event(self, event_type, *, result="SUCCESS", actor_id=None, target_id=None, request_id=None, sampled=False,
              service_id=None, details=None, event_id=None):
        now = datetime.now(UTC)
        bucket = event_type if service_id is None else f"{event_type}:{service_id}"
        dedupe_key = f"{bucket}:{int(now.timestamp()) // 60}" if sampled else None
        self.execute("""
            INSERT INTO security_events(id, event_type, occurred_at, actor_id, target_id, request_id, result, dedupe_key,
                                        service_id, details)
            VALUES (:id, :event, :time, :actor, :target, :request_id, :result, :dedupe_key, :service_id, :details)
            ON CONFLICT (dedupe_key) DO NOTHING
        """, id=event_id or uuid4().hex, event=event_type, time=self.timestamp(now), actor=actor_id, target=target_id,
           request_id=request_id, result=result, dedupe_key=dedupe_key, service_id=service_id,
           details=json.dumps(details, separators=(",", ":")) if details is not None else None)


@contextmanager
def security_write(*, administrative=False, read_only=False):
    store = storage.active_store()
    if store is sqlite:
        store.init_db()
        try:
            with store._connect(None) as connection:
                if not read_only:
                    connection.execute("BEGIN IMMEDIATE")
                transaction = SecurityTransaction(connection, lambda sql: sql, False, store)
                yield transaction
        except sqlite3.Error:
            raise storage.DatabaseError("Security transaction failed") from None
    else:
        from sqlalchemy import text
        with store._transaction("Security transaction failed") as connection:
            connection.execute(text("SET LOCAL search_path = public, pg_catalog, pg_temp"))
            if administrative:
                guard = connection.execute(text("SELECT id FROM public.security_admin_guard WHERE id = 1 FOR UPDATE"))
                if guard.scalar_one_or_none() is None:
                    raise storage.DatabaseError("Security administration requires the schema guard")
            transaction = SecurityTransaction(connection, text, True, store)
            yield transaction
    for callback in transaction.callbacks:
        callback()
