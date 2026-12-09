"""Customer insights and their evidence (Phase 3 S7, handbook §8 and §11, CORE-05..08).

- `GET /customers/{id}/insights`: the decision snapshot that was current at `known_at` (default
  now): cross-sell candidates with eligibility, churn attention flag, needs (explicit, inferred,
  unknown) and ranked actions, with the rule versions and cutoff used. Computed by the worker;
  this API only reads. Authorization is today's, also for past snapshots.
- `GET /evidence/{insight_id}`: one insight with the source records it cites, the feature values
  they came from, the rule set and the cutoff.
- `POST /insights/{insight_id}/review`: a relationship manager confirms or dismisses a need
  (CORE-08 "reviewable"). Audited. Nothing else about an insight can be changed.

Outputs are rule-based flags and candidates on synthetic data, not predictions.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.api.customers import CustomerId
from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.auth.scope import (
    CustomerScope,
    ScopedReader,
    audit_access,
    insight_visible,
    require_party,
    resolve,
)
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses

router = APIRouter(prefix="/api/v1", tags=["insights"])
Reviewer = Annotated[Principal, Depends(require("insight:review"))]
DISCLAIMER = (
    "Rule-based candidates and attention flags from illustrative, uncalibrated thresholds on "
    "synthetic data. Not predictions or probabilities; not advice. A person decides."
)


class SnapshotInfo(BaseModel):
    snapshot_id: int
    valid_at: date
    known_at: datetime
    computed_at: datetime
    status: Literal["current", "superseded"]
    rule_versions: dict[str, int]
    rule_labels: dict[str, str]
    missing_engines: list[str] = Field(description="Engines without approved rules; not run")
    core_banking_freshness: dict[str, Any]


class InsightOut(BaseModel):
    insight_id: int
    engine: str
    kind: Literal["candidate", "flag", "need", "action"]
    code: str
    rank: int
    detail: dict[str, Any]
    evidence: list[str]
    review_status: Literal["open", "confirmed", "dismissed"] | None = None


class CustomerInsights(BaseModel):
    customer_id: str
    disclaimer: str
    snapshot: SnapshotInfo
    candidates: list[InsightOut]
    churn: InsightOut | None
    needs: list[InsightOut]
    actions: list[InsightOut]


class Evidence(BaseModel):
    insight: InsightOut
    customer_id: str
    snapshot: SnapshotInfo
    features: dict[str, Any] = Field(description="Feature values behind the cited records")


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["confirm", "dismiss"]
    note: Annotated[str, Field(max_length=500)] | None = None


_SNAPSHOT = """
    SELECT s.snapshot_id, s.party_id, p.party_key, s.valid_at, s.known_at, s.computed_at,
           s.status, s.rule_set_ids, s.missing_engines, s.features
    FROM decision_snapshot s JOIN party p ON p.institution_id = s.institution_id
                                         AND p.party_id = s.party_id
"""
_INSIGHTS = """
    SELECT i.insight_id, i.engine, i.kind, i.code, i.rank, i.payload, i.review_status,
           COALESCE(array_agg(e.ref ORDER BY e.ref) FILTER (WHERE e.ref IS NOT NULL), '{}')
               AS evidence
    FROM insight i
    LEFT JOIN insight_evidence e ON e.institution_id = i.institution_id
                                 AND e.insight_id = i.insight_id
"""
_GROUP = " GROUP BY i.insight_id ORDER BY i.rank"
_SNAPSHOT_OF_INSIGHT = _SNAPSHOT + (  # noqa: S608 - constant fragments only
    " WHERE s.snapshot_id = (SELECT snapshot_id FROM insight WHERE insight_id = :id)"
)


def _insight(r: Any) -> InsightOut:
    return InsightOut(
        insight_id=r.insight_id,
        engine=r.engine,
        kind=r.kind,
        code=r.code,
        rank=r.rank,
        detail=dict(r.payload),
        evidence=list(r.evidence),
        review_status=r.review_status,
    )


async def _snapshot_info(conn: Any, s: Any) -> SnapshotInfo:
    ids = dict(s.rule_set_ids)
    rules = (
        await conn.execute(
            text("SELECT engine, version, label FROM rule_set WHERE rule_set_id = ANY(:ids)"),
            {"ids": list(ids.values())},
        )
    ).all()
    return SnapshotInfo(
        snapshot_id=s.snapshot_id,
        valid_at=s.valid_at,
        known_at=s.known_at,
        computed_at=s.computed_at,
        status=s.status,
        rule_versions={x.engine: x.version for x in rules},
        rule_labels={x.engine: x.label for x in rules},
        missing_engines=list(s.missing_engines),
        core_banking_freshness=dict(s.features).get("core_banking_freshness", {}),
    )


@router.get(
    "/customers/{customer_id}/insights",
    response_model=CustomerInsights,
    operation_id="getCustomerInsights",
    responses=problem_responses(401, 403, 404, 422),
)
async def customer_insights(
    customer_id: CustomerId,
    request: Request,
    caller: ScopedReader,
    known_at: Annotated[
        datetime | None,
        Query(description="Show what was current at this instant (UTC offset required)."),
    ] = None,
) -> CustomerInsights:
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, caller.purpose)
        return await load_insights(conn, scope, customer_id, known_at=known_at)


async def load_insights(
    conn: Any,
    scope: CustomerScope,
    customer_id: str,
    *,
    known_at: datetime | None = None,
    view: str = "insights",
) -> CustomerInsights:
    """The decision snapshot current at `known_at` (default now) for a customer in scope.
    Shared by the page and the typed tools."""
    now = datetime.now(UTC)
    # Unknown or out-of-scope customer first (404), then the time checks (422): the same
    # answer whatever time is asked for a customer this caller cannot see.
    await require_party(conn, scope, customer_id)
    await audit_access(
        conn, scope, customer_id=customer_id, view=view, historical=known_at is not None
    )
    if known_at is not None and known_at.tzinfo is None:
        raise Problem(422, "known_at must include a UTC offset")
    at = (known_at or now).astimezone(UTC)
    if at > now:
        raise Problem(422, "known_at is in the future")
    s = (
        await conn.execute(
            text(
                _SNAPSHOT + " WHERE p.party_key = :key AND s.computed_at <= :at"
                " ORDER BY s.computed_at DESC LIMIT 1"
            ),
            {"key": customer_id, "at": at},
        )
    ).first()
    if s is None:
        raise Problem(404, "No insights computed for this customer at that time.")
    rows = [
        _insight(r)
        for r in (
            await conn.execute(
                text(_INSIGHTS + " WHERE i.snapshot_id = :id" + _GROUP),
                {"id": s.snapshot_id},
            )
        ).all()
    ]
    info = await _snapshot_info(conn, s)
    return CustomerInsights(
        customer_id=s.party_key,
        disclaimer=DISCLAIMER,
        snapshot=info,
        candidates=[x for x in rows if x.kind == "candidate"],
        churn=next((x for x in rows if x.kind == "flag"), None),
        needs=[x for x in rows if x.kind == "need"],
        actions=[x for x in rows if x.kind == "action"],
    )


@router.get(
    "/evidence/{insight_id}",
    response_model=Evidence,
    operation_id="getInsightEvidence",
    responses=problem_responses(401, 403, 404, 422),
)
async def insight_evidence(
    insight_id: Annotated[int, Path(gt=0)], request: Request, caller: ScopedReader
) -> Evidence:
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, caller.purpose)
        return await load_evidence(conn, scope, insight_id)


async def load_evidence(conn: Any, scope: CustomerScope, insight_id: int) -> Evidence:
    """One insight with its cited records and feature values, if its customer is in scope."""
    if not await insight_visible(conn, scope, insight_id):
        raise Problem(404, "Insight not found.")
    row = (
        await conn.execute(
            text(_INSIGHTS + " WHERE i.insight_id = :id" + _GROUP), {"id": insight_id}
        )
    ).first()
    if row is None:
        raise Problem(404, "Insight not found.")
    s = (await conn.execute(text(_SNAPSHOT_OF_INSIGHT), {"id": insight_id})).one()
    info = await _snapshot_info(conn, s)
    await audit_access(conn, scope, customer_id=s.party_key, view="evidence")
    insight = _insight(row)
    cited = set(insight.evidence)
    features = {
        name: f
        for name, f in dict(s.features).items()
        if cited & set(f.get("sources", [])) or name in _ALWAYS_SHOWN.get(insight.kind, ())
    }
    return Evidence(insight=insight, customer_id=s.party_key, snapshot=info, features=features)


# Inputs whose absence matters as much as their presence (an unknown consent blocks a sale).
_ALWAYS_SHOWN = {
    "candidate": ("marketing_consent", "complaints", "missed_repayments"),
    "flag": ("activity", "balances", "core_banking_freshness"),
    "need": ("salary_change",),
}


@router.post(
    "/insights/{insight_id}/review",
    response_model=InsightOut,
    operation_id="reviewInsight",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def review_need(
    insight_id: Annotated[int, Path(gt=0)], body: ReviewIn, request: Request, principal: Reviewer
) -> InsightOut:
    status = "confirmed" if body.decision == "confirm" else "dismissed"
    inst = principal.institution_id
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        scope = await resolve(conn, principal, None)
        if not await insight_visible(conn, scope, insight_id):
            raise Problem(404, "Insight not found.")
        current = (
            await conn.execute(
                text(
                    "SELECT i.kind, i.review_status, s.status AS snapshot_status FROM insight i"
                    " JOIN decision_snapshot s ON s.institution_id = i.institution_id"
                    " AND s.snapshot_id = i.snapshot_id WHERE i.insight_id = :id"
                ),
                {"id": insight_id},
            )
        ).first()
        if current is None:
            raise Problem(404, "Insight not found.")
        if current.kind != "need":
            raise Problem(409, "Only needs can be reviewed.")
        if current.snapshot_status != "current" or current.review_status != "open":
            raise Problem(409, "This need is no longer open for review.")
        await conn.execute(
            text(
                "UPDATE insight SET review_status = :status, reviewed_by = :user,"
                " reviewed_at = now(), review_note = :note WHERE insight_id = :id"
            ),
            {
                "status": status,
                "user": uuid.UUID(principal.subject),
                "note": body.note,
                "id": insight_id,
            },
        )
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action=f"insight.need.{status}",
            outcome="success",
            target_type="insight",
            target_id=str(insight_id),
        )
        row = (
            await conn.execute(
                text(_INSIGHTS + " WHERE i.insight_id = :id" + _GROUP), {"id": insight_id}
            )
        ).one()
    return _insight(row)
