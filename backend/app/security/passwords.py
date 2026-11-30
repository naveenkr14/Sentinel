"""Argon2id password hashing and verification."""

from __future__ import annotations

import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError


_HASHER = PasswordHasher(type=Type.ID)
# Generated at process start so invalid-user attempts take the same verify path
# as existing users without embedding a usable password in source.
DUMMY_PASSWORD_HASH = _HASHER.hash(secrets.token_urlsafe(32))


def hash_password(password: str) -> str:
    """Hash one plaintext password with Argon2id."""

    return _HASHER.hash(password)


def verify_password(password: str, encoded_hash: str) -> bool:
    """Verify a password, returning False for mismatches and malformed hashes."""

    try:
        return bool(_HASHER.verify(encoded_hash, password))
    except (VerifyMismatchError, InvalidHashError, VerificationError, TypeError, ValueError):
        return False
