"""Loaders for Phase 5C (WEALTH-03/04): catalog instruments with their terms and exposures,
declared interest, the look-through of current holdings, research flags and the allocation
policy, each at a bitemporal point. Fixed SQL only; no input reaches SQL text."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.temporal import AsOf, as_of
from app.market_intelligence import store as research
from app.market_intelligence.dossier import Point
from app.wealth.allocation import Exposure, Instrument, Terms


async def instruments(conn: AsyncConnection, point: AsOf) -> list[Instrument]:
    rows = (
        await conn.execute(
            text(
                "SELECT i.instrument_key, i.name, i.family, i.issuer_key, i.currency,"  # noqa: S608 - fixed predicate
                " t.version_id AS t_version, t.asset_class, t.ongoing_fee_bps, t.entry_fee_bps,"
                " t.exit_fee_bps, t.settlement_days, t.liquidity_class, t.lockup_until,"
                " t.min_investment_minor, t.distribution_approved, t.valid_from AS t_from,"
                " t.reference_code, e.version_id AS e_version, e.sectors, e.issuers"
                " FROM instrument i"
                " LEFT JOIN instrument_terms_version t ON t.institution_id = i.institution_id"
                f"  AND t.instrument_key = i.instrument_key AND {as_of('t')}"
                " LEFT JOIN instrument_exposure_version e ON e.institution_id = i.institution_id"
                f"  AND e.instrument_key = i.instrument_key AND {as_of('e')}"
                " ORDER BY i.instrument_key"
            ),
            point.params(),
        )
    ).all()
    out = []
    for r in rows:
        terms = (
            None
            if r.t_version is None
            else Terms(
                asset_class=r.asset_class,
                ongoing_fee_bps=r.ongoing_fee_bps,
                entry_fee_bps=r.entry_fee_bps,
                exit_fee_bps=r.exit_fee_bps,
                settlement_days=r.settlement_days,
                liquidity_class=r.liquidity_class,
                lockup_until=r.lockup_until,
                min_investment_minor=r.min_investment_minor,
                distribution_approved=r.distribution_approved,
                valid_from=r.t_from,
                reference_code=r.reference_code,
                version_id=r.t_version,
            )
        )
        exposure = (
            None
            if r.e_version is None
            else Exposure(
                {k: int(v) for k, v in r.sectors.items()},
                {k: int(v) for k, v in r.issuers.items()},
                r.e_version,
            )
        )
        out.append(
            Instrument(
                r.instrument_key, r.name, r.family, r.issuer_key, r.currency, terms, exposure
            )
        )
    return out


async def interests(conn: AsyncConnection, party: str, known_at: datetime) -> list[dict[str, Any]]:
    """The latest declared reaction per sector recorded by `known_at`."""
    rows = (
        await conn.execute(
            text(
                "SELECT DISTINCT ON (f.sector_key) f.feedback_id, f.sector_key, s.name,"
                " f.response, f.aspect, f.question, f.source, f.recorded_at"
                " FROM interest_feedback f JOIN sector s ON s.institution_id = f.institution_id"
                "  AND s.sector_key = f.sector_key"
                " WHERE f.party_id = :party AND f.recorded_at <= :k"
                " ORDER BY f.sector_key, f.recorded_at DESC, f.feedback_id DESC"
            ),
            {"party": party, "k": known_at},
        )
    ).all()
    return [dict(r._mapping) for r in rows]


async def interest_history(conn: AsyncConnection, party: str) -> list[dict[str, Any]]:
    rows = (
        await conn.execute(
            text(
                "SELECT f.feedback_id, f.sector_key, s.name, f.response, f.aspect, f.question,"
                " f.source, f.recorded_at FROM interest_feedback f JOIN sector s"
                "  ON s.institution_id = f.institution_id AND s.sector_key = f.sector_key"
                " WHERE f.party_id = :party ORDER BY f.recorded_at DESC, f.feedback_id DESC"
                " LIMIT 200"
            ),
            {"party": party},
        )
    ).all()
    return [dict(r._mapping) for r in rows]


async def holdings_lookthrough(
    conn: AsyncConnection, party: str, point: AsOf
) -> tuple[dict[str, int], int, int]:
    """Current holdings at cost, spread over sectors through the catalog instrument with the
    same reference code. Returns (sector -> minor units, unmapped minor units, holdings count).
    Holdings outside the bank are unknown unless declared (5A)."""
    rows = (
        await conn.execute(
            text(
                "SELECT h.cost_basis_minor, e.sectors FROM wealth_holding h"  # noqa: S608 - fixed predicate
                " LEFT JOIN instrument_terms_version t ON t.institution_id = h.institution_id"
                f"  AND t.reference_code = h.instrument_ref AND {as_of('t')}"
                " LEFT JOIN instrument_exposure_version e ON e.institution_id = t.institution_id"
                f"  AND e.instrument_key = t.instrument_key AND {as_of('e')}"
                f" WHERE h.investor_party_id = :party AND {as_of('h')}"
            ),
            {"party": party, **point.params()},
        )
    ).all()
    sectors: dict[str, int] = {}
    unmapped = 0
    for r in rows:
        cost = int(r.cost_basis_minor or 0)
        if not r.sectors:
            unmapped += cost
            continue
        for k, share in r.sectors.items():
            sectors[k] = sectors.get(k, 0) + cost * int(share) // 10000
    return sectors, unmapped, len(rows)


async def sector_flags(conn: AsyncConnection, keys: set[str], point: AsOf) -> dict[str, list[str]]:
    """Dossier flags per sector at the same point (stale or blocked sections)."""
    out: dict[str, list[str]] = {}
    for key in sorted(keys):
        d = await research.dossier(conn, key, Point(point.valid_at, point.known_at))
        out[key] = list(d["flags"]) if d else ["sector_missing_blocked"]
    return out


async def allocation_policy(conn: AsyncConnection, known_at: datetime) -> dict[str, Any] | None:
    """The allocation policy approved at `known_at`."""
    row = (
        await conn.execute(
            text(
                "SELECT policy_id, version, label, settings, approval_basis FROM"
                " allocation_policy WHERE approved_at IS NOT NULL AND approved_at <= :k"
                " AND (retired_at IS NULL OR retired_at > :k)"
                " ORDER BY approved_at DESC LIMIT 1"
            ),
            {"k": known_at},
        )
    ).first()
    return dict(row._mapping) if row else None
