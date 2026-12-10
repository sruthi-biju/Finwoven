"""Daily wealth tracking refresh (proposed WEALTH-09/11), only when FINWOVEN_FEATURE_WEALTH is on.

For every customer with an authorised broker account: reconcile, value at the latest prices and
bring their review cases in step (open, update, reopen when due, withdraw when the evidence no
longer holds). One transaction per customer, so one failure does not block the rest."""

from __future__ import annotations

import uuid
from datetime import UTC

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import tenant_transaction
from app.wealth import tracking_store as ts
from worker import research

log = structlog.get_logger()


async def refresh_tracking(engine: AsyncEngine, institution_id: uuid.UUID | None = None) -> int:
    if institution_id is None:
        async with engine.begin() as conn:
            insts = [
                r[0]
                for r in (await conn.execute(text("SELECT * FROM worker_institution_ids()"))).all()
            ]
    else:
        insts = [institution_id]
    done = 0
    for inst in insts:
        async with tenant_transaction(engine, inst) as conn:
            parties = [
                str(r[0])
                for r in (
                    await conn.execute(text("SELECT DISTINCT party_id FROM broker_coverage"))
                ).all()
            ]
        for party in parties:
            try:
                async with tenant_transaction(engine, inst) as conn:
                    now = (await conn.execute(text("SELECT clock_timestamp()"))).scalar_one()
                    await ts.refresh_party(conn, inst, party, now.astimezone(UTC).date(), now)
                done += 1
            except Exception as exc:  # one customer must not stop the rest
                log.warning("tracking_refresh_failed", party=party, error=type(exc).__name__)
    return done


async def daily(engine: AsyncEngine) -> None:
    """The worker's daily wealth jobs: sector dossiers, then customer tracking."""
    sectors = await research.refresh_dossiers(engine)
    if sectors:
        log.info("sector_dossiers_refreshed", sectors=sectors)
    tracked = await refresh_tracking(engine)
    if tracked:
        log.info("wealth_tracking_refreshed", customers=tracked)
