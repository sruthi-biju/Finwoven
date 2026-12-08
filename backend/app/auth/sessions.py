"""Server-side browser sessions stored in PostgreSQL (ADR-013).

The cookie holds a 256-bit random token; the database stores only its SHA-256. Sessions expire
after FINWOVEN_SESSION_IDLE_MINUTES idle and FINWOVEN_SESSION_ABSOLUTE_HOURS absolute, are
replaced at every login (rotation) and deleted at logout. The CSRF token is an HMAC of the session
token under FINWOVEN_SESSION_SECRET, so it is bound to the session and needs no storage.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.identity import AuthenticatedUser
from app.auth.principal import Principal
from app.core.db import tenant_transaction
from app.core.settings import Settings

SECURE_COOKIE_NAME = "__Host-finwoven_session"
INSECURE_COOKIE_NAME = "finwoven_session"  # only if FINWOVEN_COOKIE_SECURE=false (never in demo)
TOUCH_INTERVAL = timedelta(seconds=60)


def cookie_name(settings: Settings) -> str:
    return SECURE_COOKIE_NAME if settings.cookie_secure else INSECURE_COOKIE_NAME


def _now() -> datetime:
    return datetime.now(UTC)


def new_token() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")


def token_hash(token: str) -> bytes | None:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    except binascii.Error, ValueError:
        return None
    if len(raw) != 32:
        return None
    return hashlib.sha256(raw).digest()


def csrf_token(settings: Settings, token: str) -> str:
    key = settings.session_secret.get_secret_value().encode("utf-8")
    return hmac.new(key, b"csrf:" + token.encode("ascii"), hashlib.sha256).hexdigest()


def csrf_matches(settings: Settings, token: str, presented: str | None) -> bool:
    return bool(presented) and hmac.compare_digest(csrf_token(settings, token), presented or "")


@dataclass(frozen=True)
class SessionInfo:
    token: str
    principal: Principal
    absolute_expires_at: datetime


async def create_session(
    engine: AsyncEngine, settings: Settings, user: AuthenticatedUser
) -> SessionInfo:
    token = new_token()
    digest = token_hash(token)
    now = _now()
    absolute = now + timedelta(hours=settings.session_absolute_hours)
    idle = min(now + timedelta(minutes=settings.session_idle_minutes), absolute)
    async with tenant_transaction(engine, user.institution_id) as conn:
        await conn.execute(
            text(
                "INSERT INTO user_session (session_hash, user_id, institution_id, created_at, "
                "last_seen_at, idle_expires_at, absolute_expires_at) "
                "VALUES (:h, :uid, :iid, :now, :now, :idle, :abs)"
            ),
            {
                "h": digest,
                "uid": user.user_id,
                "iid": user.institution_id,
                "now": now,
                "idle": idle,
                "abs": absolute,
            },
        )
    principal = Principal(
        kind="user",
        subject=str(user.user_id),
        institution_id=user.institution_id,
        role=user.role,
        username=user.username,
        display_name=user.display_name,
    )
    return SessionInfo(token=token, principal=principal, absolute_expires_at=absolute)


async def resolve_session(engine: AsyncEngine, settings: Settings, token: str) -> Principal | None:
    digest = token_hash(token)
    if digest is None:
        return None
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT user_id, institution_id, username, display_name, role, is_active, "
                    "idle_expires_at, absolute_expires_at FROM auth_lookup_session(:h)"
                ),
                {"h": digest},
            )
        ).one_or_none()
    now = _now()
    if row is None:
        return None
    if not row.is_active or now >= row.idle_expires_at or now >= row.absolute_expires_at:
        await delete_session(engine, row.institution_id, token)
        return None
    new_idle = min(now + timedelta(minutes=settings.session_idle_minutes), row.absolute_expires_at)
    if new_idle - row.idle_expires_at >= TOUCH_INTERVAL:
        async with tenant_transaction(engine, row.institution_id) as conn:
            await conn.execute(
                text(
                    "UPDATE user_session SET last_seen_at = :now, idle_expires_at = :idle "
                    "WHERE session_hash = :h"
                ),
                {"now": now, "idle": new_idle, "h": digest},
            )
    return Principal(
        kind="user",
        subject=str(row.user_id),
        institution_id=row.institution_id,
        role=row.role,
        username=row.username,
        display_name=row.display_name,
    )


async def delete_session(engine: AsyncEngine, institution_id: UUID, token: str) -> None:
    digest = token_hash(token)
    if digest is None:
        return
    async with tenant_transaction(engine, institution_id) as conn:
        await conn.execute(text("DELETE FROM user_session WHERE session_hash = :h"), {"h": digest})


async def purge_expired(engine: AsyncEngine, institution_id: UUID) -> int:
    async with tenant_transaction(engine, institution_id) as conn:
        result = await conn.execute(
            text(
                "DELETE FROM user_session WHERE idle_expires_at <= now() "
                "OR absolute_expires_at <= now()"
            )
        )
    return int(result.rowcount or 0)
