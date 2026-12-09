"""HS256 bearer tokens for tests and scoped machine clients only (ADR-013).

Never accepted from a browser: a request that carries a session cookie or an Origin header with a
bearer token is rejected. Lifetime is capped by FINWOVEN_MACHINE_TOKEN_MAX_MINUTES.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt

from app.auth.principal import MACHINE_SCOPES, Principal
from app.core.settings import Settings

ISSUER = "finwoven-local"
AUDIENCE = "finwoven-machine"
ALGORITHM = "HS256"


class MachineTokenError(Exception):
    pass


def _key(settings: Settings) -> str:
    key = settings.machine_token_secret.get_secret_value()
    if len(key) < 32:
        raise MachineTokenError("machine token secret is not configured")
    return key


def issue(
    settings: Settings,
    *,
    institution_id: UUID,
    subject: str,
    scopes: set[str],
    minutes: int,
) -> str:
    unknown = scopes - MACHINE_SCOPES
    if unknown:
        raise MachineTokenError(f"unknown scopes: {sorted(unknown)}")
    if not 1 <= minutes <= settings.machine_token_max_minutes:
        raise MachineTokenError(f"lifetime must be 1..{settings.machine_token_max_minutes} minutes")
    now = datetime.now(UTC)
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": subject,
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(minutes=minutes),
        "jti": uuid.uuid4().hex,
        "inst": str(institution_id),
        "scope": " ".join(sorted(scopes)),
    }
    return jwt.encode(claims, _key(settings), algorithm=ALGORITHM)


def verify(settings: Settings, token: str) -> Principal:
    try:
        claims = jwt.decode(
            token,
            _key(settings),
            algorithms=[ALGORITHM],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "nbf", "sub", "aud", "iss", "jti"]},
            leeway=5,
        )
    except jwt.PyJWTError as exc:
        raise MachineTokenError("invalid token") from exc
    lifetime = int(claims["exp"]) - int(claims["iat"])
    if lifetime > settings.machine_token_max_minutes * 60:
        raise MachineTokenError("token lifetime exceeds the configured maximum")
    try:
        institution_id = UUID(str(claims["inst"]))
    except (KeyError, ValueError) as exc:
        raise MachineTokenError("invalid institution claim") from exc
    scopes = frozenset(str(claims.get("scope", "")).split()) & MACHINE_SCOPES
    return Principal(
        kind="machine",
        subject=str(claims["sub"]),
        institution_id=institution_id,
        scopes=scopes,
    )
