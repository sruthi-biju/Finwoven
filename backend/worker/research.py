"""Daily sector dossier refresh (Phase 5B, WEALTH-02), only when FINWOVEN_FEATURE_WEALTH is on.

Research is cached once per sector, not per customer (handbook §18.11). Each refresh computes
the dossier as of now and replaces the sector's current cached version (the old one is kept as
superseded), so the sector list shows freshness flags without recomputing every dossier."""

from __future__ import annotations

import json
import uuid
from datetime import UTC

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import tenant_transaction
from app.market_intelligence import store
from app.market_intelligence.dossier import Point


async def refresh_dossiers(engine: AsyncEngine, institution_id: uuid.UUID | None = None) -> int:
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
            keys = [r[0] for r in (await conn.execute(text("SELECT sector_key FROM sector"))).all()]
        for key in keys:
            async with tenant_transaction(engine, inst) as conn:
                now = (await conn.execute(text("SELECT clock_timestamp()"))).scalar_one()
                point = Point(now.astimezone(UTC).date(), now)
                content = await store.dossier(conn, key, point)
                if content is None:
                    continue
                await conn.execute(
                    text(
                        "UPDATE sector_dossier_version SET status = 'superseded',"
                        " superseded_at = clock_timestamp() WHERE sector_key = :k"
                        " AND status = 'current'"
                    ),
                    {"k": key},
                )
                await conn.execute(
                    text(
                        "INSERT INTO sector_dossier_version (institution_id, sector_key,"
                        " valid_at, known_at, content, inputs) VALUES (:inst, :k, :v, :t,"
                        " CAST(:content AS jsonb), CAST(:inputs AS jsonb))"
                    ),
                    {
                        "inst": inst,
                        "k": key,
                        "v": point.valid_at,
                        "t": point.known_at,
                        "content": json.dumps(content),
                        "inputs": json.dumps(content["inputs"]),
                    },
                )
                done += 1
    return done
