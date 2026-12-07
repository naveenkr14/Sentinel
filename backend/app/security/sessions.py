"""Opaque server-side session issuance and cookie helpers."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import Response

from app import config
from app import storage as db
from app.security.persistence import demo_mode, security_write


def hash_session_token(token: str) -> str:
    """Return the only session-token representation persisted by Sentinel."""

    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_login_session(user_id: int, verified_hash: str, old_token: str | None, request_id: str | None):
    """Issue a session only if the verified credentials are still current."""
    token = secrets.token_urlsafe(32)
    with security_write() as transaction:
        current = transaction.user(user_id, lock=True)
        if current is None or current["status"] != "ACTIVE" or current["password_hash"] != verified_hash:
            return None
        created_at = datetime.now(UTC)
        expires_at = created_at + timedelta(seconds=config.SESSION_ABSOLUTE_SECONDS)
        now = transaction.timestamp(created_at)
        if old_token:
            transaction.execute("UPDATE sessions SET revoked_at = :now WHERE token_hash = :hash AND revoked_at IS NULL",
                                now=now, hash=hash_session_token(old_token))
        transaction.execute("""
            INSERT INTO sessions(id, token_hash, user_id, created_at, expires_at, last_seen_at)
            VALUES (:id, :hash, :user, :now, :expires, :now)
        """, id=uuid4().hex, hash=hash_session_token(token), user=user_id, now=now,
           expires=transaction.timestamp(expires_at))
        transaction.execute("UPDATE users SET last_login_at = :now, updated_at = :now WHERE id = :id",
                            now=now, id=user_id)
        if not demo_mode():
            transaction.event("LOGIN_SUCCEEDED", actor_id=user_id, request_id=request_id)
    return token, current


def revoke_cookie_session(token: str | None, request_id: str | None = None) -> None:
    if not token:
        return
    with security_write() as transaction:
        row = transaction.execute("""
            UPDATE sessions SET revoked_at = :now WHERE token_hash = :hash AND revoked_at IS NULL
            RETURNING user_id
        """, now=transaction.timestamp(datetime.now(UTC)), hash=hash_session_token(token)).fetchone()
        if row is not None and not demo_mode():
            transaction.event("LOGOUT", actor_id=row[0], request_id=request_id)


def rotate_cookie_session(old_token: str | None, user_id: int) -> str | None:
    if old_token is None:
        return None
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=config.SESSION_ABSOLUTE_SECONDS)
    if db.rotate_session(hash_session_token(old_token), user_id, hash_session_token(token), now, expires_at):
        return token
    return None


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=config.SESSION_COOKIE_NAME,
        value=token,
        max_age=config.SESSION_ABSOLUTE_SECONDS,
        httponly=True,
        secure=config.COOKIE_SECURE,
        samesite=config.COOKIE_SAMESITE,
        path=config.SESSION_COOKIE_PATH,
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(config.SESSION_COOKIE_NAME, path=config.SESSION_COOKIE_PATH)
