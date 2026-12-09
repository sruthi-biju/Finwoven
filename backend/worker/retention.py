"""Retention (handbook GOV): the worker deletes assistant gap records older than
FINWOVEN_ASSISTANT_GAP_RETENTION_DAYS, institution by institution, once a day."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import tenant_transaction


async def purge_assistant_gaps(engine: AsyncEngine, retention_days: int) -> int:
    async with engine.begin() as conn:
        rows = (await conn.execute(text("SELECT * FROM worker_institution_ids()"))).all()
    removed = 0
    for (inst,) in rows:
        async with tenant_transaction(engine, inst) as conn:
            res = await conn.execute(
                text(
                    "DELETE FROM assistant_gap"
                    " WHERE occurred_at < now() - make_interval(days => :days)"
                ),
                {"days": retention_days},
            )
            removed += res.rowcount or 0
    return removed
