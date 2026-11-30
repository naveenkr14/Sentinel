"""Opaque server-side session issuance and cookie helpers."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import Response

from app import config
from app.models import db


def hash_session_token(token: str) -> str:
    """Return the only session-token representation persisted by Sentinel."""

    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_session(user_id: int) -> str:
    """Create a fresh opaque token and persist only its hash."""

    token = secrets.token_urlsafe(32)
    created_at = datetime.now(UTC)
    expires_at = created_at + timedelta(seconds=config.SESSION_ABSOLUTE_SECONDS)
    db.create_session(
        user_id=user_id,
        token_hash=hash_session_token(token),
        created_at=created_at,
        expires_at=expires_at,
        path=None,
    )
    return token


def revoke_cookie_session(token: str | None) -> None:
    if token:
        db.revoke_session(hash_session_token(token))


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
