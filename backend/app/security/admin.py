"""Authenticated backend user administration with atomic security events."""

from dataclasses import dataclass, field
from datetime import UTC, datetime

from app import storage
from app.security import policy
from app.security.audit import record_rejection
from app.security.passwords import DUMMY_PASSWORD_HASH, hash_password, verify_password
from app.security.persistence import demo_mode, security_write


class AdminDenied(storage.DatabaseError):
    """A CLI operator cannot perform the requested operation."""


@dataclass(frozen=True)
class Operator:
    user_id: int
    verified_hash: str = field(repr=False)


def _check_mode():
    if demo_mode():
        raise AdminDenied("Security administration is unavailable in demo mode")


def authenticate_operator(username: str, password: str) -> Operator:
    _check_mode()
    user = storage.get_user_by_username(username)
    eligible = user is not None and user["status"] == "ACTIVE"
    encoded = user["password_hash"] if eligible else DUMMY_PASSWORD_HASH
    if not verify_password(password, encoded) or not eligible:
        record_rejection("ADMIN_AUTH_FAILED")
        raise AdminDenied("Invalid credentials")
    return Operator(user["id"], encoded)


def _authorize(transaction, actor: Operator, permission: str):
    current = transaction.user(actor.user_id, lock=True)
    if (current is None or current["status"] != "ACTIVE" or current["password_hash"] != actor.verified_hash
            or not policy.permits(policy.effective_role(current["role"], current["access_role"]), permission)):
        raise AdminDenied("Insufficient permissions")


def _safe_user(row) -> dict:
    return {**{key: row[key] for key in ("id", "username", "status")},
            "role": policy.effective_role(row["role"], row["access_role"])}


def _role_columns(role: str):
    if role not in policy.ROLE_PERMISSIONS:
        raise storage.DatabaseError("Unsupported security role")
    return ("ADMIN", None) if role == "ADMIN" else ("ANALYST", role)


def _new_user(transaction, username, encoded, role, actor_id=None):
    legacy, access_role = _role_columns(role)
    now = transaction.timestamp(datetime.now(UTC))
    row = transaction.execute("""
        INSERT INTO users(username, password_hash, role, access_role, status, created_at, updated_at)
        VALUES (:username, :encoded, :role, :access_role, 'ACTIVE', :now, :now)
        RETURNING id, username, role, access_role, status
    """, username=username, encoded=encoded, role=legacy, access_role=access_role, now=now).fetchone()
    safe = _safe_user(row._mapping if transaction.postgres else row)
    transaction.event("USER_CREATED", actor_id=actor_id, target_id=safe["id"])
    return safe


def _username(value):
    normalized = value.strip().lower()
    if not normalized or len(normalized) > 320:
        raise storage.DatabaseError("Username must contain 1 to 320 characters")
    return normalized


def _target(transaction, username):
    row = transaction.execute("SELECT id FROM users WHERE lower(username) = :username",
                              username=_username(username)).fetchone()
    if row is None:
        raise storage.DatabaseError("User not found")
    return transaction.user(row[0], lock=True)


def _revoke(transaction, user_id, now):
    return transaction.execute(
        "UPDATE sessions SET revoked_at = :now WHERE user_id = :id AND revoked_at IS NULL",
        now=now, id=user_id,
    ).rowcount


def _administer(actor, permission, action, *, write=True):
    _check_mode()
    try:
        with security_write(administrative=write) as transaction:
            _authorize(transaction, actor, permission)
            return action(transaction)
    except AdminDenied:
        record_rejection("ADMIN_DENIED", actor_id=actor.user_id)
        raise
    except storage.DatabaseError:
        record_rejection("ADMIN_FAILED", actor_id=actor.user_id)
        raise


def create_user(actor: Operator, username: str, password: str, role: str):
    encoded = hash_password(password)
    name = _username(username)

    def create(transaction):
        _authorize(transaction, actor, policy.ROLES_ASSIGN)
        return _new_user(transaction, name, encoded, role, actor.user_id)

    return _administer(actor, policy.USERS_CREATE, create)


def change_user(actor: Operator, username: str, *, role: str | None = None, status: str | None = None):
    if (role is None) == (status is None) or (status is not None and status not in {"ACTIVE", "DISABLED"}):
        raise storage.DatabaseError("Specify one supported role or account status")
    permission = policy.ROLES_ASSIGN if role is not None else policy.USERS_UPDATE

    def change(transaction):
        user = _target(transaction, username)
        legacy, access = _role_columns(role) if role is not None else (user["role"], user["access_role"])
        next_status = status if status is not None else user["status"]
        if (legacy, access, next_status) == (user["role"], user["access_role"], user["status"]):
            return _safe_user(user)
        if user["role"] == "ADMIN" and user["status"] == "ACTIVE" and (legacy != "ADMIN" or next_status != "ACTIVE"):
            remaining = transaction.execute(
                "SELECT count(*) FROM users WHERE role = 'ADMIN' AND status = 'ACTIVE' AND id <> :id",
                id=user["id"],
            ).fetchone()[0]
            if not remaining:
                raise storage.DatabaseError("Cannot remove the final active administrator")
        now = transaction.timestamp(datetime.now(UTC))
        transaction.execute("""
            UPDATE users SET role = :role, access_role = :access_role, status = :status, updated_at = :now
            WHERE id = :id
        """, role=legacy, access_role=access, status=next_status, now=now, id=user["id"])
        _revoke(transaction, user["id"], now)
        event = "ROLE_CHANGED" if role is not None else ("USER_DISABLED" if status == "DISABLED" else "USER_ENABLED")
        transaction.event(event, actor_id=actor.user_id, target_id=user["id"])
        return _safe_user(transaction.user(user["id"]))

    return _administer(actor, permission, change)


def revoke_sessions(actor: Operator, username: str):
    def revoke(transaction):
        user_id = _target(transaction, username)["id"]
        count = _revoke(transaction, user_id, transaction.timestamp(datetime.now(UTC)))
        transaction.event("SESSION_REVOKED", actor_id=actor.user_id, target_id=user_id)
        return {"revoked": count}

    return _administer(actor, policy.SESSIONS_REVOKE, revoke)


def _reset(transaction, username, encoded, actor_id=None, *, admins_only=False):
    user = _target(transaction, username)
    if admins_only and user["role"] != "ADMIN":
        raise storage.DatabaseError("The specified user is not an ADMIN")
    now = transaction.timestamp(datetime.now(UTC))
    transaction.execute("UPDATE users SET password_hash = :encoded, updated_at = :now WHERE id = :id",
                        encoded=encoded, now=now, id=user["id"])
    _revoke(transaction, user["id"], now)
    transaction.event("PASSWORD_RESET", actor_id=actor_id, target_id=user["id"])
    return _safe_user(user)


def reset_password(actor: Operator, username: str, password: str):
    encoded = hash_password(password)
    return _administer(actor, policy.USERS_UPDATE,
                       lambda transaction: _reset(transaction, username, encoded, actor.user_id))


def list_users(actor: Operator, after_id: int = 0):
    def listing(transaction):
        rows = transaction.execute("""
            SELECT id, username, role, access_role, status FROM users WHERE id > :after ORDER BY id LIMIT 100
        """, after=after_id).fetchall()
        return [_safe_user(row._mapping if transaction.postgres else row) for row in rows]

    return _administer(actor, policy.USERS_READ, listing, write=False)


def list_events(actor: Operator):
    def listing(transaction):
        rows = transaction.execute("""
            SELECT id, event_type, occurred_at, actor_id, target_id, request_id, result, service_id, details
            FROM security_events ORDER BY occurred_at DESC, id LIMIT 100
        """).fetchall()
        return [dict(row._mapping if transaction.postgres else row) for row in rows]

    return _administer(actor, policy.SECURITY_AUDIT_READ, listing, write=False)


def create_admin_as_database_operator(username: str, password: str):
    _check_mode()
    encoded = hash_password(password)
    with security_write(administrative=True) as transaction:
        return _new_user(transaction, _username(username), encoded, "ADMIN")


def reset_admin_as_database_operator(username: str, password: str):
    _check_mode()
    encoded = hash_password(password)
    with security_write(administrative=True) as transaction:
        return _reset(transaction, username, encoded, admins_only=True)
