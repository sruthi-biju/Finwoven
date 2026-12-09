"""Append-only audit events (GOV-02). Never store passwords, tokens or personal fields here."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.logging import request_id_var


def _clean(value: Any) -> Any:
    """PostgreSQL jsonb cannot store NUL characters; audit details may echo untrusted input,
    so replace them (U+FFFD) instead of failing the request."""
    if isinstance(value, str):
        return value.replace("\x00", "\ufffd")
    if isinstance(value, dict):
        return {_clean(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


def _dumps(details: dict[str, Any] | None) -> str:
    return json.dumps(_clean(details or {}))


async def record(
    conn: AsyncConnection,
    *,
    institution_id: UUID,
    actor_type: str,
    actor_id: str | None,
    action: str,
    outcome: str,
    target_type: str | None = None,
    target_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Insert inside the caller's tenant transaction (RLS checks institution_id)."""
    await conn.execute(
        text(
            "INSERT INTO audit_event (institution_id, actor_type, actor_id, action, outcome, "
            "target_type, target_id, request_id, details) VALUES (:iid, :atype, :aid, :action, "
            ":outcome, :ttype, :tid, :rid, CAST(:details AS jsonb))"
        ),
        {
            "iid": institution_id,
            "atype": actor_type,
            "aid": actor_id,
            "action": action,
            "outcome": outcome,
            "ttype": target_type,
            "tid": target_id,
            "rid": request_id_var.get(),
            "details": _dumps(details),
        },
    )


async def record_pre_auth(
    conn: AsyncConnection,
    *,
    institution_id: UUID | None,
    actor_id: str | None,
    action: str,
    outcome: str,
    details: dict[str, Any] | None = None,
) -> None:
    """Auth events before a tenant is known go through the auth_record_event() definer function."""
    await conn.execute(
        text(
            "SELECT auth_record_event(:iid, 'anonymous', :aid, :action, :outcome, :rid, "
            "CAST(:details AS jsonb))"
        ),
        {
            "iid": institution_id,
            "aid": actor_id,
            "action": action,
            "outcome": outcome,
            "rid": request_id_var.get(),
            "details": _dumps(details),
        },
    )
