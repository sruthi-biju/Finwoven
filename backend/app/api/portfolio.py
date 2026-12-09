"""The signed-in user's portfolio at a glance (Phase 4 S2, CORE-09, handbook §10 "portfolio
overview"): how many customers are in their scope today and what the current snapshots say about
them. Counts only; the customer list (`GET /customers?sort=attention`) gives the rows."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text

from app.auth.scope import ScopedReader, resolve
from app.core.db import tenant_transaction
from app.core.problems import problem_responses

router = APIRouter(prefix="/api/v1", tags=["customers"])

_SUMMARY = """
    WITH visible AS (
        SELECT p.party_id FROM party p WHERE p.status <> 'merged' AND {scope}
    ), cur AS (
        SELECT s.party_id, s.computed_at,
               max(i.code) FILTER (WHERE i.kind = 'flag') AS tier,
               count(*) FILTER (WHERE i.kind = 'need' AND i.review_status = 'open') AS needs,
               count(*) FILTER (WHERE i.kind = 'action'
                                AND i.payload->>'purpose' = 'service') AS service,
               count(*) FILTER (WHERE i.kind = 'candidate'
                                AND i.payload->>'eligibility' = 'eligible') AS eligible
        FROM decision_snapshot s
        JOIN visible v ON v.party_id = s.party_id
        JOIN insight i ON i.institution_id = s.institution_id AND i.snapshot_id = s.snapshot_id
        WHERE s.status = 'current'
        GROUP BY s.party_id, s.computed_at
    )
    SELECT (SELECT count(*) FROM visible) AS customers,
           count(*) FILTER (WHERE tier = 'attention') AS attention,
           count(*) FILTER (WHERE tier = 'watch') AS watch,
           count(*) FILTER (WHERE tier = 'unknown') AS unknown,
           count(*) FILTER (WHERE tier = 'none') AS none,
           count(*) AS computed,
           coalesce(sum(needs), 0) AS open_needs,
           count(*) FILTER (WHERE service > 0) AS with_service_actions,
           count(*) FILTER (WHERE eligible > 0) AS with_eligible_candidates,
           min(computed_at) AS oldest, max(computed_at) AS newest
    FROM cur
"""


class AttentionCounts(BaseModel):
    attention: int
    watch: int
    unknown: int
    none: int
    not_computed: int


class Portfolio(BaseModel):
    scope: str  # rm, branch or institution
    purpose: str
    customers: int
    attention: AttentionCounts
    open_needs: int
    customers_with_service_actions: int
    customers_with_eligible_candidates: int
    oldest_snapshot_at: datetime | None
    newest_snapshot_at: datetime | None
    note: str = (
        "Counts from rule-based snapshots with illustrative thresholds on synthetic data. "
        "Attention tiers are prompts for review, not probabilities."
    )


@router.get(
    "/portfolio",
    response_model=Portfolio,
    operation_id="getPortfolio",
    responses=problem_responses(401, 403, 422),
)
async def portfolio(request: Request, caller: ScopedReader) -> Portfolio:
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, caller.purpose)
        pred, params = scope.predicate("p.party_id")
        r = (await conn.execute(text(_SUMMARY.replace("{scope}", pred)), params)).one()
    return Portfolio(
        scope=scope.kind,
        purpose=scope.purpose,
        customers=r.customers,
        attention=AttentionCounts(
            attention=r.attention,
            watch=r.watch,
            unknown=r.unknown,
            none=r.none,
            not_computed=r.customers - r.computed,
        ),
        open_needs=int(r.open_needs),
        customers_with_service_actions=r.with_service_actions,
        customers_with_eligible_candidates=r.with_eligible_candidates,
        oldest_snapshot_at=r.oldest,
        newest_snapshot_at=r.newest,
    )
