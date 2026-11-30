"""Reusable authentication and role dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Callable

from fastapi import Depends, HTTPException, Request

from app import config
from app.models import db
from app.models.schemas import UserRole, UserStatus
from app.security.sessions import hash_session_token


@dataclass(frozen=True)
class AuthenticatedUser:
    id: int
    username: str
    role: UserRole
    status: UserStatus
    preview: bool = False


def is_local_preview(request: Request) -> bool:
    return (
        config.LOCAL_PREVIEW
        and request.client is not None
        and request.client.host == "127.0.0.1"
        and request.url.hostname == "127.0.0.1"
        and request.headers.get("origin") == "http://127.0.0.1:5174"
    )


def _authentication_required() -> HTTPException:
    return HTTPException(status_code=401, detail="Authentication required")


def require_authenticated_user(request: Request) -> AuthenticatedUser:
    """Allow the local preview identity or require a valid session."""
    if config.HOSTED_DEMO and request.method in {"GET", "HEAD"}:
        return AuthenticatedUser(id=0, username="Hosted demo", role="ANALYST", status="ACTIVE", preview=True)
    if is_local_preview(request):
        return AuthenticatedUser(id=0, username="Local Preview", role="ANALYST", status="ACTIVE", preview=True)
    return require_session_user(request)


def require_session_user(request: Request) -> AuthenticatedUser:
    """Resolve the active user from a valid opaque session cookie."""

    token = request.cookies.get(config.SESSION_COOKIE_NAME)
    if not token:
        raise _authentication_required()
    token_hash = hash_session_token(token)
    record = db.get_session_with_user(token_hash)
    if record is None:
        raise _authentication_required()

    now = datetime.now(UTC)
    try:
        expires_at = datetime.fromisoformat(record["expires_at"])
        last_seen_at = datetime.fromisoformat(record["last_seen_at"])
    except (KeyError, TypeError, ValueError):
        db.revoke_session(token_hash)
        raise _authentication_required()
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if last_seen_at.tzinfo is None:
        last_seen_at = last_seen_at.replace(tzinfo=UTC)
    if record["revoked_at"] is not None or record["status"] != "ACTIVE":
        raise _authentication_required()
    if now >= expires_at or (now - last_seen_at).total_seconds() > config.SESSION_IDLE_SECONDS:
        db.revoke_session(token_hash)
        raise _authentication_required()

    db.touch_session(record["id"], now)
    return AuthenticatedUser(
        id=int(record["user_id"]),
        username=str(record["username"]),
        role=record["role"],
        status=record["status"],
    )


def require_role(*roles: UserRole) -> Callable[..., AuthenticatedUser]:
    """Build one reusable dependency for future role-restricted routes."""

    def dependency(user: AuthenticatedUser = Depends(require_authenticated_user)) -> AuthenticatedUser:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user

    return dependency
