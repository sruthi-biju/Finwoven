"""Argon2id password hashing (argon2-cffi defaults follow RFC 9106 recommendations)."""

from __future__ import annotations

from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return _hasher.hash("finwoven-timing-equaliser")


def verify_password(password_hash: str | None, password: str) -> bool:
    """Constant-work verify: unknown users still cost one Argon2 verification."""
    target = password_hash or _dummy_hash()
    try:
        ok = _hasher.verify(target, password)
    except VerifyMismatchError, VerificationError, InvalidHashError:
        return False
    return ok and password_hash is not None


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)
