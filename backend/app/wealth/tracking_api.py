"""Wealth tracking API (owner guide 2026-12-10; proposed WEALTH-08..12, ADR-074..078). Behind
FINWOVEN_FEATURE_WEALTH like the rest of wealth.

Reads (customer scope, purpose for compliance, audited like other wealth reads):
- GET  /customers/{id}/wealth/tracking            dated portfolio, income, watchlist, targets,
                                                  open questions, review cases, cash flow
- GET  /customers/{id}/wealth/snapshot.xlsx       the same as a dated .xlsx (audited download)
- GET  /wealth/cases                              the caller's review queue
- GET  /wealth/tracking-health                    unresolved, stale, false and repeated alerts
Writes (`wealth:write`: RM and manager; idempotent, audited, consent required):
- POST /customers/{id}/wealth/coverage            record an authorised provider account
- POST /customers/{id}/wealth/coverage/{cid}/end  access ended: retrieval stops
- POST /customers/{id}/wealth/targets             a price level the customer stated
- POST /customers/{id}/wealth/targets/{tid}/withdraw
- POST /customers/{id}/wealth/tracking/refresh    reconcile and update review cases now
- POST /customers/{id}/wealth/monthly-reviews     compute and store a month's summary
- POST /wealth/cases/{case_id}/close | /defer     outcome, or a review date

Nothing here orders, sells, contacts or recommends. A target crossing is a question for the RM.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.customers import resolve_point
from app.audit.recorder import record
from app.auth.principal import Principal
from app.auth.scope import ScopedReader, require_party
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses
from app.wealth import snapshot as snap
from app.wealth import store
from app.wealth import tracking as t
from app.wealth import tracking_store as ts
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

router = APIRouter(prefix="/api/v1", tags=["wealth"], dependencies=[Depends(wealth_enabled)])
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")]
CaseId = Annotated[int, Path(ge=1)]
LABEL = (
    "Synthetic data. Positions come from authorised broker records; values use the last observed"
    " price with its date. Stale or missing prices make totals partial. Targets are what the"
    " customer said; reaching one asks the RM to confirm, it is never a buy or sell signal."
)
CLOSED = ("resolved", "dismissed", "no_action", "withdrawn")

# ---------------------------------------------------------------- models


class CoverageOut(BaseModel):
    coverage_id: int
    account: str
    ownership_bps: int
    authorised_from: date
    authorised_to: date | None
    complete_through: date | None
    active: bool
    synthetic: bool


class PositionOut(BaseModel):
    account: str
    instrument_key: str
    name: str
    quantity: str
    cost_minor: int
    unit_cost_minor: str | None
    price_minor: int | None
    price_date: date | None
    price_source: str | None
    value_minor: int | None
    gain_minor: int | None
    stale: bool
    position_as_of: date
    reconciliation: Literal["matched", "differs", "unconfirmed"]
    gaps: list[str]


class ReconciliationOut(BaseModel):
    account: str
    instrument_key: str
    name: str
    status: Literal["matched", "differs", "unconfirmed"]
    ledger_quantity: str
    statement_quantity: str | None
    statement_as_of: date | None
    last_verified_quantity: str | None
    last_verified_as_of: date | None


class TotalsOut(BaseModel):
    cost_minor: int
    value_minor: int
    partial: bool
    missing_prices: int
    stale_prices: int
    current_share_bps: int = Field(description="Share of cost backed by a current price")


class IncomeOut(BaseModel):
    account: str
    income_key: str
    instrument_key: str
    name: str
    pay_date: date
    net_minor: int
    currency: str
    bank_credit: str | None = Field(description="The matching bank credit; counted once")


class HoldingOut(BaseModel):
    instrument_key: str
    name: str
    quantity: str


class WatchlistOut(BaseModel):
    holdings: list[HoldingOut] = Field(description="From verified positions only")
    interests: list[str] = Field(description="Sectors the customer confirmed")


class TargetOut(BaseModel):
    target_id: int
    instrument_key: str
    name: str
    direction: Literal["above", "below"]
    target_minor: int
    currency: str
    stated_on: date
    state: Literal["not_reached", "reached", "suppressed_stale", "no_quote", "not_held"]
    reason: str
    quote_minor: int | None
    quote_date: date | None


class TrackingCaseOut(BaseModel):
    case_id: int
    customer_id: str
    kind: str
    title: str
    question: str
    evidence: dict[str, object]
    status: Literal["open", "deferred", "resolved", "dismissed", "no_action", "withdrawn"]
    opened_at: datetime
    deferred_until: date | None
    closed_at: datetime | None
    outcome_note: str | None
    feedback: str | None
    feedback_reason: str | None


class CashFlowMonth(BaseModel):
    month: date
    currency: str
    inflow_minor: int
    outflow_minor: int


class CashFlowOut(BaseModel):
    from_: date = Field(alias="from")
    to: date
    months: list[CashFlowMonth]
    label: str

    model_config = ConfigDict(populate_by_name=True)


class MonthlyOut(BaseModel):
    review_id: int
    month_start: date
    currency: str
    opening_value_minor: int
    closing_value_minor: int
    contributions_minor: int
    withdrawals_minor: int
    income_minor: int
    market_change_minor: int
    realised_minor: int
    partial: bool
    notes: list[str]
    computed_at: datetime
    changed_since_prior: dict[str, int] | None


class Tracking(BaseModel):
    customer_id: str
    as_of: date
    known_at: datetime
    currency: str
    coverage: list[CoverageOut]
    positions: list[PositionOut]
    reconciliation: list[ReconciliationOut]
    totals: TotalsOut
    income: list[IncomeOut]
    income_total_minor: int
    unmatched_income: list[str]
    watchlist: WatchlistOut
    targets: list[TargetOut]
    questions: list[str]
    cases: list[TrackingCaseOut]
    cash_flow: CashFlowOut
    monthly: list[MonthlyOut]
    label: str


class CoverageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_key: Key
    account_ref: Key
    ownership_bps: Annotated[int, Field(ge=1, le=10000)] = 10000
    authorised_from: date
    complete_through: date | None = None


class CoverageEndIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ended_on: date
    note: Annotated[str, Field(min_length=1, max_length=300)]


class TargetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument_key: Key
    direction: Literal["above", "below"]
    target_minor: Annotated[int, Field(gt=0, le=10**15)]
    stated_on: date
    note: Annotated[str, Field(max_length=300)] | None = None


class EmptyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MonthIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    month_start: date


class CaseCloseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["resolved", "dismissed", "no_action"]
    note: Annotated[str, Field(min_length=1, max_length=500)]
    feedback: Literal["useful", "not_useful"] | None = None
    feedback_reason: (
        Literal["accurate", "already_known", "wrong_data", "not_relevant", "bad_timing", "other"]
        | None
    ) = None


class DeferIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    until: date
    note: Annotated[str, Field(min_length=1, max_length=500)]


class CaseQueue(BaseModel):
    cases: list[TrackingCaseOut]
    total: int


class HealthOut(BaseModel):
    open_by_kind: dict[str, int]
    open_total: int
    deferred: int
    closed_last_30_days: int
    no_action_last_30_days: int = Field(
        description="Well-supported no-action is a completed review"
    )
    false_alerts_last_30_days: int = Field(description="Dismissed with feedback 'wrong_data'")
    reopened_last_30_days: int
    withdrawn_by_new_evidence_last_30_days: int
    median_hours_to_close: float | None
    stale_price_instruments: int
    instruments_with_prices: int
    quarantined_deliveries_last_30_days: int
    note: str


# ---------------------------------------------------------------- helpers


async def _require_consent(conn: AsyncConnection, party: str) -> None:
    consent = await store.load_consent(conn, party, resolve_point(None, None))
    if consent is None or consent["status"] != "granted":
        raise Problem(409, "Record the customer's wealth consent first.")


def _no_advisers(principal: Principal) -> None:
    if principal.role == "adviser":
        raise Problem(403, "Advisers review plans; they do not manage tracking records.")


async def _cases(
    conn: AsyncConnection, where: str, params: Mapping[str, object], limit: int = 200
) -> list[TrackingCaseOut]:
    rows = (
        await conn.execute(
            text(
                "SELECT c.case_id, p.party_key AS customer_id, c.kind, c.title, c.question,"  # noqa: S608 - fixed predicates only
                " c.evidence, c.status, c.opened_at, c.deferred_until, c.closed_at,"
                " c.outcome_note, c.feedback, c.feedback_reason FROM wealth_review_case c"
                " JOIN party p ON p.institution_id = c.institution_id AND p.party_id = c.party_id"
                f" WHERE {where} ORDER BY (c.status IN ('open', 'deferred')) DESC,"
                " c.opened_at DESC, c.case_id DESC LIMIT :lim"
            ),
            {**params, "lim": limit},
        )
    ).all()
    return [TrackingCaseOut.model_validate(dict(r._mapping)) for r in rows]


async def _monthly(conn: AsyncConnection, party: str) -> list[MonthlyOut]:
    rows = (
        await conn.execute(
            text(
                "SELECT DISTINCT ON (month_start) review_id, month_start, currency, summary,"
                " computed_at FROM wealth_monthly_review WHERE party_id = :p"
                " ORDER BY month_start DESC, computed_at DESC LIMIT 12"
            ),
            {"p": party},
        )
    ).all()
    out: list[MonthlyOut] = []
    ordered = sorted(rows, key=lambda r: r.month_start)
    prior: dict[str, object] | None = None
    for r in ordered:
        s = dict(r.summary)
        changed = None
        if prior is not None:
            changed = {
                k: int(s[k]) - int(prior[k])  # type: ignore[call-overload]
                for k in ("closing_value_minor", "income_minor", "contributions_minor")
            }
        out.append(
            MonthlyOut(
                review_id=r.review_id,
                month_start=r.month_start,
                currency=r.currency,
                opening_value_minor=s["opening_value_minor"],
                closing_value_minor=s["closing_value_minor"],
                contributions_minor=s["contributions_minor"],
                withdrawals_minor=s["withdrawals_minor"],
                income_minor=s["income_minor"],
                market_change_minor=s["market_change_minor"],
                realised_minor=s["realised_minor"],
                partial=s["partial"],
                notes=s["notes"],
                computed_at=r.computed_at,
                changed_since_prior=changed,
            )
        )
        prior = s
    return list(reversed(out))


async def _view(
    conn: AsyncConnection, customer_id: str, party: str, valid_at: date, known_at: datetime
) -> Tracking:
    currency = await ts.institution_currency(conn)
    v = await ts.build(conn, party, valid_at, known_at, currency)
    return Tracking(
        customer_id=customer_id,
        as_of=valid_at,
        known_at=known_at,
        currency=currency,
        coverage=[CoverageOut.model_validate(c) for c in v["coverage"]],
        positions=[PositionOut.model_validate(p) for p in v["positions"]],
        reconciliation=[ReconciliationOut.model_validate(r) for r in v["reconciliation"]],
        totals=TotalsOut.model_validate(v["totals"]),
        income=[IncomeOut.model_validate(i) for i in v["income"]],
        income_total_minor=v["income_total_minor"],
        unmatched_income=v["unmatched_income"],
        watchlist=WatchlistOut.model_validate(v["watchlist"]),
        targets=[TargetOut.model_validate(x) for x in v["targets"]],
        questions=v["questions"],
        cases=await _cases(conn, "c.party_id = :p", {"p": party}, 50),
        cash_flow=CashFlowOut.model_validate(await ts.cash_flow(conn, party, valid_at, known_at)),
        monthly=await _monthly(conn, party),
        label=LABEL,
    )


# ---------------------------------------------------------------- reads


@router.get(
    "/customers/{customer_id}/wealth/tracking",
    response_model=Tracking,
    operation_id="getWealthTracking",
    responses=problem_responses(400, 401, 403, 404, 422),
)
async def get_tracking(
    customer_id: CustomerId,
    request: Request,
    caller: ScopedReader,
    valid_at: date | None = None,
    known_at: datetime | None = None,
) -> Tracking:
    principal = caller.principal
    _no_machines(principal)
    point = resolve_point(valid_at, known_at)
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        out = await _view(conn, customer_id, party, point.valid_at, point.known_at)
        await _audit_read(conn, scope, customer_id, "wealth_tracking", point)
    return out


@router.get(
    "/customers/{customer_id}/wealth/snapshot.xlsx",
    operation_id="downloadWealthSnapshot",
    response_class=Response,
    responses={
        200: {
            "content": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {}},
            "description": "The customer's dated wealth snapshot",
        },
        **problem_responses(401, 403, 404, 422),
    },
)
async def download_snapshot(
    customer_id: CustomerId, request: Request, caller: ScopedReader
) -> Response:
    principal = caller.principal
    _no_machines(principal)
    point = resolve_point(None, None)
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        currency = await ts.institution_currency(conn)
        v = await ts.build(conn, party, point.valid_at, point.known_at, currency)
        await _audit_read(conn, scope, customer_id, "wealth_snapshot_xlsx", point)
    body = snap.build_xlsx(snap.snapshot_sheets(customer_id, v))  # type: ignore[arg-type]
    name = f"finwoven-wealth-{customer_id}-{point.valid_at.isoformat()}.xlsx"
    return Response(
        content=body,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/wealth/cases",
    response_model=CaseQueue,
    operation_id="listWealthCases",
    responses=problem_responses(401, 403, 422),
)
async def list_cases(
    request: Request,
    caller: ScopedReader,
    status: Literal["open", "closed", "all"] = "open",
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> CaseQueue:
    principal = caller.principal
    _no_machines(principal)
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        pred, params = scope.predicate("c.party_id")
        cond = {
            "open": "c.status IN ('open', 'deferred')",
            "closed": "c.status IN ('resolved', 'dismissed', 'no_action', 'withdrawn')",
            "all": "TRUE",
        }[status]
        cases = await _cases(conn, f"{pred} AND {cond}", params, limit)
    return CaseQueue(cases=cases, total=len(cases))


@router.get(
    "/wealth/tracking-health",
    response_model=HealthOut,
    operation_id="getTrackingHealth",
    responses=problem_responses(401, 403, 422),
)
async def tracking_health(request: Request, caller: ScopedReader) -> HealthOut:
    principal = caller.principal
    _no_machines(principal)
    if principal.role not in ("manager", "compliance"):
        raise Problem(403, "Tracking health is for managers and compliance.")
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        pred, params = scope.predicate("c.party_id")
        since = datetime.now(UTC) - timedelta(days=30)
        q = (
            "SELECT"  # noqa: S608 - fixed predicate from the scope
            " count(*) FILTER (WHERE c.status = 'open') AS open_total,"
            " count(*) FILTER (WHERE c.status = 'deferred') AS deferred,"
            " count(*) FILTER (WHERE c.closed_at >= :since AND c.status <> 'withdrawn')"
            "   AS closed,"
            " count(*) FILTER (WHERE c.closed_at >= :since AND c.status = 'no_action')"
            "   AS no_action,"
            " count(*) FILTER (WHERE c.closed_at >= :since AND c.feedback_reason = 'wrong_data')"
            "   AS false_alerts,"
            " count(*) FILTER (WHERE c.closed_at >= :since AND c.status = 'withdrawn')"
            "   AS withdrawn,"
            " percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM c.closed_at -"
            "   c.opened_at) / 3600) FILTER (WHERE c.closed_at >= :since"
            "   AND c.status <> 'withdrawn') AS median_hours"
            f" FROM wealth_review_case c WHERE {pred}"
        )
        agg = (await conn.execute(text(q), {**params, "since": since})).one()
        kinds = (
            await conn.execute(
                text(
                    "SELECT c.kind, count(*) FROM wealth_review_case c"  # noqa: S608 - scope predicate
                    f" WHERE {pred} AND c.status = 'open' GROUP BY c.kind"
                ),
                params,
            )
        ).all()
        reopened = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM wealth_review_event e JOIN wealth_review_case c"  # noqa: S608 - scope predicate
                    " ON c.institution_id = e.institution_id AND c.case_id = e.case_id"
                    f" WHERE {pred} AND e.event = 'reopened' AND e.occurred_at >= :since"
                ),
                {**params, "since": since},
            )
        ).scalar_one()
        today = datetime.now(UTC).date()
        prices = (
            await conn.execute(
                text(
                    "SELECT p.instrument_key, max(p.price_date) AS last,"
                    " max(CASE WHEN s.kind = 'owner_reference' THEN NULL"
                    "     ELSE s.freshness_days END) AS fresh"
                    " FROM price_observation p JOIN research_source s"
                    " ON s.institution_id = p.institution_id AND s.source_key = p.source_key"
                    " WHERE p.system_to IS NULL GROUP BY p.instrument_key"
                )
            )
        ).all()
        quarantined = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM broker_record WHERE outcome = 'quarantined'"
                    " AND ingested_at >= :since"
                ),
                {"since": since},
            )
        ).scalar_one()
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type="user",
            actor_id=principal.subject,
            action="wealth.read",
            outcome="success",
            target_type="tracking_health",
            target_id="all",
            details={"purpose": scope.purpose},
        )
    stale = sum(1 for r in prices if r.fresh is None or (today - r.last).days > r.fresh)
    return HealthOut(
        open_by_kind={k: int(n) for k, n in kinds},
        open_total=agg.open_total,
        deferred=agg.deferred,
        closed_last_30_days=agg.closed,
        no_action_last_30_days=agg.no_action,
        false_alerts_last_30_days=agg.false_alerts,
        reopened_last_30_days=int(reopened),
        withdrawn_by_new_evidence_last_30_days=agg.withdrawn,
        median_hours_to_close=None
        if agg.median_hours is None
        else round(float(agg.median_hours), 1),
        stale_price_instruments=stale,
        instruments_with_prices=len(prices),
        quarantined_deliveries_last_30_days=int(quarantined),
        note="Counts over your scope. Time saved per review is not measured; open-to-close"
        " time is. A closed review with no action is a completed review.",
    )


# ---------------------------------------------------------------- writes


@router.post(
    "/customers/{customer_id}/wealth/coverage",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordBrokerCoverage",
    responses=WRITE_RESPONSES,
)
async def record_coverage(
    customer_id: CustomerId, body: CoverageIn, request: Request, principal: Writer, key: IdemKey
) -> WriteOut:
    _no_advisers(principal)

    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        await _require_consent(conn, party)
        if body.authorised_from > datetime.now(UTC).date():
            raise Problem(400, "authorised_from cannot be in the future.")
        if body.complete_through is not None and body.complete_through < body.authorised_from:
            raise Problem(400, "complete_through cannot be before authorised_from.")
        row = (
            await conn.execute(
                text(
                    "INSERT INTO broker_coverage (institution_id, party_id, provider_key,"
                    " account_ref, ownership_bps, authorised_from, complete_through, synthetic,"
                    " recorded_by) VALUES (:i, :p, :pk, :acc, :own, :f, :c, true,"
                    " CAST(:me AS uuid)) ON CONFLICT DO NOTHING RETURNING coverage_id"
                ),
                {
                    "i": principal.institution_id,
                    "p": party,
                    "pk": body.provider_key,
                    "acc": body.account_ref,
                    "own": body.ownership_bps,
                    "f": body.authorised_from,
                    "c": body.complete_through,
                    "me": principal.subject,
                },
            )
        ).first()
        if row is None:
            raise Problem(409, "This account is already recorded for the customer.")
        return WriteOut(kind="coverage", version_id=row[0], replaced=[], trimmed=0, replayed=False)

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="coverage",
        body=body,
        action=action,
    )


@router.post(
    "/customers/{customer_id}/wealth/coverage/{coverage_id}/end",
    response_model=WriteOut,
    operation_id="endBrokerCoverage",
    responses=WRITE_RESPONSES,
)
async def end_coverage(  # noqa: PLR0917 - FastAPI injects these by name
    customer_id: CustomerId,
    coverage_id: Annotated[int, Path(ge=1)],
    body: CoverageEndIn,
    request: Request,
    principal: Writer,
    key: IdemKey,
) -> WriteOut:
    _no_advisers(principal)

    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        row = (
            await conn.execute(
                text(
                    "UPDATE broker_coverage SET authorised_to = :d, ended_by = CAST(:me AS uuid),"
                    " ended_note = :n WHERE coverage_id = :c AND party_id = :p"
                    " AND authorised_to IS NULL AND authorised_from < :d RETURNING coverage_id"
                ),
                {
                    "d": body.ended_on,
                    "me": principal.subject,
                    "n": body.note,
                    "c": coverage_id,
                    "p": party,
                },
            )
        ).first()
        if row is None:
            raise Problem(409, "No open authorisation to end, or the end date is not after it.")
        return WriteOut(
            kind="coverage_end", version_id=coverage_id, replaced=[], trimmed=0, replayed=False
        )

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="coverage_end",
        body=body,
        action=action,
    )


@router.post(
    "/customers/{customer_id}/wealth/targets",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordPriceTarget",
    responses=WRITE_RESPONSES,
)
async def record_target(
    customer_id: CustomerId, body: TargetIn, request: Request, principal: Writer, key: IdemKey
) -> WriteOut:
    _no_advisers(principal)

    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        await _require_consent(conn, party)
        if body.stated_on > datetime.now(UTC).date():
            raise Problem(400, "stated_on cannot be in the future.")
        inst = (
            await conn.execute(
                text("SELECT currency FROM instrument WHERE instrument_key = :k"),
                {"k": body.instrument_key},
            )
        ).first()
        if inst is None:
            raise Problem(400, "Unknown instrument.")
        row = (
            await conn.execute(
                text(
                    "INSERT INTO customer_price_target (institution_id, party_id, instrument_key,"
                    " direction, target_minor, currency, stated_on, note, recorded_by) VALUES"
                    " (:i, :p, :k, :d, :m, :c, :s, :n, CAST(:me AS uuid))"
                    " ON CONFLICT DO NOTHING RETURNING target_id"
                ),
                {
                    "i": principal.institution_id,
                    "p": party,
                    "k": body.instrument_key,
                    "d": body.direction,
                    "m": body.target_minor,
                    "c": inst[0],
                    "s": body.stated_on,
                    "n": body.note,
                    "me": principal.subject,
                },
            )
        ).first()
        if row is None:
            raise Problem(409, "An active target in this direction exists; withdraw it first.")
        return WriteOut(kind="target", version_id=row[0], replaced=[], trimmed=0, replayed=False)

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="target",
        body=body,
        action=action,
    )


@router.post(
    "/customers/{customer_id}/wealth/targets/{target_id}/withdraw",
    response_model=WriteOut,
    operation_id="withdrawPriceTarget",
    responses=WRITE_RESPONSES,
)
async def withdraw_target(  # noqa: PLR0917 - FastAPI injects these by name
    customer_id: CustomerId,
    target_id: Annotated[int, Path(ge=1)],
    body: EmptyIn,
    request: Request,
    principal: Writer,
    key: IdemKey,
) -> WriteOut:
    _no_advisers(principal)

    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        row = (
            await conn.execute(
                text(
                    "UPDATE customer_price_target SET status = 'withdrawn', withdrawn_at ="
                    " clock_timestamp() WHERE target_id = :t AND party_id = :p"
                    " AND status = 'active' RETURNING target_id"
                ),
                {"t": target_id, "p": party},
            )
        ).first()
        if row is None:
            raise Problem(404, "No active target with that id.")
        return WriteOut(
            kind="target_withdrawn", version_id=target_id, replaced=[], trimmed=0, replayed=False
        )

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="target_withdrawn",
        body=body,
        action=action,
    )


@router.post(
    "/customers/{customer_id}/wealth/tracking/refresh",
    response_model=WriteOut,
    operation_id="refreshWealthTracking",
    responses=WRITE_RESPONSES,
)
async def refresh(
    customer_id: CustomerId, body: EmptyIn, request: Request, principal: Writer, key: IdemKey
) -> WriteOut:
    _no_advisers(principal)

    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        now = resolve_point(None, None)
        counts = await ts.refresh_party(
            conn, principal.institution_id, party, now.valid_at, now.known_at
        )
        return WriteOut(
            kind="tracking_refresh",
            version_id=sum(counts.values()),
            replaced=[],
            trimmed=0,
            replayed=False,
        )

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="tracking_refresh",
        body=body,
        action=action,
    )


@router.post(
    "/customers/{customer_id}/wealth/monthly-reviews",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordMonthlyReview",
    responses=WRITE_RESPONSES,
)
async def monthly_review(
    customer_id: CustomerId, body: MonthIn, request: Request, principal: Writer, key: IdemKey
) -> WriteOut:
    _no_advisers(principal)
    try:
        start, end = t.month_bounds(body.month_start)
    except ValueError:
        raise Problem(400, "month_start must be the first day of a month.") from None
    if end > datetime.now(UTC).date() + timedelta(days=1):
        raise Problem(400, "Only completed months can be reviewed.")

    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        await _require_consent(conn, party)
        currency = await ts.institution_currency(conn)
        now = resolve_point(None, None)
        accs = await ts.accounts(conn, party, now.known_at)
        keys = {x.instrument_key for a in accs for x in a.trades}
        pxs = await ts.prices(conn, keys, end, now.known_at)
        total: dict[str, int] = {}
        partial = False
        notes: list[str] = []
        for a in accs:
            s = t.monthly_summary(
                a.trades, a.income, pxs, start, currency, ownership_bps=a.ownership_bps
            )
            d = s.as_dict()
            for k, val in d.items():
                if k.endswith("_minor"):
                    total[k] = total.get(k, 0) + int(val)
            partial = partial or s.partial
            notes += [n for n in s.notes if n not in notes]
        if not accs:
            notes.append("No authorised broker account: nothing to summarise.")
        summary = {
            **{
                k: total.get(k, 0)
                for k in (
                    "opening_value_minor",
                    "closing_value_minor",
                    "contributions_minor",
                    "withdrawals_minor",
                    "income_minor",
                    "market_change_minor",
                    "realised_minor",
                )
            },
            "partial": partial,
            "notes": notes,
            "month_start": start.isoformat(),
            "currency": currency,
        }
        row = (
            await conn.execute(
                text(
                    "INSERT INTO wealth_monthly_review (institution_id, party_id, month_start,"
                    " currency, summary, inputs_hash, partial, computed_by) VALUES (:i, :p, :m,"
                    " :c, CAST(:s AS jsonb), :h, :pa, CAST(:me AS uuid)) RETURNING review_id"
                ),
                {
                    "i": principal.institution_id,
                    "p": party,
                    "m": start,
                    "c": currency,
                    "s": json.dumps(summary),
                    "h": t.evidence_hash(summary),
                    "pa": partial,
                    "me": principal.subject,
                },
            )
        ).one()
        return WriteOut(
            kind="monthly_review", version_id=row[0], replaced=[], trimmed=0, replayed=False
        )

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="monthly_review",
        body=body,
        action=action,
    )


async def _case_in_scope(conn: AsyncConnection, principal: Principal, case_id: int) -> str:
    scope = await _scope(conn, principal, None)
    pred, params = scope.predicate("c.party_id")
    row = (
        await conn.execute(
            text(
                "SELECT c.status FROM wealth_review_case c"  # noqa: S608 - scope predicate
                f" WHERE c.case_id = :id AND {pred} FOR UPDATE"
            ),
            {**params, "id": case_id},
        )
    ).first()
    if row is None:
        raise Problem(404, "Case not found.")
    return str(row[0])


@router.post(
    "/wealth/cases/{case_id}/close",
    response_model=TrackingCaseOut,
    operation_id="closeWealthCase",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def close_case(
    case_id: CaseId, body: CaseCloseIn, request: Request, principal: Writer
) -> TrackingCaseOut:
    _no_advisers(principal)
    _no_machines(principal)
    if (body.feedback is None) != (body.feedback_reason is None):
        raise Problem(400, "Give feedback and its reason together, or neither.")
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        status = await _case_in_scope(conn, principal, case_id)
        if status in CLOSED:
            raise Problem(409, "This case is already closed.")
        await conn.execute(
            text(
                "UPDATE wealth_review_case SET status = :s, closed_at = clock_timestamp(),"
                " closed_by = CAST(:me AS uuid), outcome_note = :n, deferred_until = NULL,"
                " feedback = :f, feedback_reason = :fr WHERE case_id = :id"
            ),
            {
                "s": body.outcome,
                "me": principal.subject,
                "n": body.note,
                "f": body.feedback,
                "fr": body.feedback_reason,
                "id": case_id,
            },
        )
        await conn.execute(
            text(
                "INSERT INTO wealth_review_event (institution_id, case_id, event, actor_id,"
                " details) VALUES (:i, :c, :e, CAST(:me AS uuid), CAST(:d AS jsonb))"
            ),
            {
                "i": principal.institution_id,
                "c": case_id,
                "e": body.outcome,
                "me": principal.subject,
                "d": json.dumps({"feedback": body.feedback, "reason": body.feedback_reason}),
            },
        )
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type="user",
            actor_id=principal.subject,
            action="wealth.case.closed",
            outcome="success",
            target_type="wealth_case",
            target_id=str(case_id),
            details={"outcome": body.outcome},
        )
        [out] = await _cases(conn, "c.case_id = :id", {"id": case_id}, 1)
    return out


@router.post(
    "/wealth/cases/{case_id}/defer",
    response_model=TrackingCaseOut,
    operation_id="deferWealthCase",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def defer_case(
    case_id: CaseId, body: DeferIn, request: Request, principal: Writer
) -> TrackingCaseOut:
    _no_advisers(principal)
    _no_machines(principal)
    today = datetime.now(UTC).date()
    if not today < body.until <= today + timedelta(days=366):
        raise Problem(400, "Defer to a date after today and within a year.")
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        status = await _case_in_scope(conn, principal, case_id)
        if status in CLOSED:
            raise Problem(409, "This case is already closed.")
        await conn.execute(
            text(
                "UPDATE wealth_review_case SET status = 'deferred', deferred_until = :u,"
                " outcome_note = :n WHERE case_id = :id"
            ),
            {"u": body.until, "n": body.note, "id": case_id},
        )
        await conn.execute(
            text(
                "INSERT INTO wealth_review_event (institution_id, case_id, event, actor_id,"
                " details) VALUES (:i, :c, 'deferred', CAST(:me AS uuid), CAST(:d AS jsonb))"
            ),
            {
                "i": principal.institution_id,
                "c": case_id,
                "me": principal.subject,
                "d": json.dumps({"until": body.until.isoformat()}),
            },
        )
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type="user",
            actor_id=principal.subject,
            action="wealth.case.deferred",
            outcome="success",
            target_type="wealth_case",
            target_id=str(case_id),
            details={"until": body.until.isoformat()},
        )
        [out] = await _cases(conn, "c.case_id = :id", {"id": case_id}, 1)
    return out
