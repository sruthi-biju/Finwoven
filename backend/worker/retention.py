"""Retention (handbook GOV): once a day the worker deletes, institution by institution,
assistant gap records older than FINWOVEN_ASSISTANT_GAP_RETENTION_DAYS and wealth idempotency
keys older than WEALTH_REQUEST_RETENTION_DAYS (a retry after that writes a new version)."""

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
}


async def _purge(engine: AsyncEngine, statement: str, retention_days: int) -> int:
    async with engine.begin() as conn:
        rows = (await conn.execute(text("SELECT * FROM worker_institution_ids()"))).all()
    removed = 0
    for (inst,) in rows:
        async with tenant_transaction(engine, inst) as conn:
            res = await conn.execute(text(statement), {"days": retention_days})
            removed += res.rowcount or 0
    return removed


async def purge_assistant_gaps(engine: AsyncEngine, retention_days: int) -> int:
    return await _purge(engine, _PURGE["assistant_gap"], retention_days)


async def purge_wealth_requests(
    engine: AsyncEngine, retention_days: int = WEALTH_REQUEST_RETENTION_DAYS
) -> int:
    return await _purge(engine, _PURGE["wealth_request"], retention_days)
