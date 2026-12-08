"""`dev.py token`: issue a short-lived HS256 machine token (tests and machine clients only)."""

from __future__ import annotations

import uuid

from app.auth import machine_tokens
from app.core.settings import get_settings


def run(*, institution_id: str, subject: str, scopes: list[str], minutes: int) -> int:
    settings = get_settings()
    token = machine_tokens.issue(
        settings,
        institution_id=uuid.UUID(institution_id),
        subject=subject,
        scopes=set(scopes),
        minutes=minutes,
    )
    print(token)
    return 0
