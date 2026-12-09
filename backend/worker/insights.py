"""Insight refresh loop (Phase 3 S7). The dispatcher queues a party when it sees `party.changed`;
this module recomputes queued parties in their institution's RLS scope and stores a new decision
snapshot (app.intelligence.runner). Runs on PostgreSQL only, so a Neo4j outage does not delay it.

Once a day each institution's parties whose current snapshot is older than today (or that have
none) are queued again, because time-based rules (maturity windows, lookbacks) move with the
date. Merged parties are not computed; their current snapshot is superseded.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.db import tenant_transaction
from app.core.logging import get_logger
from app.core.temporal import AsOf
from app.intelligence import rules, runner

log = get_logger("finwoven.worker.insights")
MAX_ERROR_LENGTH = 500
LEASE_SECONDS = 120

_ENQUEUE = text(
    "INSERT INTO insight_refresh (institution_id, party_id, reason) VALUES (:inst, :party, :reason)"
    " ON CONFLICT (institution_id, party_id) DO UPDATE SET reason = EXCLUDED.reason,"
    " requested_at = now(), attempts = 0, last_error = NULL"
)
_CLAIM = text(
    """
    UPDATE insight_refresh q SET leased_until = now() + make_interval(secs => :lease),
           attempts = q.attempts + 1
    WHERE (q.institution_id, q.party_id) IN (
        SELECT institution_id, party_id FROM insight_refresh
        WHERE (leased_until IS NULL OR leased_until < now()) AND attempts < :max_attempts
        ORDER BY requested_at FOR UPDATE SKIP LOCKED LIMIT :batch)
    RETURNING q.institution_id, q.party_id, q.reason, q.requested_at
    """
)


@dataclass
class RefreshResult:
    claimed: int = 0
    computed: int = 0
    skipped_merged: int = 0
    failed: int = 0


async def enqueue(
    conn: AsyncConnection, institution_id: uuid.UUID, party_id: uuid.UUID, reason: str
) -> None:
    await conn.execute(_ENQUEUE, {"inst": institution_id, "party": party_id, "reason": reason})


async def refresh_party(
    engine: AsyncEngine,
    institution_id: uuid.UUID,
    party_id: uuid.UUID,
    trigger: str,
    *,
    now: datetime | None = None,
) -> int | None:
    """Compute and store one party's insights as of today / now. Returns the snapshot id, or
    None for a merged or unknown party."""
    now = now or datetime.now(UTC)
    async with tenant_transaction(engine, institution_id) as conn:
        status = (
            await conn.execute(
                text("SELECT status FROM party WHERE party_id = :p FOR SHARE"), {"p": party_id}
            )
        ).scalar_one_or_none()
        if status is None or status == "merged":
            await conn.execute(
                text(
                    "UPDATE decision_snapshot SET status = 'superseded',"
                    " superseded_at = clock_timestamp(), supersede_reason = 'merged'"
                    " WHERE party_id = :p AND status = 'current'"
                ),
                {"p": party_id},
            )
            return None
        known = (await conn.execute(text("SELECT clock_timestamp()"))).scalar_one()
        point = AsOf.resolve(now.astimezone(UTC).date(), known, now=known)
        active = await rules.load_active(conn)
        out = await runner.compute(conn, party_id, point, active)
        return await runner.store(
            conn,
            institution_id=institution_id,
            party_id=party_id,
            point=point,
            active=active,
            out=out,
            trigger=trigger,
        )


async def process_refresh(
    engine: AsyncEngine, *, batch: int = 20, max_attempts: int = 5
) -> RefreshResult:
    result = RefreshResult()
    async with engine.begin() as conn:
        claimed = (
            await conn.execute(
                _CLAIM, {"lease": LEASE_SECONDS, "batch": batch, "max_attempts": max_attempts}
            )
        ).all()
    result.claimed = len(claimed)
    for row in claimed:
        try:
            snap = await refresh_party(engine, row.institution_id, row.party_id, row.reason)
        except Exception as exc:  # keep the row with its error; retried after the lease
            result.failed += 1
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE insight_refresh SET last_error = :err WHERE institution_id = :i"
                        " AND party_id = :p"
                    ),
                    {
                        "err": f"{type(exc).__name__}: {exc}"[:MAX_ERROR_LENGTH],
                        "i": row.institution_id,
                        "p": row.party_id,
                    },
                )
            log.warning("insight_refresh_failed", error_type=type(exc).__name__)
            continue
        if snap is None:
            result.skipped_merged += 1
        else:
            result.computed += 1
        async with engine.begin() as conn:
            # Delete only if nobody re-queued the party while it was being computed.
            await conn.execute(
                text(
                    "DELETE FROM insight_refresh WHERE institution_id = :i AND party_id = :p"
                    " AND requested_at = :t"
                ),
                {"i": row.institution_id, "p": row.party_id, "t": row.requested_at},
            )
    return result


async def enqueue_daily(
    engine: AsyncEngine,
    *,
    today: datetime | None = None,
    institution_id: uuid.UUID | None = None,
) -> int:
    """Queue every non-merged party whose current snapshot is from an earlier day or missing
    (all institutions, or one)."""
    day = (today or datetime.now(UTC)).astimezone(UTC).date()
    if institution_id is not None:
        institutions = [institution_id]
    else:
        async with engine.begin() as conn:
            # Ids only, through a narrow definer function: RLS hides institution rows.
            rows = (await conn.execute(text("SELECT * FROM worker_institution_ids()"))).all()
        institutions = [r[0] for r in rows]
    queued = 0
    for inst in institutions:
        async with tenant_transaction(engine, inst) as conn:
            res = await conn.execute(
                text(
                    "INSERT INTO insight_refresh (institution_id, party_id, reason)"
                    " SELECT p.institution_id, p.party_id, 'daily' FROM party p"
                    " WHERE p.status <> 'merged' AND NOT EXISTS (SELECT 1 FROM decision_snapshot s"
                    "   WHERE s.party_id = p.party_id AND s.status = 'current'"
                    "     AND s.valid_at >= :day)"
                    " ON CONFLICT (institution_id, party_id) DO NOTHING"
                ),
                {"day": day},
            )
            queued += res.rowcount or 0
    return queued
