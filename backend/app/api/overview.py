"""Customer 360 overview (Phase 4 S3, CORE-03, handbook §10 and §11 `GET /customers/{id}/overview`).

Everything the customer holds today (valid today, as known now), with totals that reconcile:

- Money stays in minor units with its ISO currency. Totals are per currency; nothing is converted
  or added across currencies (no dated FX source is approved yet).
- An account is counted once, even when the customer holds it jointly, or holds it twice through
  a merged duplicate party. Joint balances are shown in full and flagged as joint: the platform
  does not know each holder's share, so it does not invent one.
- Accounts where the customer is only an authorised signatory are listed but not counted.
- Investments are shown at cost basis; there are no market prices in the platform, so there is
  no market value. Insurance cover is listed, never added to assets.
- Every section says how fresh its source is; stale sources are marked, not hidden.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.customers import CustomerId
from app.auth.scope import CustomerScope, ScopedReader, audit_access, require_party, resolve
from app.core.db import current_version, tenant_transaction
from app.core.problems import problem_responses

router = APIRouter(prefix="/api/v1/customers", tags=["customers"])
STALE_AFTER_DAYS = 45  # same as the insight features' core-banking freshness rule

_PROFILE = f"""
    SELECT p.party_key, p.party_kind, p.display_name, p.status, p.segment, p.customer_since,
           p.synthetic, r.rm_key, r.display_name AS rm_name, r.branch_code
    FROM party p
    LEFT JOIN rm_assignment a ON a.party_id = p.party_id AND {current_version("a")}
    LEFT JOIN relationship_manager r ON r.institution_id = a.institution_id AND r.rm_id = a.rm_id
    WHERE p.party_id = :party
    LIMIT 1
"""  # noqa: S608 - fixed fragments only
# The party and every party merged into it (merged parties are hidden but their holdings count).
_IDS = """
    SELECT array_append(array_agg(m.merged_party_id), CAST(:party AS uuid))
    FROM party_merge m WHERE m.survivor_party_id = :party AND m.system_to IS NULL
"""
_ACCOUNTS = f"""
    SELECT a.account_id, a.account_key, a.account_type, a.product_code, a.currency, a.status,
           a.opened_on,
           (array_agg(h.role ORDER BY CASE h.role WHEN 'primary' THEN 0 WHEN 'joint' THEN 1
                                                   ELSE 2 END))[1] AS role,
           (SELECT count(DISTINCT o.party_id) FROM account_holder o
             WHERE o.account_id = a.account_id AND o.role IN ('primary', 'joint')
               AND {current_version("o")}) AS owners,
           b.as_of, b.ledger_balance_minor, b.currency AS balance_currency,
           d.maturity_date, d.rate_bps
    FROM account_holder h
    JOIN account a ON a.institution_id = h.institution_id AND a.account_id = h.account_id
    LEFT JOIN LATERAL (
        SELECT s.as_of, s.ledger_balance_minor, s.currency FROM account_balance_snapshot s
        WHERE s.account_id = a.account_id AND s.system_to IS NULL AND s.as_of <= current_date
        ORDER BY s.as_of DESC LIMIT 1
    ) b ON TRUE
    LEFT JOIN deposit_terms d ON d.account_id = a.account_id AND {current_version("d")}
    WHERE h.party_id = ANY(:ids) AND {current_version("h")}
      AND (a.closed_on IS NULL OR a.closed_on > current_date)
    GROUP BY a.account_id, b.as_of, b.ledger_balance_minor, b.currency, d.maturity_date,
             d.rate_bps
    ORDER BY a.account_type, a.account_key
"""  # noqa: S608 - fixed fragments only
_LOANS = f"""
    SELECT l.loan_key, l.loan_type, l.product_code, l.status, t.principal_minor, t.currency,
           t.rate_bps, t.tenor_months, t.disbursed_on, t.installment_minor,
           coalesce((SELECT sum(r.principal_minor) FROM loan_repayment r
                     WHERE r.loan_id = l.loan_id AND r.system_to IS NULL
                       AND r.paid_on <= current_date), 0) AS repaid_minor,
           (SELECT max(r.paid_on) FROM loan_repayment r
             WHERE r.loan_id = l.loan_id AND r.system_to IS NULL) AS last_paid_on,
           (SELECT min(s.due_date) FROM loan_schedule_item s
             WHERE s.loan_id = l.loan_id AND s.system_to IS NULL AND s.due_date >= current_date)
               AS next_due
    FROM loan l
    JOIN loan_terms t ON t.loan_id = l.loan_id AND {current_version("t")}
    WHERE l.borrower_party_id = ANY(:ids) AND l.status = 'active'
    ORDER BY l.loan_key
"""  # noqa: S608 - fixed fragments only
_CARDS = """
    SELECT c.card_key, c.card_type, c.product_code, c.last4, c.currency, c.status,
           s.period_end, s.closing_balance_minor, s.minimum_due_minor, s.paid_in_full
    FROM card c
    LEFT JOIN LATERAL (
        SELECT st.period_end, st.closing_balance_minor, st.minimum_due_minor, st.paid_in_full
        FROM card_statement st
        WHERE st.card_id = c.card_id AND st.system_to IS NULL AND st.period_end <= current_date
        ORDER BY st.period_end DESC LIMIT 1
    ) s ON TRUE
    WHERE c.cardholder_party_id = ANY(:ids) AND c.status <> 'closed'
    ORDER BY c.card_key
"""
_WEALTH = f"""
    SELECT w.holding_key, w.instrument_type, w.instrument_ref, w.units, w.cost_basis_minor,
           w.currency, w.valid_from
    FROM wealth_holding w
    WHERE w.investor_party_id = ANY(:ids) AND {current_version("w")}
    ORDER BY w.holding_key
"""  # noqa: S608 - fixed fragments only
_INSURANCE = f"""
    SELECT i.policy_key, i.policy_type, i.sum_assured_minor, i.premium_minor,
           i.premium_frequency, i.currency, i.start_date, i.end_date, i.status
    FROM insurance_policy i
    WHERE i.policyholder_party_id = ANY(:ids) AND {current_version("i")}
    ORDER BY i.policy_key
"""  # noqa: S608 - fixed fragments only
_LAST_INTERACTION = """
    SELECT max(i.occurred_at)::date FROM interaction i
    WHERE i.party_id = ANY(:ids) AND i.system_to IS NULL
"""
_LAST_COMPLAINT = """
    SELECT max(c.opened_at)::date FROM complaint c WHERE c.party_id = ANY(:ids)
"""


class RelationshipManager(BaseModel):
    rm_id: str
    name: str
    branch_code: str


class Profile(BaseModel):
    customer_id: str
    kind: str
    display_name: str
    status: str
    segment: str | None
    customer_since: date | None
    synthetic: bool
    relationship_manager: RelationshipManager | None


class AccountHolding(BaseModel):
    account_id: str
    account_type: str
    product_code: str
    currency: str
    status: str
    opened_on: date
    role: str  # primary, joint or authorized_signatory (the customer's strongest role)
    owners: int  # primary and joint holders
    joint: bool
    counted_in_totals: bool
    balance_minor: int | None
    balance_as_of: date | None
    maturity_date: date | None = None
    rate_bps: int | None = None


class LoanHolding(BaseModel):
    loan_id: str
    loan_type: str
    product_code: str
    currency: str
    principal_minor: int
    repaid_principal_minor: int
    outstanding_principal_minor: int
    rate_bps: int
    tenor_months: int
    disbursed_on: date
    installment_minor: int
    last_paid_on: date | None
    next_due: date | None


class CardHolding(BaseModel):
    card_id: str
    card_type: str
    product_code: str
    last4: str
    currency: str
    status: str
    statement_balance_minor: int | None
    statement_period_end: date | None
    minimum_due_minor: int | None
    paid_in_full: bool | None


class InvestmentHolding(BaseModel):
    holding_id: str
    instrument_type: str
    instrument_ref: str
    units: Decimal
    cost_basis_minor: int
    currency: str
    held_since: date


class InsurancePolicy(BaseModel):
    policy_id: str
    policy_type: str
    sum_assured_minor: int
    premium_minor: int
    premium_frequency: str
    currency: str
    start_date: date
    end_date: date
    status: str


class CurrencyTotals(BaseModel):
    currency: str
    deposits_minor: int  # accounts held as primary or joint, each account once
    deposits_sole_minor: int
    deposits_joint_minor: int
    loans_outstanding_minor: int
    card_balances_minor: int
    investments_cost_minor: int
    insurance_cover_minor: int  # listed for context, never part of assets


class Freshness(BaseModel):
    source: str
    latest: date | None
    stale: bool
    note: str


class Check(BaseModel):
    name: str
    ok: bool
    detail: str


class Overview(BaseModel):
    profile: Profile
    as_of: date
    known_at: datetime
    accounts: list[AccountHolding]
    loans: list[LoanHolding]
    cards: list[CardHolding]
    investments: list[InvestmentHolding]
    insurance: list[InsurancePolicy]
    totals: list[CurrencyTotals]
    freshness: list[Freshness]
    checks: list[Check]
    notes: list[str]


NOTES = [
    "Totals are per currency; nothing is converted or added across currencies.",
    "Joint accounts are shown at their full balance and counted once; holders' shares are "
    "not known.",
    "Accounts held only as authorised signatory are listed but not counted.",
    "Investments are at cost basis: no market prices are available, so no market value is shown.",
    "Insurance cover is context, not an asset.",
]


async def _rows(conn: AsyncConnection, sql: str, **params: Any) -> list[Any]:
    return list((await conn.execute(text(sql), params)).all())


@router.get(
    "/{customer_id}/overview",
    response_model=Overview,
    operation_id="getCustomerOverview",
    responses=problem_responses(401, 403, 404, 422),
)
async def customer_overview(
    customer_id: CustomerId, request: Request, caller: ScopedReader
) -> Overview:
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, caller.purpose)
        return await load_overview(conn, scope, customer_id)


async def load_overview(
    conn: AsyncConnection, scope: CustomerScope, customer_id: str, *, view: str = "overview"
) -> Overview:
    """The Customer 360 for one customer in scope (404 otherwise), audited as `view`. Shared by
    the page and the typed tools, so both apply the same scope and the same calculations."""
    party = await require_party(conn, scope, customer_id)
    await audit_access(conn, scope, customer_id=customer_id, view=view)
    today, known = (await conn.execute(text("SELECT current_date, clock_timestamp()"))).one()
    prof = (await conn.execute(text(_PROFILE), {"party": party})).one()
    ids = (await conn.execute(text(_IDS), {"party": party})).scalar_one()
    accounts = await _rows(conn, _ACCOUNTS, ids=ids)
    loans = await _rows(conn, _LOANS, ids=ids)
    cards = await _rows(conn, _CARDS, ids=ids)
    wealth = await _rows(conn, _WEALTH, ids=ids)
    insurance = await _rows(conn, _INSURANCE, ids=ids)
    last_interaction = (await conn.execute(text(_LAST_INTERACTION), {"ids": ids})).scalar()
    last_complaint = (await conn.execute(text(_LAST_COMPLAINT), {"ids": ids})).scalar()
    return _build(
        prof,
        today,
        known.astimezone(UTC),
        accounts,
        loans,
        cards,
        wealth,
        insurance,
        last_interaction,
        last_complaint,
    )


def _build(  # noqa: PLR0917 - one argument per section
    prof: Any,
    today: date,
    known: datetime,
    accounts: list[Any],
    loans: list[Any],
    cards: list[Any],
    wealth: list[Any],
    insurance: list[Any],
    last_interaction: date | None,
    last_complaint: date | None,
) -> Overview:
    acc = [
        AccountHolding(
            account_id=a.account_key,
            account_type=a.account_type,
            product_code=a.product_code,
            currency=a.currency,
            status=a.status,
            opened_on=a.opened_on,
            role=a.role,
            owners=a.owners,
            joint=a.owners > 1,
            counted_in_totals=a.role in ("primary", "joint"),
            # A snapshot in another currency is a data issue: never added, shown as unknown.
            balance_minor=a.ledger_balance_minor if a.balance_currency == a.currency else None,
            balance_as_of=a.as_of,
            maturity_date=a.maturity_date,
            rate_bps=a.rate_bps,
        )
        for a in accounts
    ]
    ln = [
        LoanHolding(
            loan_id=x.loan_key,
            loan_type=x.loan_type,
            product_code=x.product_code,
            currency=x.currency,
            principal_minor=x.principal_minor,
            repaid_principal_minor=int(x.repaid_minor),
            outstanding_principal_minor=max(x.principal_minor - int(x.repaid_minor), 0),
            rate_bps=x.rate_bps,
            tenor_months=x.tenor_months,
            disbursed_on=x.disbursed_on,
            installment_minor=x.installment_minor,
            last_paid_on=x.last_paid_on,
            next_due=x.next_due,
        )
        for x in loans
    ]
    cd = [
        CardHolding(
            card_id=c.card_key,
            card_type=c.card_type,
            product_code=c.product_code,
            last4=c.last4,
            currency=c.currency,
            status=c.status,
            statement_balance_minor=c.closing_balance_minor,
            statement_period_end=c.period_end,
            minimum_due_minor=c.minimum_due_minor,
            paid_in_full=c.paid_in_full,
        )
        for c in cards
    ]
    inv = [
        InvestmentHolding(
            holding_id=w.holding_key,
            instrument_type=w.instrument_type,
            instrument_ref=w.instrument_ref,
            units=w.units,
            cost_basis_minor=w.cost_basis_minor,
            currency=w.currency,
            held_since=w.valid_from,
        )
        for w in wealth
    ]
    ins = [
        InsurancePolicy(
            policy_id=i.policy_key,
            policy_type=i.policy_type,
            sum_assured_minor=i.sum_assured_minor,
            premium_minor=i.premium_minor,
            premium_frequency=i.premium_frequency,
            currency=i.currency,
            start_date=i.start_date,
            end_date=i.end_date,
            status=i.status,
        )
        for i in insurance
    ]
    mismatched = [a.account_key for a in accounts if a.balance_currency not in (None, a.currency)]
    totals, checks = _totals(acc, ln, cd, inv, ins, mismatched=mismatched)
    rm = (
        RelationshipManager(rm_id=prof.rm_key, name=prof.rm_name, branch_code=prof.branch_code)
        if prof.rm_key
        else None
    )
    return Overview(
        profile=Profile(
            customer_id=prof.party_key,
            kind=prof.party_kind,
            display_name=prof.display_name,
            status=prof.status,
            segment=prof.segment,
            customer_since=prof.customer_since,
            synthetic=prof.synthetic,
            relationship_manager=rm,
        ),
        as_of=today,
        known_at=known,
        accounts=acc,
        loans=ln,
        cards=cd,
        investments=inv,
        insurance=ins,
        totals=totals,
        freshness=_freshness(today, acc, cd, last_interaction, last_complaint),
        checks=checks,
        notes=NOTES,
    )


def _totals(
    acc: list[AccountHolding],
    ln: list[LoanHolding],
    cd: list[CardHolding],
    inv: list[InvestmentHolding],
    ins: list[InsurancePolicy],
    *,
    mismatched: list[str],
) -> tuple[list[CurrencyTotals], list[Check]]:
    t: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for a in acc:
        if a.counted_in_totals and a.balance_minor is not None:
            t[a.currency]["deposits"] += a.balance_minor
            t[a.currency]["joint" if a.joint else "sole"] += a.balance_minor
    for x in ln:
        t[x.currency]["loans"] += x.outstanding_principal_minor
    for c in cd:
        if c.statement_balance_minor is not None:
            t[c.currency]["cards"] += c.statement_balance_minor
    for w in inv:
        t[w.currency]["investments"] += w.cost_basis_minor
    for i in ins:
        if i.status == "in_force":
            t[i.currency]["cover"] += i.sum_assured_minor
    totals = [
        CurrencyTotals(
            currency=cur,
            deposits_minor=v["deposits"],
            deposits_sole_minor=v["sole"],
            deposits_joint_minor=v["joint"],
            loans_outstanding_minor=v["loans"],
            card_balances_minor=v["cards"],
            investments_cost_minor=v["investments"],
            insurance_cover_minor=v["cover"],
        )
        for cur, v in sorted(t.items())
    ]
    ids = [a.account_id for a in acc]
    counted = [a for a in acc if a.counted_in_totals and a.balance_minor is not None]
    checks = [
        Check(
            name="each_account_once",
            ok=len(ids) == len(set(ids)),
            detail=f"{len(ids)} accounts listed, {len(set(ids))} distinct",
        ),
        Check(
            name="sole_plus_joint_equals_deposits",
            ok=all(
                x.deposits_sole_minor + x.deposits_joint_minor == x.deposits_minor for x in totals
            ),
            detail="per currency",
        ),
        Check(
            name="listed_balances_equal_totals",
            ok=all(
                sum(a.balance_minor or 0 for a in counted if a.currency == x.currency)
                == x.deposits_minor
                for x in totals
            ),
            detail=f"{len(counted)} counted accounts",
        ),
        Check(
            name="no_cross_currency_sum",
            ok=not mismatched,
            detail=f"{len(totals)} currencies kept apart"
            + (
                f"; balance in another currency ignored for {', '.join(mismatched)}"
                if mismatched
                else ""
            ),
        ),
        Check(
            name="balances_known",
            ok=all(a.balance_minor is not None for a in acc if a.counted_in_totals),
            detail="accounts without a balance snapshot are listed with an unknown balance",
        ),
    ]
    return totals, checks


def _freshness(
    today: date,
    acc: list[AccountHolding],
    cd: list[CardHolding],
    last_interaction: date | None,
    last_complaint: date | None,
) -> list[Freshness]:
    def entry(source: str, latest: date | None, rule: bool, note: str) -> Freshness:
        stale = rule and (latest is None or (today - latest).days > STALE_AFTER_DAYS)
        return Freshness(source=source, latest=latest, stale=stale, note=note)

    balances = max((a.balance_as_of for a in acc if a.balance_as_of), default=None)
    statements = max((c.statement_period_end for c in cd if c.statement_period_end), default=None)
    return [
        entry(
            "core_banking",
            balances,
            bool(acc),
            f"latest balance snapshot; stale after {STALE_AFTER_DAYS} days",
        ),
        entry(
            "cards",
            statements,
            bool(cd),
            f"latest card statement; stale after {STALE_AFTER_DAYS} days",
        ),
        entry("crm", last_interaction, False, "latest interaction (event feed, no heartbeat)"),
        entry("complaints", last_complaint, False, "latest complaint (event feed, no heartbeat)"),
    ]
