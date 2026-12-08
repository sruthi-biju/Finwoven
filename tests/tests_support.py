"""Helpers shared by tests (kept out of the application packages)."""

from __future__ import annotations

from functools import lru_cache

from argon2 import PasswordHasher


@lru_cache(maxsize=1)
def argon2_hash_for_tests(password: str = "synthetic-test-password") -> str:
    return PasswordHasher().hash(password)
