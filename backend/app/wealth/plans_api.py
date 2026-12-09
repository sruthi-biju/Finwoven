"""Wealth 5E API (WEALTH-06, handbook §18.7 steps 6-7): RM game plans, adviser review and
customer outcomes. Behind FINWOVEN_FEATURE_WEALTH.

- RMs build a plan from a stored feasible scenario whose inputs are still current, then submit
  it (`wealth:write`). A new plan for the same goal withdraws an open earlier one.
- Advisers (`wealth:review`, a separate role) see a queue of submitted plans and approve or
  reject them; approval needs every check (suitability, conflicts, terms, consent) and a
  reviewer who is not the author, and is refused for a stale plan.
- Outcomes record what the customer decided. "Accepted" needs an approved, current plan and
  creates no order, trade or contact.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.customers import resolve_point
from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.auth.scope import ScopedReader, require_party
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses
from app.wealth import allocation as al
from app.wealth import plans, store
from app.wealth.api import (
    WRITE_RESPONSES,
    CustomerId,
    IdemKey,
    WriteOut,
    Writer,
    _audit_read,
    _no_machines,
    _scope,
    _write,
    wealth_enabled,
)
from app.wealth.matching_api import _context

router = APIRouter(prefix="/api/v1", tags=["wealth"], dependencies=[Depends(wealth_enabled)])
Reviewer = Annotated[Principal, Depends(require("wealth:review"))]
PlanId = Annotated[int, Path(gt=0, le=2**62)]

# ---------------------------------------------------------------- models


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario_id: Annotated[int, Field(gt=0, le=2**62)]
    follow_up_permitted: bool = Field(
        description="The customer agreed to a follow-up; without it none is planned"
    )


class ChecksIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suitability: bool
    conflicts: bool
    terms: bool
    consent: bool


class PlanReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    checks: ChecksIn
    note: Annotated[str, Field(max_length=500)] | None = None


class OutcomeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["accepted", "declined", "no_action", "cancelled", "complaint"]
    note: Annotated[str, Field(max_length=300)] | None = None


class ReviewOut(BaseModel):
    decision: str
    checks: dict[str, bool]
    note: str | None
    reviewed_at: datetime


class OutcomeOut(BaseModel):
    outcome_id: int
    outcome: str
    note: str | None
    recorded_at: datetime


class PlanOut(BaseModel):
    plan_id: int
    customer_id: str
    goal_key: str
    scenario_id: int
    supersedes: int | None
    status: Literal["draft", "submitted", "approved", "rejected", "withdrawn"]
    follow_up_permitted: bool
    content: dict[str, Any]
    stale: list[str] = Field(description="Why the plan no longer matches today's inputs")
    created_at: datetime
    submitted_at: datetime | None
    decided_at: datetime | None
    authored_by_me: bool
    review: ReviewOut | None
    outcomes: list[OutcomeOut]


# ---------------------------------------------------------------- helpers

_PLAN = """
    SELECT w.plan_id, p.party_key, w.party_id, w.goal_key, w.scenario_id, w.supersedes,
           w.status, w.follow_up_permitted, w.content, w.fingerprint, w.created_at,
           w.submitted_at, w.decided_at, w.created_by
    FROM wealth_plan w JOIN party p ON p.institution_id = w.institution_id
         AND p.party_id = w.party_id
"""


async def _current_fingerprint(
    conn: AsyncConnection, party: str, goal_key: str
) -> dict[str, Any] | None:
    try:
        _ctx, inputs, _instruments, _run, _policy = await _context(
            conn, party, goal_key, resolve_point(None, None)
        )
    except Problem:
        return None  # the goal is gone: every key differs
    return plans.fingerprint(inputs)


async def _plan_out(
    conn: AsyncConnection, r: Any, principal: Principal, *, stale: list[str] | None = None
) -> PlanOut:
    if stale is None:
        stale = []
        if r.status in ("draft", "submitted", "approved"):
            current = await _current_fingerprint(conn, str(r.party_id), r.goal_key)
            stale = plans.staleness(r.fingerprint, current or {}, r.created_at, datetime.now(UTC))
    review = (
        await conn.execute(
            text("SELECT decision, checks, note, reviewed_at FROM plan_review WHERE plan_id = :id"),
            {"id": r.plan_id},
        )
    ).first()
    outcomes = (
        await conn.execute(
            text(
                "SELECT outcome_id, outcome, note, recorded_at FROM plan_outcome"
                " WHERE plan_id = :id ORDER BY recorded_at DESC"
            ),
            {"id": r.plan_id},
        )
    ).all()
    return PlanOut(
        plan_id=r.plan_id,
        customer_id=r.party_key,
        goal_key=r.goal_key,
        scenario_id=r.scenario_id,
        supersedes=r.supersedes,
        status=r.status,
        follow_up_permitted=r.follow_up_permitted,
        content=r.content,
        stale=stale,
        created_at=r.created_at,
        submitted_at=r.submitted_at,
        decided_at=r.decided_at,
        authored_by_me=str(r.created_by) == principal.subject,
        review=ReviewOut.model_validate(dict(review._mapping)) if review else None,
        outcomes=[OutcomeOut.model_validate(dict(o._mapping)) for o in outcomes],
    )


async def _missed_topics(conn: AsyncConnection, party: str) -> list[str]:
    """Topics answered wrong or skipped in the latest knowledge check (5D), in topic order."""
    row = (
        await conn.execute(
            text(
                "SELECT a.answers, f.definition FROM knowledge_attempt a"
                " JOIN knowledge_form f USING (institution_id, form_id)"
                " WHERE a.party_id = :p ORDER BY a.recorded_at DESC, a.attempt_id DESC LIMIT 1"
            ),
            {"p": party},
        )
    ).first()
    if row is None:
        return list(plans.TOPIC_QUESTION)  # no check yet: cover every topic
    questions = row.definition["questions"]
    return [k for k, q in questions.items() if row.answers.get(k) != q["correct"]]


async def _load(conn: AsyncConnection, plan_id: int, party: str | None = None) -> Any:
    sql = _PLAN + " WHERE w.plan_id = :id" + (" AND w.party_id = :p" if party else "")
    params: dict[str, Any] = {"id": plan_id}
    if party:
        params["p"] = party
    row = (await conn.execute(text(sql + " FOR UPDATE OF w"), params)).first()
    if row is None:
        raise Problem(404, "Plan not found.")
    return row


async def _audit(conn: AsyncConnection, principal: Principal, action: str, plan_id: int) -> None:
    await record(
        conn,
        institution_id=principal.institution_id,
        actor_type="user",
        actor_id=principal.subject,
        action=action,
        outcome="success",
        target_type="wealth_plan",
        target_id=str(plan_id),
    )


# ---------------------------------------------------------------- RM routes


@router.post(
    "/customers/{customer_id}/wealth/plans",
    response_model=WriteOut,
    status_code=201,
    operation_id="createWealthPlan",
    responses=WRITE_RESPONSES,
)
async def create_plan(
    customer_id: CustomerId, body: PlanIn, request: Request, principal: Writer, key: IdemKey
) -> WriteOut:
    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        consent = await store.load_consent(conn, party, resolve_point(None, None))
        if consent is None or consent["status"] != "granted":
            raise Problem(409, "Record the customer's wealth consent first.")
        sc = (
            await conn.execute(
                text(
                    "SELECT scenario_id, goal_key, status, inputs, result FROM allocation_scenario"
                    " WHERE scenario_id = :id AND party_id = :p"
                ),
                {"id": body.scenario_id, "p": party},
            )
        ).first()
        if sc is None:
            raise Problem(404, "Scenario not found for this customer.")
        if sc.status != "feasible":
            raise Problem(409, "Only a feasible scenario can become a plan.")
        ctx, inputs, instruments, run, _policy = await _context(
            conn, party, sc.goal_key, resolve_point(None, None)
        )
        stored = plans.fingerprint(sc.inputs)
        stale = plans.staleness(
            stored, plans.fingerprint(inputs), datetime.now(UTC), datetime.now(UTC)
        )
        if stale or ctx is None:
            raise Problem(409, "The scenario's inputs have changed; run a new scenario first.")
        blocked = [
            {
                "instrument_key": c.instrument.instrument_key,
                "name": c.instrument.name,
                "reasons": c.reasons,
            }
            for c in al.compare(instruments, ctx)
            if not c.eligible
        ]
        goal = next(g for g in run.goals if g["goal_key"] == sc.goal_key)
        readiness = (
            await conn.execute(
                text(
                    "SELECT result_id FROM suitability_result WHERE party_id = :p"
                    " ORDER BY computed_at DESC LIMIT 1"
                ),
                {"p": party},
            )
        ).first()
        body_content = plans.content(
            goal=goal,
            scenario_id=sc.scenario_id,
            scenario=sc.result,
            readiness_result_id=readiness.result_id if readiness else None,
            blocked=blocked,
            missed_topics=await _missed_topics(conn, party),
            interests=dict(ctx.interests),
            inputs=sc.inputs,
        )
        previous = (
            await conn.execute(
                text(
                    "SELECT plan_id, status FROM wealth_plan WHERE party_id = :p AND goal_key = :g"
                    " ORDER BY created_at DESC, plan_id DESC LIMIT 1 FOR UPDATE"
                ),
                {"p": party, "g": sc.goal_key},
            )
        ).first()
        if previous is not None and previous.status in ("draft", "submitted"):
            await conn.execute(
                text("UPDATE wealth_plan SET status = 'withdrawn' WHERE plan_id = :id"),
                {"id": previous.plan_id},
            )
        row = (
            await conn.execute(
                text(
                    "INSERT INTO wealth_plan (institution_id, party_id, goal_key, scenario_id,"
                    " supersedes, content, fingerprint, follow_up_permitted, created_by)"
                    " VALUES (:inst, :p, :g, :sc, :prev, CAST(:content AS jsonb),"
                    " CAST(:fp AS jsonb), :fu, CAST(:me AS uuid)) RETURNING plan_id"
                ),
                {
                    "inst": principal.institution_id,
                    "p": party,
                    "g": sc.goal_key,
                    "sc": sc.scenario_id,
                    "prev": previous.plan_id if previous else None,
                    "content": json.dumps(body_content, default=str),
                    "fp": json.dumps(stored, default=str),
                    "fu": body.follow_up_permitted,
                    "me": principal.subject,
                },
            )
        ).one()
        await store.reproject(conn, principal.institution_id, party)
        return WriteOut(
            kind="plan",
            version_id=row.plan_id,
            replaced=[previous.plan_id]
            if previous and previous.status in ("draft", "submitted")
            else [],
            trimmed=0,
            goal_key=sc.goal_key,
            replayed=False,
        )

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="plan",
        body=body,
        action=action,
    )


@router.get(
    "/customers/{customer_id}/wealth/plans",
    response_model=list[PlanOut],
    operation_id="listWealthPlans",
    responses=problem_responses(401, 403, 404, 422),
)
async def list_plans(
    customer_id: CustomerId, request: Request, caller: ScopedReader
) -> list[PlanOut]:
    principal = caller.principal
    _no_machines(principal)
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        rows = (
            await conn.execute(
                text(_PLAN + " WHERE w.party_id = :p ORDER BY w.created_at DESC LIMIT 50"),
                {"p": party},
            )
        ).all()
        out = [await _plan_out(conn, r, principal) for r in rows]
        await _audit_read(conn, scope, customer_id, "wealth_plans", resolve_point(None, None))
    return out


async def _transition(
    request: Request,
    principal: Principal,
    customer_id: str,
    plan_id: int,
    *,
    to: str,
    allowed_from: tuple[str, ...],
) -> PlanOut:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, None)
        party = await require_party(conn, scope, customer_id)
        r = await _load(conn, plan_id, party)
        if r.status not in allowed_from:
            raise Problem(409, f"A {r.status} plan cannot be {to}.")
        if to == "submitted":
            current = await _current_fingerprint(conn, party, r.goal_key)
            if plans.staleness(r.fingerprint, current or {}, r.created_at, datetime.now(UTC)):
                raise Problem(409, "The plan is stale; rebuild it from a new scenario.")
            await conn.execute(
                text(
                    "UPDATE wealth_plan SET status = 'submitted', submitted_at = now()"
                    " WHERE plan_id = :id"
                ),
                {"id": plan_id},
            )
        else:
            await conn.execute(
                text("UPDATE wealth_plan SET status = :s WHERE plan_id = :id"),
                {"s": to, "id": plan_id},
            )
        await _audit(conn, principal, f"wealth.plan.{to}", plan_id)
        await store.reproject(conn, principal.institution_id, party)
        return await _plan_out(conn, await _load(conn, plan_id, party), principal)


@router.post(
    "/customers/{customer_id}/wealth/plans/{plan_id}/submit",
    response_model=PlanOut,
    operation_id="submitWealthPlan",
    responses=problem_responses(401, 403, 404, 409, 422),
)
async def submit_plan(
    customer_id: CustomerId, plan_id: PlanId, request: Request, principal: Writer
) -> PlanOut:
    return await _transition(
        request, principal, customer_id, plan_id, to="submitted", allowed_from=("draft",)
    )


@router.post(
    "/customers/{customer_id}/wealth/plans/{plan_id}/withdraw",
    response_model=PlanOut,
    operation_id="withdrawWealthPlan",
    responses=problem_responses(401, 403, 404, 409, 422),
)
async def withdraw_plan(
    customer_id: CustomerId, plan_id: PlanId, request: Request, principal: Writer
) -> PlanOut:
    return await _transition(
        request,
        principal,
        customer_id,
        plan_id,
        to="withdrawn",
        allowed_from=("draft", "submitted"),
    )


@router.post(
    "/customers/{customer_id}/wealth/plans/{plan_id}/outcomes",
    response_model=PlanOut,
    status_code=201,
    operation_id="recordPlanOutcome",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def record_outcome(
    customer_id: CustomerId,
    plan_id: PlanId,
    body: OutcomeIn,
    request: Request,
    principal: Writer,
) -> PlanOut:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, None)
        party = await require_party(conn, scope, customer_id)
        r = await _load(conn, plan_id, party)
        stale: list[str] = []
        if body.outcome == "accepted":
            current = await _current_fingerprint(conn, party, r.goal_key)
            stale = plans.staleness(r.fingerprint, current or {}, r.created_at, datetime.now(UTC))
        why = plans.can_record_outcome(r.status, stale, body.outcome)
        if why:
            raise Problem(409, why)
        await conn.execute(
            text(
                "INSERT INTO plan_outcome (institution_id, plan_id, outcome, note, recorded_by)"
                " VALUES (:inst, :id, :o, :note, CAST(:me AS uuid))"
            ),
            {
                "inst": principal.institution_id,
                "id": plan_id,
                "o": body.outcome,
                "note": body.note,
                "me": principal.subject,
            },
        )
        await _audit(conn, principal, f"wealth.plan.outcome.{body.outcome}", plan_id)
        return await _plan_out(conn, r, principal)


# ---------------------------------------------------------------- adviser routes


@router.get(
    "/wealth/plans/review-queue",
    response_model=list[PlanOut],
    operation_id="listPlanReviewQueue",
    responses=problem_responses(401, 403, 404),
)
async def review_queue(request: Request, principal: Reviewer) -> list[PlanOut]:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (
            await conn.execute(
                text(_PLAN + " WHERE w.status = 'submitted' ORDER BY w.submitted_at LIMIT 100")
            )
        ).all()
        out = [await _plan_out(conn, r, principal) for r in rows]
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type="user",
            actor_id=principal.subject,
            action="wealth.plan.queue_read",
            outcome="success",
            details={"count": len(out), "purpose": "adviser_review"},
        )
    return out


@router.post(
    "/wealth/plans/{plan_id}/review",
    response_model=PlanOut,
    operation_id="reviewWealthPlan",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def review_plan(
    plan_id: PlanId, body: PlanReviewIn, request: Request, principal: Reviewer
) -> PlanOut:
    me = uuid.UUID(principal.subject)
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        r = await _load(conn, plan_id)
        if r.created_by == me:
            raise Problem(403, "A plan must be reviewed by someone other than its author.")
        current = await _current_fingerprint(conn, str(r.party_id), r.goal_key)
        stale = plans.staleness(r.fingerprint, current or {}, r.created_at, datetime.now(UTC))
        why = plans.can_review(r.status, stale if body.decision == "approved" else [])
        if why:
            raise Problem(409, why)
        checks = body.checks.model_dump()
        if body.decision == "approved" and not all(checks.values()):
            raise Problem(
                400, "Approval needs every check: suitability, conflicts, terms, consent."
            )
        if body.decision == "rejected" and not body.note:
            raise Problem(400, "Say why the plan is rejected.")
        await conn.execute(
            text(
                "INSERT INTO plan_review (institution_id, plan_id, decision, checks, note,"
                " reviewer, author) VALUES (:inst, :id, :d, CAST(:checks AS jsonb), :note, :me,"
                " :author)"
            ),
            {
                "inst": principal.institution_id,
                "id": plan_id,
                "d": body.decision,
                "checks": json.dumps(checks),
                "note": body.note,
                "me": me,
                "author": r.created_by,
            },
        )
        await conn.execute(
            text("UPDATE wealth_plan SET status = :s, decided_at = now() WHERE plan_id = :id"),
            {"s": body.decision, "id": plan_id},
        )
        await _audit(conn, principal, f"wealth.plan.{body.decision}", plan_id)
        await store.reproject(conn, principal.institution_id, str(r.party_id))
        return await _plan_out(conn, await _load(conn, plan_id), principal, stale=stale)
