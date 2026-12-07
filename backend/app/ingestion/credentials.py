"""Scoped, revocable machine credentials, independent of browser sessions."""

import hashlib
import hmac
import re
import secrets
from time import time
from uuid import uuid4

from fastapi import HTTPException

from app import config, storage
from app.infrastructure import telemetry
from app.security.admin import AdminDenied, Operator, _administer
from app.security.persistence import demo_mode, security_write
from app.security.policy import SERVICE_CREDENTIALS_MANAGE

INGEST = "transactions:ingest"
BATCH = "transactions:batch_ingest"
SCOPES = frozenset({INGEST, BATCH})
KEY_FORMAT = re.compile(r"snt_([0-9a-f]{32})\.([A-Za-z0-9_-]{43})")


def _management_allowed():
    if demo_mode() or config.LOCAL_PREVIEW:
        raise AdminDenied("Service credential administration is unavailable in demo and preview mode")


def _create(transaction, actor, label, scopes, ttl_days):
    identifier = uuid4().hex
    secret = f"snt_{identifier}.{secrets.token_urlsafe(32)}"
    now = int(time())
    expires = now + ttl_days * 86400
    transaction.execute("""
        INSERT INTO service_credentials(id, label, secret_hash, scopes, created_at, expires_at)
        VALUES (:id, :label, :hash, :scopes, :now, :expires)
    """, id=identifier, label=label, hash=hashlib.sha256(secret.encode("ascii")).hexdigest(),
        scopes=" ".join(sorted(scopes)), now=now, expires=expires)
    transaction.event("SERVICE_CREDENTIAL_CREATED", actor_id=actor.user_id, service_id=identifier)
    return {"id": identifier, "key": secret, "expires_at": expires, "scopes": sorted(scopes)}


def _validate_lifetime(ttl_days):
    if not 1 <= ttl_days <= 365:
        raise storage.DatabaseError("Credential lifetime must be 1 to 365 days")


def create(actor: Operator, label: str, scopes: list[str], ttl_days: int):
    _management_allowed()
    _validate_lifetime(ttl_days)
    selected = frozenset(scopes)
    if not 1 <= len(label.strip()) <= 80 or not selected or not selected <= SCOPES:
        raise storage.DatabaseError("Provide a 1 to 80 character label and explicit supported scopes")
    return _administer(actor, SERVICE_CREDENTIALS_MANAGE,
                       lambda tx: _create(tx, actor, label.strip(), selected, ttl_days))


def _revocation(transaction, actor, identifier):
    row = transaction.execute("""
        UPDATE service_credentials SET revoked_at = :now WHERE id = :id AND revoked_at IS NULL
        RETURNING label, scopes
    """, now=int(time()), id=identifier).fetchone()
    if row is None:
        raise storage.DatabaseError("Active service credential not found")
    transaction.event("SERVICE_CREDENTIAL_REVOKED", actor_id=actor.user_id, service_id=identifier)
    return row


def revoke(actor: Operator, identifier: str):
    _management_allowed()

    def operation(transaction):
        _revocation(transaction, actor, identifier)
        return {"id": identifier, "revoked": True}

    return _administer(actor, SERVICE_CREDENTIALS_MANAGE, operation)


def rotate(actor: Operator, identifier: str, ttl_days: int):
    _management_allowed()
    _validate_lifetime(ttl_days)

    def operation(transaction):
        row = _revocation(transaction, actor, identifier)
        return _create(transaction, actor, row[0], row[1].split(), ttl_days)

    return _administer(actor, SERVICE_CREDENTIALS_MANAGE, operation)


def list_credentials(actor: Operator, after_id: str = ""):
    _management_allowed()

    def listing(transaction):
        rows = transaction.execute("""
            SELECT id, label, scopes, created_at, expires_at, revoked_at
            FROM service_credentials WHERE id > :after ORDER BY id LIMIT 100
        """, after=after_id).fetchall()
        return [dict(row._mapping if transaction.postgres else row) for row in rows]

    return _administer(actor, SERVICE_CREDENTIALS_MANAGE, listing, write=False)


@telemetry.tracked("auth", "service")
def authorize_key(raw: str, scope: str) -> str:
    matched = KEY_FORMAT.fullmatch(raw)
    if matched is None:
        raise HTTPException(401, "Invalid service credential", headers={"WWW-Authenticate": "Bearer"})
    identifier = matched[1]
    with security_write(read_only=True) as transaction:
        row = _record(transaction, identifier, lock=False)
    hashed = hashlib.sha256(raw.encode("ascii")).hexdigest()
    if not hmac.compare_digest(hashed, row[0] if row is not None else "0" * 64):
        raise HTTPException(401, "Invalid service credential", headers={"WWW-Authenticate": "Bearer"})
    _require_scope(row, scope)
    return identifier


def _record(transaction, identifier: str, *, lock: bool):
    suffix = " FOR SHARE" if lock and transaction.postgres else ""
    return transaction.execute(
        "SELECT secret_hash, scopes, expires_at, revoked_at FROM service_credentials WHERE id = :id" + suffix,
        id=identifier,
    ).fetchone()


def _require_scope(row, scope):
    if row is None or row[3] is not None or row[2] <= int(time()):
        raise HTTPException(401, "Invalid service credential", headers={"WWW-Authenticate": "Bearer"})
    if scope not in row[1].split():
        raise HTTPException(403, "Insufficient permissions")


def reauthorize(transaction, identifier: str, scope: str):
    _require_scope(_record(transaction, identifier, lock=True), scope)
