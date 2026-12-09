"""Wealth 5C API (WEALTH-03/04, handbook §18.6-18.7): declared interest, instrument comparison
and goal allocation scenarios. Behind FINWOVEN_FEATURE_WEALTH like the rest of wealth.

- Interest is what the customer said in a conversation, recorded by the RM (`wealth:write`,
  idempotent, audited, consent required). It feeds the discussion ranking and the graph
  (a party.changed event re-projects the customer), never the suitability gates.
- Comparison and scenarios run at a bitemporal point: the 5A readiness gates, the catalog
  terms and exposures, research flags and the allocation policy then in force. Scenarios are
  stored with every version they used. Nothing is ordered, sent or recommended.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.customers import resolve_point
from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.auth.scope import ScopedReader, require_party
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses
from app.core.temporal import AsOf
from app.suitability import engine
from app.wealth import allocation as al
from app.wealth import allocation_policy as policy_rules
from app.wealth import matching_store as ms
from app.wealth import store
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
    assess_at,
    wealth_enabled,
)

router = APIRouter(prefix="/api/v1", tags=["wealth"], dependencies=[Depends(wealth_enabled)])
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")]
PolicyReader = Annotated[Principal, Depends(require("rules:read"))]
PolicyWriter = Annotated[Principal, Depends(require("rules:write"))]
PolicyApprover = Annotated[Principal, Depends(require("rules:approve"))]
INTEREST_NOTE = (
    "Declared by the customer in a conversation and recorded by the RM. Used to order"
    " discussion topics and in the graph; never used for suitability."
)

# ---------------------------------------------------------------- models


class InterestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sector_key: Key
    response: Literal["interested", "unsure", "not_interested"]
    aspect: (
        Literal[
            "growth_story", "policy_support", "technology", "diversification", "values", "other"
        ]
        | None
    ) = None
    question: Annotated[str, Field(max_length=300)] | None = None


class InterestOut(BaseModel):
    feedback_id: int
    sector_key: str
    name: str
    response: Literal["interested", "unsure", "not_interested"]
    aspect: str | None
    question: str | None
    source: str
    recorded_at: datetime


class Interests(BaseModel):
    customer_id: str
    current: list[InterestOut]
    history: list[InterestOut]
    note: str


class TermsOut(BaseModel):
    asset_class: str
    ongoing_fee_bps: int
    entry_fee_bps: int
    exit_fee_bps: int
    settlement_days: int
    liquidity_class: str
    lockup_until: date | None
    min_investment_minor: int
    distribution_approved: bool
    valid_from: date
    version_id: int | None


class CandidateOut(BaseModel):
    instrument_key: str
    name: str
    family: str
    suitability_family: str | None
    currency: str
    eligible: bool
    reasons: list[str]
    score_bps: int | None = Field(description="Discussion order only; not a recommendation")
    components: dict[str, int | None]
    missing: list[str]
    terms: TermsOut | None
    sectors: dict[str, int]
    issuers: dict[str, int]
    exposure_version_id: int | None


class PolicyRef(BaseModel):
    policy_id: int
    version: int
    label: str
    approval_basis: str | None


class HoldingsOut(BaseModel):
    count: int
    mapped_sectors_minor: dict[str, int]
    unmapped_minor: int


class Comparison(BaseModel):
    customer_id: str
    goal_key: str
    horizon: str
    valid_at: date
    known_at: datetime
    policy: PolicyRef | None
    holdings: HoldingsOut
    candidates: list[CandidateOut]
    weights_bps: dict[str, int]
    disclaimer: str


class ScenarioIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goal_key: Key
    amount_minor: Annotated[int, Field(gt=0, le=10**15)]


class LineOut(BaseModel):
    instrument_key: str
    name: str
    family: str
    weight_bps: int
    amount_minor: int
    entry_fee_minor: int
    ongoing_fee_bps: int
    ongoing_fee_annual_minor: int
    projected_minor: dict[str, int]
    stress_loss_minor: int
    sectors: dict[str, int]


class CaseOut(BaseModel):
    value_minor: int
    funding_gap_minor: int


class FeesOut(BaseModel):
    entry_minor: int
    ongoing_annual_minor: int
    ongoing_over_horizon_minor: int


class NoActionOut(BaseModel):
    label: str
    value_minor: int
    funding_gap_minor: int


class Scenario(BaseModel):
    scenario_id: int
    customer_id: str
    goal_key: str
    valid_at: date
    known_at: datetime
    computed_at: datetime
    policy: PolicyRef | None
    status: Literal["feasible", "infeasible", "review_required"]
    reasons: list[str]
    horizon: str
    years: str
    amount_minor: int
    currency: str
    target_amount_minor: int
    lines: list[LineOut]
    fees: FeesOut | None = None
    projections: dict[str, CaseOut] | None = None
    stress_loss_minor: int | None = None
    loss_budget_minor: int | None = None
    sector_exposure_bps: dict[str, int] | None = None
    caps_bps: dict[str, int] | None = None
    no_new_investment: NoActionOut
    label: str


class ScenarioSummary(BaseModel):
    scenario_id: int
    goal_key: str
    status: str
    amount_minor: int
    currency: str
    valid_at: date
    known_at: datetime
    computed_at: datetime
    policy_version: int | None


class AllocationPolicyOut(BaseModel):
    policy_id: int
    version: int
    label: str
    status: Literal["draft", "approved", "retired"]
    settings: dict[str, Any]
    approval_basis: Literal["reviewer", "seed_illustrative"] | None
    created_at: datetime
    approved_at: datetime | None
    approval_note: str | None
    retired_at: datetime | None


class AllocationPolicyDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Annotated[str, Field(min_length=1, max_length=200)]
    settings: dict[str, Any]


class ApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[str, Field(max_length=500)] | None = None


# ---------------------------------------------------------------- interest


@router.post(
    "/customers/{customer_id}/wealth/interests",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordInterest",
    responses=WRITE_RESPONSES,
)
async def record_interest(
    customer_id: CustomerId,
    body: InterestIn,
    request: Request,
    principal: Writer,
    key: IdemKey,
) -> WriteOut:
    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        now = resolve_point(None, None)
        consent = await store.load_consent(conn, party, now)
        if consent is None or consent["status"] != "granted":
            raise Problem(409, "Record the customer's wealth consent before their interests.")
        found = (
            await conn.execute(
                text("SELECT 1 FROM sector WHERE sector_key = :k"), {"k": body.sector_key}
            )
        ).first()
        if found is None:
            raise Problem(400, "Unknown sector.")
        row = (
            await conn.execute(
                text(
                    "INSERT INTO interest_feedback (institution_id, party_id, sector_key,"
                    " response, aspect, question, source, recorded_by) VALUES (:inst, :party,"
                    " :sector, :response, :aspect, :question, 'rm_entry', CAST(:me AS uuid))"
                    " RETURNING feedback_id"
                ),
                {
                    "inst": principal.institution_id,
                    "party": party,
                    "sector": body.sector_key,
                    "response": body.response,
                    "aspect": body.aspect,
                    "question": body.question,
                    "me": principal.subject,
                },
            )
        ).one()
        # Re-project the customer so the graph shows the declared interest.
        await conn.execute(
            text(
                "INSERT INTO outbox_event (event_id, institution_id, aggregate_type,"
                " aggregate_id, event_type, payload) VALUES (:eid, :inst, 'party', :agg,"
                " 'party.changed', CAST(:payload AS jsonb))"
            ),
            {
                "eid": uuid.uuid4(),
                "inst": principal.institution_id,
                "agg": str(party),
                "payload": json.dumps({"party_id": str(party)}),
            },
        )
        return WriteOut(
            kind="interest", version_id=row.feedback_id, replaced=[], trimmed=0, replayed=False
        )

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="interest",
        body=body,
        action=action,
    )


@router.get(
    "/customers/{customer_id}/wealth/interests",
    response_model=Interests,
    operation_id="listInterests",
    responses=problem_responses(401, 403, 404, 422),
)
async def list_interests(
    customer_id: CustomerId, request: Request, caller: ScopedReader
) -> Interests:
    principal = caller.principal
    _no_machines(principal)
    now = resolve_point(None, None)
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        current = await ms.interests(conn, party, now.known_at)
        history = await ms.interest_history(conn, party)
        await _audit_read(conn, scope, customer_id, "wealth_interests", now)
    return Interests(
        customer_id=customer_id,
        current=[InterestOut.model_validate(r) for r in current],
        history=[InterestOut.model_validate(r) for r in history],
        note=INTEREST_NOTE,
    )


# ---------------------------------------------------------------- comparison and scenarios


async def _context(
    conn: AsyncConnection, party: str, goal_key: str, point: AsOf
) -> tuple[al.Context | None, dict[str, Any], list[al.Instrument], Any, dict[str, Any] | None]:
    """Everything a comparison or scenario needs at `point`; the context is None when no
    allocation policy was approved then."""
    run = await assess_at(conn, party, point)
    goal = next((g for g in store.to_goals(run.goals) if g.goal_key == goal_key), None)
    if goal is None:
        raise Problem(404, "Goal not found at this point.")
    policy_row = await ms.allocation_policy(conn, point.known_at)
    instruments = await ms.instruments(conn, point)
    current = await ms.interests(conn, party, point.known_at)
    sectors_held, unmapped, count = await ms.holdings_lookthrough(conn, party, point)
    exposed = {k for i in instruments if i.exposure for k in i.exposure.sectors}
    flags = await ms.sector_flags(conn, exposed, point)
    families: dict[str, str] = {k: v.status for k, v in run.assessment.families.items()}
    inputs = {
        "readiness": run.inputs,
        "families": families,
        "allocation_policy_id": policy_row["policy_id"] if policy_row else None,
        "goal_version": goal.version_id,
        "terms_versions": {i.instrument_key: i.terms.version_id for i in instruments if i.terms},
        "exposure_versions": {
            i.instrument_key: i.exposure.version_id for i in instruments if i.exposure
        },
        "interest_feedback": [r["feedback_id"] for r in current],
        "sector_flags": {k: v for k, v in flags.items() if v},
        "holdings": {"count": count, "unmapped_minor": unmapped, "mapped": sectors_held},
    }
    ctx = None
    if policy_row is not None:
        ctx = al.Context(
            as_of=point.valid_at,
            goal=goal,
            families=families,
            interests={r["sector_key"]: r["response"] for r in current},
            sector_flags=flags,
            existing_sectors=sectors_held,
            unmapped_holdings_minor=unmapped,
            settings=policy_row["settings"],
        )
    return ctx, inputs, instruments, run, policy_row


def _candidate(c: al.Candidate) -> CandidateOut:
    i = c.instrument
    return CandidateOut(
        instrument_key=i.instrument_key,
        name=i.name,
        family=i.family,
        suitability_family=c.suit_family,
        currency=i.currency,
        eligible=c.eligible,
        reasons=c.reasons,
        score_bps=c.score_bps,
        components=c.components,
        missing=c.missing,
        terms=TermsOut.model_validate(i.terms, from_attributes=True) if i.terms else None,
        sectors=i.exposure.sectors if i.exposure else {},
        issuers=i.exposure.issuers if i.exposure else {},
        exposure_version_id=i.exposure.version_id if i.exposure else None,
    )


@router.get(
    "/customers/{customer_id}/wealth/candidates",
    response_model=Comparison,
    operation_id="compareInstruments",
    responses=problem_responses(401, 403, 404, 422),
)
async def compare_instruments(
    *,
    customer_id: CustomerId,
    request: Request,
    caller: ScopedReader,
    goal_key: Annotated[str, Query(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")],
    valid_at: Annotated[date | None, Query()] = None,
    known_at: Annotated[datetime | None, Query()] = None,
) -> Comparison:
    _no_machines(caller.principal)
    point = resolve_point(valid_at, known_at)
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        ctx, inputs, instruments, _run, policy_row = await _context(conn, party, goal_key, point)
        await _audit_read(conn, scope, customer_id, "wealth_candidates", point)
    if ctx is None:
        raise Problem(409, "No allocation policy was approved at this point.")
    candidates = al.compare(instruments, ctx)
    h = inputs["holdings"]
    return Comparison(
        customer_id=customer_id,
        goal_key=goal_key,
        horizon=engine.horizon(point.valid_at, ctx.goal.target_date),
        valid_at=point.valid_at,
        known_at=point.known_at,
        policy=PolicyRef.model_validate(policy_row) if policy_row else None,
        holdings=HoldingsOut(
            count=h["count"], mapped_sectors_minor=h["mapped"], unmapped_minor=h["unmapped_minor"]
        ),
        candidates=[_candidate(c) for c in candidates],
        weights_bps=ctx.settings["ranking_weights_bps"],
        disclaimer=(
            "Comparison for discussion with synthetic catalog data. The order is not a"
            " recommendation; gated instruments stay visible with their reasons."
        ),
    )


def _verified_money(run: Any, fact_type: str, currency: str) -> int | None:
    for f in run.facts:
        if (
            f["fact_type"] == fact_type
            and f["verification_status"] == "verified"
            and f["currency"] == currency
        ):
            return int(f["amount_minor"])
    return None


@router.post(
    "/customers/{customer_id}/wealth/scenarios",
    response_model=Scenario,
    status_code=201,
    operation_id="runAllocationScenario",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def run_scenario(
    *,
    customer_id: CustomerId,
    body: ScenarioIn,
    request: Request,
    caller: ScopedReader,
    valid_at: Annotated[date | None, Query()] = None,
    known_at: Annotated[datetime | None, Query()] = None,
) -> Scenario:
    """Compute and store an allocation scenario for one goal at (valid_at, known_at)."""
    _no_machines(caller.principal)
    point = resolve_point(valid_at, known_at)
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        ctx, inputs, instruments, run, policy_row = await _context(
            conn, party, body.goal_key, point
        )
        goal = next(g for g in store.to_goals(run.goals) if g.goal_key == body.goal_key)
        if ctx is None:
            result: dict[str, Any] = {
                "status": "review_required",
                "reasons": ["allocation_policy_missing"],
                "lines": [],
                "horizon": engine.horizon(point.valid_at, goal.target_date),
                "years": "0",
                "amount_minor": body.amount_minor,
                "currency": goal.currency,
                "target_amount_minor": goal.target_amount_minor,
                "no_new_investment": {
                    "label": "No new investment: the amount stays where it is today.",
                    "value_minor": body.amount_minor,
                    "funding_gap_minor": max(goal.target_amount_minor - body.amount_minor, 0),
                },
                "label": al.LABEL,
            }
        else:
            result = al.scenario(
                ctx=ctx,
                candidates=al.compare(instruments, ctx),
                amount_minor=body.amount_minor,
                investable_surplus_minor=_verified_money(run, "investable_surplus", goal.currency),
                loss_budget_minor=run.assessment.capacity.get("loss_budget_minor")
                if run.assessment.capacity.get("currency") == goal.currency
                else None,
            )
        row = (
            await conn.execute(
                text(
                    "INSERT INTO allocation_scenario (institution_id, party_id, goal_key,"
                    " valid_at, known_at, policy_id, amount_minor, currency, status, inputs,"
                    " result, computed_by) VALUES (:inst, :party, :goal, :valid_at, :known_at,"
                    " :policy, :amount, :currency, :status, CAST(:inputs AS jsonb),"
                    " CAST(:result AS jsonb), CAST(:me AS uuid))"
                    " RETURNING scenario_id, computed_at"
                ),
                {
                    "inst": principal.institution_id,
                    "party": party,
                    "goal": body.goal_key,
                    **point.params(),
                    "policy": inputs["allocation_policy_id"],
                    "amount": body.amount_minor,
                    "currency": goal.currency,
                    "status": result["status"],
                    "inputs": json.dumps(inputs, default=str),
                    "result": json.dumps(result),
                    "me": principal.subject,
                },
            )
        ).one()
        await _audit_read(conn, scope, customer_id, "wealth_scenario", point)
    return Scenario(
        scenario_id=row.scenario_id,
        customer_id=customer_id,
        goal_key=body.goal_key,
        valid_at=point.valid_at,
        known_at=point.known_at,
        computed_at=row.computed_at,
        policy=PolicyRef.model_validate(policy_row) if policy_row else None,
        **result,
    )


@router.get(
    "/customers/{customer_id}/wealth/scenarios",
    response_model=list[ScenarioSummary],
    operation_id="listAllocationScenarios",
    responses=problem_responses(401, 403, 404, 422),
)
async def list_scenarios(
    customer_id: CustomerId,
    request: Request,
    caller: ScopedReader,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[ScenarioSummary]:
    principal = caller.principal
    _no_machines(principal)
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        rows = (
            await conn.execute(
                text(
                    "SELECT s.scenario_id, s.goal_key, s.status, s.amount_minor, s.currency,"
                    " s.valid_at, s.known_at, s.computed_at, p.version AS policy_version"
                    " FROM allocation_scenario s LEFT JOIN allocation_policy p"
                    "   ON p.institution_id = s.institution_id AND p.policy_id = s.policy_id"
                    " WHERE s.party_id = :party ORDER BY s.computed_at DESC LIMIT :limit"
                ),
                {"party": party, "limit": limit},
            )
        ).all()
        await _audit_read(
            conn, scope, customer_id, "wealth_scenario_history", resolve_point(None, None)
        )
    return [ScenarioSummary.model_validate(dict(r._mapping)) for r in rows]


# ---------------------------------------------------------------- allocation policy governance

_SELECT = """
    SELECT policy_id, version, label, status, settings, approval_basis, created_at,
           approved_at, approval_note, retired_at
    FROM allocation_policy
"""


def _policy(r: Any) -> AllocationPolicyOut:
    return AllocationPolicyOut.model_validate(dict(r._mapping))


@router.get(
    "/wealth/allocation-policies",
    response_model=list[AllocationPolicyOut],
    operation_id="listAllocationPolicies",
    responses=problem_responses(401, 403, 404),
)
async def list_policies(request: Request, principal: PolicyReader) -> list[AllocationPolicyOut]:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (await conn.execute(text(_SELECT + " ORDER BY version DESC LIMIT 200"))).all()
    return [_policy(r) for r in rows]


@router.post(
    "/wealth/allocation-policies",
    response_model=AllocationPolicyOut,
    status_code=201,
    operation_id="createAllocationPolicyDraft",
    responses=problem_responses(400, 401, 403, 404, 422),
)
async def create_policy_draft(
    body: AllocationPolicyDraftIn, request: Request, principal: PolicyWriter
) -> AllocationPolicyOut:
    try:
        parsed = policy_rules.validate_settings(body.settings)
    except (ValidationError, ValueError) as exc:
        raise Problem(400, f"Settings are not valid: {str(exc)[:400]}") from exc
    inst = principal.institution_id
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('allocation_policy'))"))
        row = (
            await conn.execute(
                text(
                    "INSERT INTO allocation_policy (institution_id, version, settings, label,"
                    " created_by) SELECT :inst,"
                    " COALESCE((SELECT max(version) FROM allocation_policy), 0) + 1,"
                    " CAST(:settings AS jsonb), :label, :user RETURNING policy_id"
                ),
                {
                    "inst": inst,
                    "settings": json.dumps(parsed),
                    "label": body.label,
                    "user": uuid.UUID(principal.subject),
                },
            )
        ).one()
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action="wealth.allocation_policy.draft_created",
            outcome="success",
            target_type="allocation_policy",
            target_id=str(row.policy_id),
        )
        out = (
            await conn.execute(text(_SELECT + " WHERE policy_id = :id"), {"id": row.policy_id})
        ).one()
    return _policy(out)


@router.post(
    "/wealth/allocation-policies/{policy_id}/approve",
    response_model=AllocationPolicyOut,
    operation_id="approveAllocationPolicy",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def approve_policy(
    policy_id: Annotated[int, Path(gt=0, le=2**62)],
    body: ApprovalIn,
    request: Request,
    principal: PolicyApprover,
) -> AllocationPolicyOut:
    inst = principal.institution_id
    user = uuid.UUID(principal.subject)
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        draft = (
            await conn.execute(
                text(
                    "SELECT status, created_by FROM allocation_policy"
                    " WHERE policy_id = :id FOR UPDATE"
                ),
                {"id": policy_id},
            )
        ).first()
        if draft is None:
            raise Problem(404, "Policy not found.")
        if draft.status != "draft":
            raise Problem(409, "Only a draft can be approved.")
        if draft.created_by == user:
            raise Problem(403, "A policy must be approved by someone other than its author.")
        await conn.execute(
            text(
                "UPDATE allocation_policy SET status = 'retired', retired_at = now()"
                " WHERE status = 'approved'"
            )
        )
        await conn.execute(
            text(
                "UPDATE allocation_policy SET status = 'approved', approval_basis = 'reviewer',"
                " approved_at = now(), approved_by = :user, approval_note = :note"
                " WHERE policy_id = :id"
            ),
            {"user": user, "note": body.note, "id": policy_id},
        )
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action="wealth.allocation_policy.approved",
            outcome="success",
            target_type="allocation_policy",
            target_id=str(policy_id),
        )
        out = (
            await conn.execute(text(_SELECT + " WHERE policy_id = :id"), {"id": policy_id})
        ).one()
    return _policy(out)
