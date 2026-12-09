"""Research reads at a bitemporal point (async, API and worker). Fixed SQL only."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.temporal import as_of
from app.market_intelligence.dossier import Point, build

_SOURCE = """
    JOIN research_record rr ON rr.institution_id = {a}.institution_id
                           AND rr.record_id = {a}.record_id
    JOIN research_source rs ON rs.institution_id = rr.institution_id
                           AND rs.source_id = rr.source_id
"""
_SOURCE_COLS = (
    "rs.name AS source_name, rs.synthetic AS source_synthetic,"
    " rs.verified_at AS source_verified_at, rr.ingested_at"
)
# Known at the knowledge instant (system time), whatever its business date.
_KNOWN = "{a}.system_from <= :known_at AND ({a}.system_to IS NULL OR {a}.system_to > :known_at)"


def _params(point: Point) -> dict[str, Any]:
    return {"valid_at": point.valid_at, "known_at": point.known_at}


async def sector_row(conn: AsyncConnection, key: str) -> dict[str, Any] | None:
    row = (
        await conn.execute(
            text(
                "SELECT sector_key, parent_key, name, description, synthetic FROM sector"
                " WHERE sector_key = :k"
            ),
            {"k": key},
        )
    ).first()
    return dict(row._mapping) if row else None


async def dossier(conn: AsyncConnection, key: str, point: Point) -> dict[str, Any] | None:
    sector = await sector_row(conn, key)
    if sector is None:
        return None
    p = {**_params(point), "k": key}
    metrics = (
        await conn.execute(
            text(
                f"SELECT m.*, {_SOURCE_COLS} FROM sector_metric_version m"  # noqa: S608
                f" {_SOURCE.format(a='m')} WHERE m.sector_key = :k AND {as_of('m')}"
                " AND rr.ingested_at <= :known_at"
            ),
            p,
        )
    ).all()
    events = (
        await conn.execute(
            text(
                f"SELECT e.*, {_SOURCE_COLS}, rv.decision AS review_decision"  # noqa: S608
                f" FROM market_event_version e {_SOURCE.format(a='e')}"
                " LEFT JOIN market_event_review rv ON rv.institution_id = e.institution_id"
                "  AND rv.event_version_id = e.version_id AND rv.reviewed_at <= :known_at"
                f" WHERE e.sector_key = :k AND {as_of('e')}"
            ),
            p,
        )
    ).all()
    history = (
        await conn.execute(
            text(
                "SELECT e.event_key, e.stage, e.published_at, e.version_id"  # noqa: S608
                " FROM market_event_version e WHERE e.sector_key = :k"
                f" AND e.valid_from <= :valid_at AND {_KNOWN.format(a='e')}"
            ),
            p,
        )
    ).all()
    sentiment = (
        await conn.execute(
            text(
                f"SELECT s.*, {_SOURCE_COLS} FROM sentiment_window s"  # noqa: S608
                f" {_SOURCE.format(a='s')} WHERE s.sector_key = :k"
                f" AND s.window_end <= :valid_at AND {_KNOWN.format(a='s')}"
                " ORDER BY s.window_end DESC LIMIT 1"
            ),
            p,
        )
    ).first()
    return build(
        sector=sector,
        point=point,
        metrics=[dict(r._mapping) for r in metrics],
        events=[dict(r._mapping) for r in events],
        event_history=[dict(r._mapping) for r in history],
        sentiment=dict(sentiment._mapping) if sentiment else None,
    )


async def sectors(conn: AsyncConnection) -> list[dict[str, Any]]:
    rows = (
        await conn.execute(
            text(
                "SELECT s.sector_key, s.parent_key, s.name, s.description, s.synthetic,"
                " d.computed_at, d.content->'flags' AS flags,"
                " (SELECT count(*) FROM issuer_sector c WHERE c.sector_key = s.sector_key"
                "   AND c.system_to IS NULL AND c.valid_from <= current_date"
                "   AND (c.valid_to IS NULL OR c.valid_to > current_date)) AS issuers"
                " FROM sector s LEFT JOIN sector_dossier_version d"
                "   ON d.institution_id = s.institution_id AND d.sector_key = s.sector_key"
                "  AND d.status = 'current'"
                " ORDER BY coalesce(s.parent_key, s.sector_key), s.parent_key NULLS FIRST, s.name"
            )
        )
    ).all()
    return [dict(r._mapping) for r in rows]
