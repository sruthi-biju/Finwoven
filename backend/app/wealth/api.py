"""Wealth 5A API (WEALTH-01, handbook §18.3-18.4): a customer's wealth fact-find and readiness.

Behind FINWOVEN_FEATURE_WEALTH: with the flag off every route answers 404, so core runs as
before. The routes stay registered either way so the API description and the web client do not
change with the flag.

- Reads use the caller's customer scope (app.auth.scope); out of scope is 404. Every read of
  wealth data by a person is audited with its purpose. Machine clients get 403 (no wealth tools
  until 5E).
- Writes (consent, financial facts, goals, questionnaire answers) need `wealth:write` (RMs and
  managers), an `Idempotency-Key`, and keep history: a new version, never an overwrite. Facts an
  RM enters are `declared` unless verified against a named document.
- Readiness runs the deterministic gates in app.suitability.engine at a bitemporal point and
  stores each result with the versions it used. It is a discussion gate, not advice.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.customers import resolve_point
from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.auth.scope import CustomerScope, ScopedReader, require_party, resolve
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses
from app.core.temporal import AsOf
from app.suitability import engine
from app.wealth import store

DISCLAIMER = (
    "Readiness gates for a conversation, not advice or a recommendation. Thresholds and the"
    " questionnaire are illustrative until compliance approves validated versions."
)


def wealth_enabled(request: Request) -> None:
    if not request.app.state.settings.feature_wealth:
        raise Problem(404, "Not found.")


router = APIRouter(prefix="/api/v1", tags=["wealth"], dependencies=[Depends(wealth_enabled)])
CustomerId = Annotated[str, Path(pattern=r"^[A-Za-z0-9._:-]{1,64}$")]
Writer = Annotated[Principal, Depends(require("wealth:write"))]
IdemKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        pattern=r"^[A-Za-z0-9._:-]{8,100}$",
        description="Client-chosen key; repeating it with the same body returns the first answer",
    ),
]
Note = Annotated[str, Field(max_length=500)] | None
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
FactType = Literal[
    "essential_expenses_monthly",
    "emergency_reserve",
    "debt_service_monthly",
    "investable_surplus",
    "net_income_monthly",
    "dependants",
    "external_holdings_known",
    "legal_age_verified",
]
COUNT_FACTS = frozenset({"dependants"})
FLAG_FACTS = frozenset({"external_holdings_known", "legal_age_verified"})
MAX_MINOR = 10**15


# ---------------------------------------------------------------- models


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")
    valid_from: date | None = Field(
        default=None, description="Business date the version applies from (default today)"
    )
    note: Note = None


class ConsentIn(_In):
    status: Literal["granted", "withdrawn"]
    expires_on: date | None = None


class FactIn(_In):
    fact_type: FactType
    amount_minor: Annotated[int, Field(ge=0, le=MAX_MINOR)] | None = None
    currency: Currency | None = None
    count_value: Annotated[int, Field(ge=0, le=50)] | None = None
    flag_value: bool | None = None
    verification_status: Literal["declared", "verified", "disputed"] = "declared"
    valid_to: date | None = None


class GoalIn(_In):
    goal_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")] | None = Field(
        default=None, description="Omit to create a goal; give it to record a new version"
    )
    kind: Literal[
        "emergency_fund",
        "home",
        "education",
        "retirement",
        "wealth_creation",
        "major_purchase",
        "other",
    ]
    label: Annotated[str, Field(min_length=1, max_length=120)]
    target_amount_minor: Annotated[int, Field(gt=0, le=MAX_MINOR)]
    currency: Currency
    target_date: date
    priority: Annotated[int, Field(ge=1, le=5)] = 3
    status: Literal["active", "achieved", "abandoned"] = "active"


class QuestionnaireIn(_In):
    questionnaire_id: Annotated[int, Field(gt=0, le=2**62)]
    answers: dict[Annotated[str, Field(max_length=64)], Annotated[str, Field(max_length=64)]]
    customer_confirmed: bool


class WriteOut(BaseModel):
    kind: Literal[
        "consent",
        "fact",
        "goal",
        "questionnaire",
        "interest",
        "education_session",
        "knowledge_attempt",
        "choice",
        "education_preference",
        "plan",
        "coverage",
        "coverage_end",
        "target",
        "target_withdrawn",
        "tracking_refresh",
        "monthly_review",
    ]
    version_id: int
    replaced: list[int]
    trimmed: int
    goal_key: str | None = None
    replayed: bool = Field(description="True when this answer repeats an earlier request")


class ConsentOut(BaseModel):
    version_id: int
    status: str
    expires_on: date | None
    valid_from: date
    valid_to: date | None
    system_from: datetime
    source: str
    note: str | None


class FactOut(BaseModel):
    version_id: int
    fact_type: str
    amount_minor: int | None
    currency: str | None
    count_value: int | None
    flag_value: bool | None
    verification_status: str
    valid_from: date
    valid_to: date | None
    system_from: datetime
    source: str
    note: str | None


class GoalOut(BaseModel):
    version_id: int
    goal_key: str
    kind: str
    label: str
    target_amount_minor: int
    currency: str
    target_date: date
    priority: int
    status: str
    horizon: engine.Horizon
    valid_from: date
    valid_to: date | None
    system_from: datetime
    source: str


class ResponseOut(BaseModel):
    version_id: int
    questionnaire_id: int
    questionnaire_version: int
    questionnaire_status: str
    answers: dict[str, str]
    customer_confirmed: bool
    review_due: date
    valid_from: date
    system_from: datetime
    source: str


class WealthProfile(BaseModel):
    customer_id: str
    valid_at: date
    known_at: datetime
    consent: ConsentOut | None
    facts: list[FactOut]
    goals: list[GoalOut]
    questionnaire: ResponseOut | None


class FamilyOut(BaseModel):
    status: engine.Status
    reasons: list[str]


class WillingnessOut(BaseModel):
    band: str | None = None
    score: int | None = None
    validated: bool = False
    effective_band: str | None = None
    capacity_below_willingness: bool | None = None


class CapacityOut(BaseModel):
    band: str | None = None
    currency: str | None = None
    reserve_months: str | None = None
    reserve_shortfall_minor: int | None = None
    debt_service_bps: int | None = None
    loss_budget_minor: int | None = None


class GoalHorizon(BaseModel):
    goal_key: str
    kind: str
    label: str
    target_amount_minor: int
    currency: str
    target_date: date
    priority: int
    horizon: engine.Horizon


class PolicyRef(BaseModel):
    policy_id: int
    version: int
    approval_basis: str | None


class Readiness(BaseModel):
    result_id: int
    customer_id: str
    valid_at: date
    known_at: datetime
    computed_at: datetime
    overall: engine.Status
    policy: PolicyRef | None
    questionnaire_status: str | None
    financial_stress: bool | None = Field(description="From core; null when unknown")
    willingness: WillingnessOut
    capacity: CapacityOut
    knowledge: dict[str, int | None]
    immediate_liquidity_need: bool | None
    goals: list[GoalHorizon]
    families: dict[str, FamilyOut]
    unknowns: list[str]
    notes: list[str]
    disclaimer: str


class ReadinessSummary(BaseModel):
    result_id: int
    valid_at: date
    known_at: datetime
    computed_at: datetime
    overall: engine.Status
    policy_version: int | None


# ---------------------------------------------------------------- helpers


@dataclass(frozen=True)
class AssessmentRun:
    assessment: engine.Assessment
    inputs: dict[str, Any]
    policy_row: dict[str, Any] | None
    response: dict[str, Any] | None
    stress: bool | None
    facts: list[dict[str, Any]]
    goals: list[dict[str, Any]]


async def assess_at(conn: AsyncConnection, party: str, point: AsOf) -> AssessmentRun:
    """Load the 5A inputs at a bitemporal point and run the readiness gates (shared by the
    readiness and the 5C scenario routes)."""
    consent = await store.load_consent(conn, party, point)
    facts = await store.load_facts(conn, party, point)
    goals = await store.load_goals(conn, party, point)
    response = await store.load_response(conn, party, point)
    policy_row = await store.load_policy(conn, point.known_at)
    stress, snapshot_id = await store.load_stress(conn, party, point)
    assessment = engine.assess(
        as_of=point.valid_at,
        policy=store.to_policy(policy_row),
        consent=store.to_consent(consent),
        facts=store.to_facts(facts),
        goals=store.to_goals(goals),
        questionnaire=store.to_questionnaire(response),
        financial_stress=stress,
    )
    inputs = {
        "consent_version": consent["version_id"] if consent else None,
        "fact_versions": {f["fact_type"]: f["version_id"] for f in facts},
        "goal_versions": [g["version_id"] for g in goals],
        "questionnaire_response_version": response["version_id"] if response else None,
        "policy_id": policy_row["policy_id"] if policy_row else None,
        "stress_snapshot_id": snapshot_id,
    }
    return AssessmentRun(assessment, inputs, policy_row, response, stress, facts, goals)


def refuse_advisers(principal: Principal) -> None:
    """Readiness checks and scenarios store a record, so they are writes. Advisers write nothing
    except plan reviews (ADR-064; security review 2026-12-10). Compliance may still run them with
    a stated purpose, as Phase 5A allowed."""
    if principal.role == "adviser":
        raise Problem(403, "Advisers review plans; they do not run or store calculations.")


def _no_machines(principal: Principal) -> None:
    if principal.kind != "user":
        raise Problem(403, "Wealth data is not available to machine clients.")


async def _scope(conn: AsyncConnection, principal: Principal, purpose: str | None) -> CustomerScope:
    _no_machines(principal)
    return await resolve(conn, principal, purpose)


async def _audit_read(
    conn: AsyncConnection, scope: CustomerScope, customer_id: str, view: str, point: AsOf
) -> None:
    p = scope.principal
    await record(
        conn,
        institution_id=p.institution_id,
        actor_type=p.kind,
        actor_id=p.subject,
        action="wealth.read",
        outcome="success",
        target_type="customer",
        target_id=customer_id,
        details={
            "view": view,
            "purpose": scope.purpose,
            "valid_at": point.valid_at.isoformat(),
            "known_at": point.known_at.isoformat(),
        },
    )


def _today() -> date:
    return datetime.now(UTC).date()


def _check_dates(valid_from: date, valid_to: date | None = None) -> None:
    if valid_from > _today():
        raise Problem(400, "valid_from cannot be in the future.")
    if valid_to is not None and valid_to <= valid_from:
        raise Problem(400, "valid_to must be after valid_from.")


async def _check_currency(conn: AsyncConnection, code: str) -> None:
    found = (
        await conn.execute(text("SELECT 1 FROM currency WHERE code = :c"), {"c": code})
    ).first()
    if found is None:
        raise Problem(400, f"Unknown currency {code}.")


async def _write(
    request: Request,
    principal: Principal,
    *,
    customer_id: str,
    key: str,
    kind: str,
    body: BaseModel,
    action: Any,
) -> WriteOut:
    """Shared write path: scope, idempotency, the write itself (`action(conn, party)` returns
    the WriteOut) and the audit record, in one tenant transaction."""
    digest = hashlib.sha256(
        json.dumps(
            {"customer": customer_id, "kind": kind, "body": body.model_dump(mode="json")},
            sort_keys=True,
        ).encode()
    ).hexdigest()
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, None)
        party = await require_party(conn, scope, customer_id)
        seen = (
            await conn.execute(
                text(
                    "SELECT request_hash, response FROM wealth_request"
                    " WHERE user_id = CAST(:me AS uuid) AND idempotency_key = :k"
                ),
                {"me": principal.subject, "k": key},
            )
        ).first()
        if seen is not None:
            if seen.request_hash != digest:
                raise Problem(409, "This idempotency key was already used for another request.")
            return WriteOut.model_validate({**seen.response, "replayed": True})
        try:
            out: WriteOut = await action(conn, party)
        except store.VerifiedConflict:
            raise Problem(
                409,
                "A verified value applies in that period; record a verified correction or mark"
                " the existing value disputed first.",
            ) from None
        saved = (
            await conn.execute(
                text(
                    "INSERT INTO wealth_request (institution_id, user_id, idempotency_key,"
                    " request_hash, response) VALUES (:inst, CAST(:me AS uuid), :k, :h,"
                    " CAST(:resp AS jsonb)) ON CONFLICT DO NOTHING RETURNING 1"
                ),
                {
                    "inst": principal.institution_id,
                    "me": principal.subject,
                    "k": key,
                    "h": digest,
                    "resp": out.model_dump_json(exclude={"replayed"}),
                },
            )
        ).first()
        if saved is None:  # a concurrent request with the same key won; this one rolls back
            raise Problem(409, "A request with this idempotency key is in progress; retry.")
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type="user",
            actor_id=principal.subject,
            action=f"wealth.{kind}.recorded",
            outcome="success",
            target_type="customer",
            target_id=customer_id,
            details={"version_id": out.version_id, "replaced": out.replaced},
        )
    return out


def _entry(inst: Any, party: str, principal: Principal, body: _In) -> dict[str, Any]:
    return {
        "institution_id": inst,
        "party_id": party,
        "valid_from": body.valid_from or _today(),
        "source": "rm_entry",
        "recorded_by": principal.subject,
        "note": body.note,
    }


WRITE_RESPONSES = problem_responses(400, 401, 403, 404, 409, 422)


# ---------------------------------------------------------------- profile


@router.get(
    "/customers/{customer_id}/wealth/profile",
    response_model=WealthProfile,
    operation_id="getWealthProfile",
    responses=problem_responses(401, 403, 404, 422),
)
async def get_profile(
    customer_id: CustomerId,
    request: Request,
    caller: ScopedReader,
    valid_at: Annotated[date | None, Query()] = None,
    known_at: Annotated[datetime | None, Query()] = None,
) -> WealthProfile:
    # Refuse machine clients before validating the as-of point, so they always get 403.
    _no_machines(caller.principal)
    point = resolve_point(valid_at, known_at)
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        consent = await store.load_consent(conn, party, point)
        facts = await store.load_facts(conn, party, point)
        goals = await store.load_goals(conn, party, point)
        response = await store.load_response(conn, party, point)
        await _audit_read(conn, scope, customer_id, "wealth_profile", point)
    return WealthProfile(
        customer_id=customer_id,
        valid_at=point.valid_at,
        known_at=point.known_at,
        consent=ConsentOut.model_validate(consent) if consent else None,
        facts=[FactOut.model_validate(f) for f in facts],
        goals=[
            GoalOut.model_validate(
                {**g, "horizon": engine.horizon(point.valid_at, g["target_date"])}
            )
            for g in goals
        ],
        questionnaire=ResponseOut.model_validate(response) if response else None,
    )


@router.post(
    "/customers/{customer_id}/wealth/consent",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordWealthConsent",
    responses=WRITE_RESPONSES,
)
async def record_consent(
    customer_id: CustomerId,
    body: ConsentIn,
    request: Request,
    principal: Writer,
    idempotency_key: IdemKey,
) -> WriteOut:
    start = body.valid_from or _today()
    _check_dates(start)
    if body.expires_on is not None and body.expires_on <= start:
        raise Problem(400, "expires_on must be after valid_from.")
    if body.status == "withdrawn" and body.expires_on is not None:
        raise Problem(400, "A withdrawal has no expiry date.")

    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        done = await store.supersede(
            conn,
            "wealth_consent",
            {
                **_entry(principal.institution_id, party, principal, body),
                "purpose": "wealth_fact_find",
                "status": body.status,
                "expires_on": body.expires_on,
            },
        )
        return WriteOut(kind="consent", replayed=False, **done)

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=idempotency_key,
        kind="consent",
        body=body,
        action=action,
    )


@router.post(
    "/customers/{customer_id}/wealth/facts",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordInvestorFact",
    responses=WRITE_RESPONSES,
)
async def record_fact(
    customer_id: CustomerId,
    body: FactIn,
    request: Request,
    principal: Writer,
    idempotency_key: IdemKey,
) -> WriteOut:
    _check_dates(body.valid_from or _today(), body.valid_to)
    money = body.amount_minor is not None or body.currency is not None
    if body.fact_type in COUNT_FACTS:
        ok = body.count_value is not None and not money and body.flag_value is None
    elif body.fact_type in FLAG_FACTS:
        ok = body.flag_value is not None and not money and body.count_value is None
    else:
        ok = (
            body.amount_minor is not None
            and body.currency is not None
            and body.count_value is None
            and body.flag_value is None
        )
    if not ok:
        raise Problem(
            400,
            f"{body.fact_type} takes "
            + (
                "count_value"
                if body.fact_type in COUNT_FACTS
                else "flag_value"
                if body.fact_type in FLAG_FACTS
                else "amount_minor and currency"
            )
            + " only.",
        )
    if body.verification_status == "verified" and not (body.note and body.note.strip()):
        raise Problem(400, "A verified fact needs a note naming the document that was checked.")

    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        if body.currency:
            await _check_currency(conn, body.currency)
        done = await store.supersede(
            conn,
            "investor_fact",
            {
                **_entry(principal.institution_id, party, principal, body),
                "valid_to": body.valid_to,
                "fact_type": body.fact_type,
                "amount_minor": body.amount_minor,
                "currency": body.currency,
                "count_value": body.count_value,
                "flag_value": body.flag_value,
                "verification_status": body.verification_status,
            },
        )
        return WriteOut(kind="fact", replayed=False, **done)

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=idempotency_key,
        kind="fact",
        body=body,
        action=action,
    )


@router.post(
    "/customers/{customer_id}/wealth/goals",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordInvestorGoal",
    responses=WRITE_RESPONSES,
)
async def record_goal(
    customer_id: CustomerId,
    body: GoalIn,
    request: Request,
    principal: Writer,
    idempotency_key: IdemKey,
) -> WriteOut:
    start = body.valid_from or _today()
    _check_dates(start)
    if body.target_date <= start and body.status == "active":
        raise Problem(400, "An active goal needs a target date after valid_from.")

    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        await _check_currency(conn, body.currency)
        key = body.goal_key
        if key is None:
            key = "g-" + secrets.token_hex(8)
        else:
            owner = (
                await conn.execute(
                    text("SELECT party_id FROM investor_goal WHERE goal_key = :k LIMIT 1"),
                    {"k": key},
                )
            ).first()
            if owner is None or str(owner.party_id) != party:
                raise Problem(404, "Goal not found for this customer.")
        done = await store.supersede(
            conn,
            "investor_goal",
            {
                **_entry(principal.institution_id, party, principal, body),
                "goal_key": key,
                "kind": body.kind,
                "label": body.label,
                "target_amount_minor": body.target_amount_minor,
                "currency": body.currency,
                "target_date": body.target_date,
                "priority": body.priority,
                "status": body.status,
            },
        )
        await store.reproject(conn, principal.institution_id, party)
        return WriteOut(kind="goal", goal_key=key, replayed=False, **done)

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=idempotency_key,
        kind="goal",
        body=body,
        action=action,
    )


def _check_answers(definition: dict[str, Any], answers: dict[str, str]) -> None:
    questions = definition.get("questions", {})
    for qid, option in answers.items():
        if qid not in questions:
            raise Problem(400, f"Unknown question {qid}.")
        if option not in questions[qid].get("options", {}):
            raise Problem(400, f"Unknown option {option} for {qid}.")


@router.post(
    "/customers/{customer_id}/wealth/questionnaire",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordQuestionnaireResponse",
    responses=WRITE_RESPONSES,
)
async def record_questionnaire(
    customer_id: CustomerId,
    body: QuestionnaireIn,
    request: Request,
    principal: Writer,
    idempotency_key: IdemKey,
) -> WriteOut:
    start = body.valid_from or _today()
    _check_dates(start)

    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        q = (
            await conn.execute(
                text(
                    "SELECT status, definition FROM questionnaire_version"
                    " WHERE questionnaire_id = :id"
                ),
                {"id": body.questionnaire_id},
            )
        ).first()
        if q is None or q.status == "retired":
            raise Problem(400, "Unknown or retired questionnaire.")
        _check_answers(q.definition, body.answers)
        done = await store.supersede(
            conn,
            "questionnaire_response",
            {
                **_entry(principal.institution_id, party, principal, body),
                "questionnaire_id": body.questionnaire_id,
                "answers": json.dumps(body.answers, sort_keys=True),
                "customer_confirmed": body.customer_confirmed,
                "review_due": engine.add_months(start, 12),
            },
        )
        return WriteOut(kind="questionnaire", replayed=False, **done)

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=idempotency_key,
        kind="questionnaire",
        body=body,
        action=action,
    )


# ---------------------------------------------------------------- readiness


def _result_json(a: engine.Assessment) -> dict[str, Any]:
    return {
        "overall": a.overall,
        "willingness": a.willingness,
        "capacity": a.capacity,
        "knowledge": a.knowledge,
        "immediate_liquidity_need": a.liquidity.get("immediate_need"),
        "goals": a.goals,
        "families": {k: {"status": v.status, "reasons": v.reasons} for k, v in a.families.items()},
        "unknowns": a.unknowns,
        "notes": a.notes,
    }


@router.post(
    "/customers/{customer_id}/wealth/readiness",
    response_model=Readiness,
    status_code=201,
    operation_id="evaluateWealthReadiness",
    responses=problem_responses(400, 401, 403, 404, 422),
)
async def evaluate_readiness(
    customer_id: CustomerId,
    request: Request,
    caller: ScopedReader,
    valid_at: Annotated[date | None, Query()] = None,
    known_at: Annotated[datetime | None, Query()] = None,
) -> Readiness:
    """Run the readiness gates at (valid_at, known_at) and store the result with the versions it
    used. Missing, stale, unverified or disputed inputs make it abstain (REVIEW_REQUIRED)."""
    # Refuse machine clients before validating the as-of point, so they always get 403.
    _no_machines(caller.principal)
    refuse_advisers(caller.principal)
    point = resolve_point(valid_at, known_at)
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        run = await assess_at(conn, party, point)
        assessment, inputs, policy_row = run.assessment, run.inputs, run.policy_row
        response, stress = run.response, run.stress
        result = _result_json(assessment)
        row = (
            await conn.execute(
                text(
                    "INSERT INTO suitability_result (institution_id, party_id, valid_at, known_at,"
                    " policy_id, inputs, result, computed_by) VALUES (:inst, :party, :valid_at,"
                    " :known_at, :policy, CAST(:inputs AS jsonb), CAST(:result AS jsonb),"
                    " CAST(:me AS uuid)) RETURNING result_id, computed_at"
                ),
                {
                    "inst": principal.institution_id,
                    "party": party,
                    **point.params(),
                    "policy": inputs["policy_id"],
                    "inputs": json.dumps(inputs),
                    "result": json.dumps(result),
                    "me": principal.subject,
                },
            )
        ).one()
        await _audit_read(conn, scope, customer_id, "wealth_readiness", point)
    return Readiness(
        result_id=row.result_id,
        customer_id=customer_id,
        valid_at=point.valid_at,
        known_at=point.known_at,
        computed_at=row.computed_at,
        policy=PolicyRef.model_validate(policy_row) if policy_row else None,
        questionnaire_status=response["questionnaire_status"] if response else None,
        financial_stress=stress,
        disclaimer=DISCLAIMER,
        **result,
    )


@router.get(
    "/customers/{customer_id}/wealth/readiness",
    response_model=list[ReadinessSummary],
    operation_id="listWealthReadiness",
    responses=problem_responses(401, 403, 404, 422),
)
async def list_readiness(
    customer_id: CustomerId,
    request: Request,
    caller: ScopedReader,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[ReadinessSummary]:
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        rows = (
            await conn.execute(
                text(
                    "SELECT r.result_id, r.valid_at, r.known_at, r.computed_at,"
                    " r.result->>'overall' AS overall, p.version AS policy_version"
                    " FROM suitability_result r LEFT JOIN suitability_policy p"
                    "   ON p.institution_id = r.institution_id AND p.policy_id = r.policy_id"
                    " WHERE r.party_id = :party ORDER BY r.computed_at DESC LIMIT :limit"
                ),
                {"party": party, "limit": limit},
            )
        ).all()
        await _audit_read(
            conn, scope, customer_id, "wealth_readiness_history", resolve_point(None, None)
        )
    return [ReadinessSummary.model_validate(dict(r._mapping)) for r in rows]
