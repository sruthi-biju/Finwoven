"""IdentityProvider seam: local passwords now, an OIDC provider later without route changes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.passwords import verify_password


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: UUID
    institution_id: UUID
    username: str
    display_name: str
    role: str


@dataclass(frozen=True)
class LoginAttempt:
    user: AuthenticatedUser | None
    known_institution_id: UUID | None  # set when the username exists, for audit only


class IdentityProvider(Protocol):
    async def authenticate(self, username: str, password: str) -> LoginAttempt: ...


class LocalPasswordProvider:
    """Checks Argon2id hashes stored in app_user via the auth_lookup_user() definer function."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def authenticate(self, username: str, password: str) -> LoginAttempt:
        async with self._engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT user_id, institution_id, username, display_name, role, "
                        "password_hash, is_active FROM auth_lookup_user(:u)"
                    ),
                    {"u": username.strip().lower()},
                )
            ).one_or_none()
        if row is None:
            verify_password(None, password)  # equalise timing for unknown users
            return LoginAttempt(user=None, known_institution_id=None)
        if not verify_password(row.password_hash, password) or not row.is_active:
            return LoginAttempt(user=None, known_institution_id=row.institution_id)
        return LoginAttempt(
            user=AuthenticatedUser(
                user_id=row.user_id,
                institution_id=row.institution_id,
                username=row.username,
                display_name=row.display_name,
                role=row.role,
            ),
            known_institution_id=row.institution_id,
        )
