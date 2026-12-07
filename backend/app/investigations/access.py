"""Authenticate a human for each case operation and enforce resource scope."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fastapi import HTTPException

from app import config, storage
from app.security import policy
from app.security.persistence import demo_mode, security_write


@dataclass(frozen=True)
class CasePrincipal:
    user_id: int
    session_hash: str | None = field(default=None, repr=False)
    verified_password_hash: str | None = field(default=None, repr=False)


def require_enabled():
    if not config.INVESTIGATIONS_ENABLED or demo_mode() or config.LOCAL_PREVIEW:
        raise HTTPException(403, "Insufficient permissions")


def utc(value):
    when = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return when.astimezone(UTC) if when.tzinfo else when.replace(tzinfo=UTC)


def utc_text(value):
    return utc(value).isoformat(timespec="microseconds")


def user_role(tx, user_id):
    lock = " FOR SHARE" if tx.postgres else ""
    row = tx.execute("SELECT role, access_role, status, password_hash FROM users WHERE id = :id" + lock,
                     id=user_id).fetchone()
    if row is None or row[2] != "ACTIVE":
        return None, None
    return policy.effective_role(row[0], row[1]), row[3]


def _session_active(tx, principal):
    lock = " FOR SHARE" if tx.postgres else ""
    row = tx.execute("""SELECT expires_at, last_seen_at FROM sessions
        WHERE token_hash = :token AND user_id = :user AND revoked_at IS NULL""" + lock,
        token=principal.session_hash, user=principal.user_id).fetchone()
    if row is None:
        return False
    now = datetime.now(UTC)
    try:
        return now < utc(row[0]) and (now - utc(row[1])).total_seconds() <= config.SESSION_IDLE_SECONDS
    except (TypeError, ValueError):
        return False


@contextmanager
def authorized(principal, permission, *, write=False):
    require_enabled()
    try:
        with security_write(read_only=not write) as tx:
            if not write and not tx.postgres:
                tx.execute("BEGIN")
            role, current_hash = user_role(tx, principal.user_id)
            if principal.session_hash is not None:
                if role is None or not _session_active(tx, principal):
                    raise HTTPException(401, "Authentication required")
            elif role is None or principal.verified_password_hash != current_hash:
                raise HTTPException(401, "Authentication required")
            if not policy.permits(role, permission):
                raise HTTPException(403, "Insufficient permissions")
            yield tx, role
    except storage.DatabaseError:
        raise HTTPException(503, "Investigation storage unavailable") from None
