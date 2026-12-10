"""Retention (handbook GOV): once a day the worker deletes, institution by institution,
assistant gap records older than FINWOVEN_ASSISTANT_GAP_RETENTION_DAYS and wealth idempotency
keys older than WEALTH_REQUEST_RETENTION_DAYS (a retry after that writes a new version), and
login sessions past their idle or absolute expiry. The full policy is app.audit.retention."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import tenant_transaction

WEALTH_REQUEST_RETENTION_DAYS = 30

# Fixed statements only; the table is never chosen from input.
_PURGE = {
    "assistant_gap": (
        "DELETE FROM assistant_gap WHERE occurred_at < now() - make_interval(days => :days)"
    ),
    "wealth_request": (
        "DELETE FROM wealth_request WHERE created_at < now() - make_interval(days => :days)"
    ),
    "user_session": (
        "DELETE FROM user_session WHERE idle_expires_at <= now() OR absolute_expires_at <= now()"
    ),
}


async def _purge(engine: AsyncEngine, statement: str, retention_days: int) -> int:
    async with engine.begin() as conn:
        rows = (await conn.execute(text("SELECT * FROM worker_institution_ids()"))).all()
    removed = 0
    for (inst,) in rows:
        async with tenant_transaction(engine, inst) as conn:
            params = {"days": retention_days} if ":days" in statement else {}
            res = await conn.execute(text(statement), params)
            removed += res.rowcount or 0
    return removed


async def purge_assistant_gaps(engine: AsyncEngine, retention_days: int) -> int:
    return await _purge(engine, _PURGE["assistant_gap"], retention_days)


async def purge_wealth_requests(
    engine: AsyncEngine, retention_days: int = WEALTH_REQUEST_RETENTION_DAYS
) -> int:
    return await _purge(engine, _PURGE["wealth_request"], retention_days)


async def purge_expired_sessions(engine: AsyncEngine) -> int:
    return await _purge(engine, _PURGE["user_session"], 0)
