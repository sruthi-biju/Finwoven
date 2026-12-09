"""Point-in-time features for the core intelligence engines (Phase 3 S2, handbook §5 and §8).

Everything is read "as valid on V, as known at K" (app.core.temporal.AsOf), in the caller's
RLS scope, for one party. Each feature carries its value or `unknown`, its observation window and
the records it came from, so every later flag or candidate can show its evidence. Missing data is
`unknown`, never zero or false (handbook §8). Stale inputs are marked `stale` and the engines do
not use them.

Not read, ever: gender, age, date of birth, names, education, occupation (project rules). Party
`segment` is not read either: no engine ranks or blocks by segment.

Known limits (documented, not hidden):
- account.closed_on, card.status and loan.status are current snapshots in the canonical model
  (their history lives elsewhere or not at all). A closure the platform learnt after K can
  therefore show up in a historical cutoff; time-based facts (balances, transactions,
  repayments, consent, profile facts, holdings) are fully bitemporal.
- Freshness is assessed for core-banking balances (latest snapshot date before V). Other
  sources (CRM, complaints) are event feeds without a heartbeat; they are not marked stale.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.temporal import AsOf, as_of

Status = Literal["known", "unknown", "stale"]


@dataclass(frozen=True)
class Feature:
    name: str
    status: Status
    value: Any = None  # None when unknown or stale
    window: tuple[date, date] | None = None  # half-open [start, end)
    sources: tuple[str, ...] = ()  # evidence references "table:key"
    note: str | None = None

    @property
    def known(self) -> bool:
        return self.status == "known"


@dataclass(frozen=True)
class FeatureParams:
    """Windows the engines need, taken from the approved rule sets (app.intelligence.rules)."""

    activity_window_days: int = 90
    min_prior_transactions: int = 10
    complaint_lookback_days: int = 180
    closure_lookback_days: int = 180
    interest_lookback_days: int = 180
    maturity_window_days: int = 30
    salary_lookback_days: int = 180
    stress_lookback_days: int = 90
    arrears_grace_days: int = 5
    stale_after_days: int = 45


@dataclass(frozen=True)
class FeatureSet:
    party_id: uuid.UUID
    as_of: AsOf
    params: FeatureParams
    features: dict[str, Feature] = field(default_factory=dict)

    def __getitem__(self, name: str) -> Feature:
        return self.features[name]

    def as_json(self) -> dict[str, Any]:
        return {
            name: {
                "status": f.status,
                "value": jsonable(f.value),
                "window": [f.window[0].isoformat(), f.window[1].isoformat()] if f.window else None,
                "sources": list(f.sources),
                "note": f.note,
            }
            for name, f in sorted(self.features.items())
        }


def jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        items = [jsonable(v) for v in value]
        return sorted(items, key=str) if isinstance(value, set | frozenset) else items
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    return value


# --------------------------------------------------------------------------- SQL (fixed text)
# Visible at system time K for rows that only carry a system interval.
_SYS = "{a}.system_from <= :known_at AND ({a}.system_to IS NULL OR {a}.system_to > :known_at)"

_HELD_ACCOUNTS = f"""
    SELECT a.account_id, a.account_key, a.account_type, a.currency
    FROM account_holder h
    JOIN account a ON a.institution_id = h.institution_id AND a.account_id = h.account_id
    WHERE h.party_id = :party AND h.role IN ('primary', 'joint') AND {as_of("h")}
      AND a.opened_on <= :valid_at AND a.ingested_at <= :known_at
      AND (a.closed_on IS NULL OR a.closed_on > :valid_at)
"""  # noqa: S608 - fixed fragments only
_CLOSED_ACCOUNTS = """
    SELECT DISTINCT a.account_key, a.account_type, a.closed_on
    FROM account_holder h
    JOIN account a ON a.institution_id = h.institution_id AND a.account_id = h.account_id
    WHERE h.party_id = :party AND h.role IN ('primary', 'joint')
      AND h.system_from <= :known_at AND (h.system_to IS NULL OR h.system_to > :known_at)
      AND a.ingested_at <= :known_at
      AND a.closed_on >= :since AND a.closed_on <= :valid_at
"""
_LOANS = f"""
    SELECT l.loan_id, l.loan_key, l.loan_type, l.product_code
    FROM loan l
    WHERE l.borrower_party_id = :party AND l.first_known_at <= :known_at
      AND l.status <> 'written_off'
      AND EXISTS (SELECT 1 FROM loan_schedule_item s
                  WHERE s.institution_id = l.institution_id AND s.loan_id = l.loan_id
                    AND s.due_date >= :valid_at AND {_SYS.format(a="s")})
"""  # noqa: S608 - fixed fragments only
_REMAINING = f"""
    SELECT count(*) FROM loan_schedule_item s
    WHERE s.loan_id = :loan AND s.due_date >= :valid_at AND {_SYS.format(a="s")}
      AND NOT EXISTS (SELECT 1 FROM loan_repayment r
                      WHERE r.institution_id = s.institution_id AND r.loan_id = s.loan_id
                        AND r.installment_no = s.installment_no AND r.paid_on <= :valid_at
                        AND {_SYS.format(a="r")})
"""  # noqa: S608 - fixed fragments only
_MISSED = f"""
    SELECT l.loan_key, s.installment_no, s.due_date
    FROM loan_schedule_item s
    JOIN loan l ON l.institution_id = s.institution_id AND l.loan_id = s.loan_id
    WHERE l.borrower_party_id = :party AND l.first_known_at <= :known_at
      AND {_SYS.format(a="s")}
      AND s.due_date >= :since AND s.due_date + :grace <= :valid_at
      AND NOT EXISTS (SELECT 1 FROM loan_repayment r
                      WHERE r.institution_id = s.institution_id AND r.loan_id = s.loan_id
                        AND r.installment_no = s.installment_no
                        AND r.paid_on <= s.due_date + :grace AND {_SYS.format(a="r")})
    ORDER BY s.due_date
"""  # noqa: S608 - fixed fragments only
_CARDS = """
    SELECT card_key, card_type FROM card
    WHERE cardholder_party_id = :party AND issued_on <= :valid_at
      AND first_known_at <= :known_at AND status <> 'closed'
"""
_WEALTH = f"""
    SELECT holding_key, instrument_type FROM wealth_holding w
    WHERE w.investor_party_id = :party AND w.units > 0 AND {as_of("w")}
"""  # noqa: S608 - fixed fragments only
_INSURANCE = f"""
    SELECT policy_key, policy_type FROM insurance_policy i
    WHERE i.policyholder_party_id = :party AND i.status = 'in_force' AND {as_of("i")}
"""  # noqa: S608 - fixed fragments only
_MATURING = f"""
    SELECT a.account_key, d.maturity_date, d.principal_minor, d.currency
    FROM deposit_terms d
    JOIN account a ON a.institution_id = d.institution_id AND a.account_id = d.account_id
    WHERE d.account_id = ANY(:accounts) AND {as_of("d")}
      AND d.maturity_date >= :valid_at AND d.maturity_date < :until
    ORDER BY d.maturity_date
"""  # noqa: S608 - fixed fragments only
_TXN_COUNT = f"""
    SELECT count(*) FROM txn t
    WHERE t.account_id = ANY(:accounts) AND {_SYS.format(a="t")}
      AND t.value_date >= :start AND t.value_date < :end
      AND t.category NOT IN ('interest', 'fee') AND t.reverses_txn_key IS NULL
"""  # noqa: S608 - fixed fragments only
_BALANCE_AT = f"""
    SELECT DISTINCT ON (b.account_id) b.account_id, b.as_of, b.ledger_balance_minor, b.currency
    FROM account_balance_snapshot b
    WHERE b.account_id = ANY(:accounts) AND {_SYS.format(a="b")} AND b.as_of <= :day
    ORDER BY b.account_id, b.as_of DESC, b.system_from DESC
"""  # noqa: S608 - fixed fragments only
_COMPLAINTS = f"""
    SELECT c.complaint_key, c.severity, c.category, c.opened_at::date AS opened_on,
           (SELECT e.status FROM complaint_status_event e
            WHERE e.institution_id = c.institution_id AND e.complaint_id = c.complaint_id
              AND {_SYS.format(a="e")} AND e.status_at::date <= :valid_at
            ORDER BY e.status_at DESC, e.status_pk DESC LIMIT 1) AS status,
           EXISTS (SELECT 1 FROM complaint_status_event e
                   WHERE e.institution_id = c.institution_id AND e.complaint_id = c.complaint_id
                     AND {_SYS.format(a="e")} AND e.status_at::date <= :valid_at
                     AND e.status = 'escalated') AS escalated
    FROM complaint c
    WHERE c.party_id = :party AND c.first_known_at <= :known_at
      AND c.opened_at::date <= :valid_at
    ORDER BY c.opened_at
"""  # noqa: S608 - fixed fragments only
_OPPORTUNITIES = f"""
    SELECT o.opportunity_key, o.product_code, p.product_family, o.stage,
           o.opened_at::date AS opened_on, o.closed_at::date AS closed_on
    FROM crm_opportunity o
    JOIN product_offering p ON p.institution_id = o.institution_id
                           AND p.product_code = o.product_code
    WHERE o.party_id = :party AND {_SYS.format(a="o")}
      AND o.opened_at::date <= :valid_at AND o.opened_at::date >= :since
"""  # noqa: S608 - fixed fragments only
_INTERACTIONS = f"""
    SELECT i.interaction_key, i.topic, i.outcome, i.occurred_at::date AS day
    FROM interaction i
    WHERE i.party_id = :party AND {_SYS.format(a="i")}
      AND i.occurred_at::date <= :valid_at AND i.occurred_at::date >= :since
      AND (i.topic = 'product_enquiry' OR i.outcome = 'interested')
    ORDER BY i.occurred_at
"""  # noqa: S608 - fixed fragments only
_SALARY = """
    SELECT f.fact_key, f.amount_minor, f.currency, f.valid_from, f.valid_to
    FROM financial_profile_fact f
    WHERE f.party_id = :party AND f.fact_type = 'monthly_salary_credit'
      AND f.verification_status = 'verified'
      AND f.system_from <= :known_at AND (f.system_to IS NULL OR f.system_to > :known_at)
      AND f.valid_from <= :valid_at
    ORDER BY f.valid_from DESC
    LIMIT 2
"""
_CONSENT = f"""
    SELECT m.consent_key, m.channel, m.status FROM marketing_consent m
    WHERE m.party_id = :party AND m.purpose = 'product_marketing' AND {as_of("m")}
"""  # noqa: S608 - fixed fragments only

CONTACT_CHANNELS = ("email", "phone", "sms", "app")


@dataclass
class _Ctx:
    conn: AsyncConnection
    base: dict[str, Any]
    params: FeatureParams
    v: date
    f: dict[str, Feature]
    accounts: list[Any] = field(default_factory=list)
    loans: list[Any] = field(default_factory=list)
    latest_balances: list[Any] = field(default_factory=list)
    core_ok: bool = False

    async def rows(self, sql: str, **extra: Any) -> list[Any]:
        return list((await self.conn.execute(text(sql), {**self.base, **extra})).all())

    @property
    def account_ids(self) -> list[uuid.UUID]:
        return [r.account_id for r in self.accounts]


async def compute_features(
    conn: AsyncConnection, party_id: uuid.UUID, point: AsOf, params: FeatureParams
) -> FeatureSet:
    fs = FeatureSet(party_id, point, params)
    ctx = _Ctx(conn, {"party": party_id, **point.params()}, params, point.valid_at, fs.features)
    for step in (
        _holdings,
        _maturing,
        _freshness,
        _activity,
        _balances,
        _closures,
        _complaints,
        _loans,
        _interest,
        _salary,
        _consent,
    ):
        await step(ctx)
    return fs


async def _holdings(ctx: _Ctx) -> None:
    ctx.accounts = await ctx.rows(_HELD_ACCOUNTS)
    ctx.loans = await ctx.rows(_LOANS)
    cards = [c for c in await ctx.rows(_CARDS) if c.card_type == "credit"]
    wealth = await ctx.rows(_WEALTH)
    insurance = await ctx.rows(_INSURANCE)
    families: set[str] = {r.account_type for r in ctx.accounts}
    for name, present in (
        ("loan", ctx.loans),
        ("card", cards),
        ("wealth", wealth),
        ("insurance", insurance),
    ):
        if present:
            families.add(name)
    ctx.f["held_families"] = Feature(
        "held_families",
        "known",
        frozenset(families),
        sources=tuple(
            [f"account:{r.account_key}" for r in ctx.accounts]
            + [f"loan:{r.loan_key}" for r in ctx.loans]
            + [f"card:{r.card_key}" for r in cards]
            + [f"wealth_holding:{r.holding_key}" for r in wealth]
            + [f"insurance_policy:{r.policy_key}" for r in insurance]
        ),
    )


async def _maturing(ctx: _Ctx) -> None:
    until = ctx.v + timedelta(days=ctx.params.maturity_window_days)
    rows = await ctx.rows(_MATURING, accounts=ctx.account_ids, until=until) if ctx.accounts else []
    ctx.f["maturing_deposits"] = Feature(
        "maturing_deposits",
        "known",
        [
            {
                "account": r.account_key,
                "maturity_date": r.maturity_date,
                "principal_minor": r.principal_minor,
                "currency": r.currency,
            }
            for r in rows
        ],
        window=(ctx.v, until),
        sources=tuple(f"deposit_terms:{r.account_key}" for r in rows),
    )


async def _freshness(ctx: _Ctx) -> None:
    if ctx.accounts:
        ctx.latest_balances = await ctx.rows(_BALANCE_AT, accounts=ctx.account_ids, day=ctx.v)
    newest = max((r.as_of for r in ctx.latest_balances), default=None)
    if newest is None:
        ctx.f["core_banking_freshness"] = Feature(
            "core_banking_freshness", "unknown", note="no balance snapshot before the cutoff"
        )
        return
    ctx.core_ok = (ctx.v - newest).days <= ctx.params.stale_after_days
    ctx.f["core_banking_freshness"] = Feature(
        "core_banking_freshness",
        "known" if ctx.core_ok else "stale",
        newest,
        note=f"latest balance snapshot {newest.isoformat()}; stale after "
        f"{ctx.params.stale_after_days} days",
    )


def _core_unavailable(ctx: _Ctx, name: str) -> bool:
    if not ctx.accounts:
        ctx.f[name] = Feature(name, "unknown", note="no deposit account held")
        return True
    if not ctx.core_ok:
        ctx.f[name] = Feature(name, "stale", note="core-banking data is stale or missing")
        return True
    return False


async def _activity(ctx: _Ctx) -> None:
    if _core_unavailable(ctx, "activity"):
        return
    w = timedelta(days=ctx.params.activity_window_days)
    v, ids = ctx.v, ctx.account_ids
    recent = (await ctx.rows(_TXN_COUNT, accounts=ids, start=v - w, end=v))[0][0]
    prior = (await ctx.rows(_TXN_COUNT, accounts=ids, start=v - 2 * w, end=v - w))[0][0]
    refs = tuple(f"account:{r.account_key}" for r in ctx.accounts)
    if prior < ctx.params.min_prior_transactions:
        ctx.f["activity"] = Feature(
            "activity",
            "unknown",
            window=(v - 2 * w, v),
            sources=refs,
            note=f"only {prior} transactions in the earlier window; too little history",
        )
        return
    ctx.f["activity"] = Feature(
        "activity",
        "known",
        {"recent": recent, "prior": prior},
        window=(v - 2 * w, v),
        sources=refs,
    )


async def _balances(ctx: _Ctx) -> None:
    if _core_unavailable(ctx, "balances"):
        return
    start = ctx.v - timedelta(days=ctx.params.activity_window_days)
    start_by = {
        r.account_id: r for r in await ctx.rows(_BALANCE_AT, accounts=ctx.account_ids, day=start)
    }
    end_by = {r.account_id: r for r in ctx.latest_balances}
    per_currency: dict[str, dict[str, int]] = {}
    missing: list[str] = []
    for acct in ctx.accounts:
        s, e = start_by.get(acct.account_id), end_by.get(acct.account_id)
        if s is None or e is None:
            missing.append(acct.account_key)
            continue
        cur = per_currency.setdefault(acct.currency, {"start_minor": 0, "end_minor": 0})
        cur["start_minor"] += s.ledger_balance_minor
        cur["end_minor"] += e.ledger_balance_minor
    ctx.f["balances"] = Feature(
        "balances",
        "known" if per_currency else "unknown",
        per_currency or None,
        window=(start, ctx.v),
        sources=tuple(f"account:{r.account_key}" for r in ctx.accounts),
        note=f"no snapshot at window start for {', '.join(sorted(missing))}" if missing else None,
    )


async def _closures(ctx: _Ctx) -> None:
    since = ctx.v - timedelta(days=ctx.params.closure_lookback_days)
    rows = await ctx.rows(_CLOSED_ACCOUNTS, since=since)
    ctx.f["closed_accounts"] = Feature(
        "closed_accounts",
        "known",
        [
            {"account": r.account_key, "type": r.account_type, "closed_on": r.closed_on}
            for r in rows
        ],
        window=(since, ctx.v + timedelta(days=1)),
        sources=tuple(f"account:{r.account_key}" for r in rows),
    )


async def _complaints(ctx: _Ctx) -> None:
    since = ctx.v - timedelta(days=ctx.params.complaint_lookback_days)
    complaints = []
    for r in await ctx.rows(_COMPLAINTS):
        unresolved = r.status not in ("resolved", "rejected")
        if r.opened_on < since and not unresolved:
            continue
        complaints.append(
            {
                "complaint": r.complaint_key,
                "severity": r.severity,
                "category": r.category,
                "opened_on": r.opened_on,
                "status": r.status or "unknown",
                "unresolved": unresolved,
                "serious": unresolved and (r.severity == "high" or bool(r.escalated)),
            }
        )
    ctx.f["complaints"] = Feature(
        "complaints",
        "known",
        complaints,
        window=(since, ctx.v + timedelta(days=1)),
        sources=tuple(f"complaint:{c['complaint']}" for c in complaints),
    )


async def _loans(ctx: _Ctx) -> None:
    since = ctx.v - timedelta(days=ctx.params.stress_lookback_days)
    grace = ctx.params.arrears_grace_days
    missed = await ctx.rows(_MISSED, since=since, grace=grace)
    ctx.f["missed_repayments"] = Feature(
        "missed_repayments",
        "known",
        [
            {"loan": r.loan_key, "installment_no": r.installment_no, "due_date": r.due_date}
            for r in missed
        ],
        window=(since, ctx.v),
        sources=tuple(sorted({f"loan:{r.loan_key}" for r in missed})),
        note=f"not paid within {grace} days of the due date",
    )
    remaining = []
    for loan in ctx.loans:
        n = (await ctx.rows(_REMAINING, loan=loan.loan_id))[0][0]
        remaining.append({"loan": loan.loan_key, "loan_type": loan.loan_type, "remaining": n})
    ctx.f["loan_remaining_instalments"] = Feature(
        "loan_remaining_instalments",
        "known",
        remaining,
        sources=tuple(f"loan:{r['loan']}" for r in remaining),
    )


async def _interest(ctx: _Ctx) -> None:
    since = ctx.v - timedelta(days=ctx.params.interest_lookback_days)
    opps = [
        {
            "opportunity": r.opportunity_key,
            "product_code": r.product_code,
            "family": r.product_family,
            "opened_on": r.opened_on,
        }
        for r in await ctx.rows(_OPPORTUNITIES, since=since)
        if r.closed_on is None or r.closed_on > ctx.v
    ]
    interactions = await ctx.rows(_INTERACTIONS, since=since)
    ctx.f["crm_interest"] = Feature(
        "crm_interest",
        "known",
        {
            "open_opportunities": opps,
            "interest_interactions": [
                {
                    "interaction": r.interaction_key,
                    "topic": r.topic,
                    "outcome": r.outcome,
                    "day": r.day,
                }
                for r in interactions
            ],
        },
        window=(since, ctx.v + timedelta(days=1)),
        sources=tuple(
            [f"crm_opportunity:{o['opportunity']}" for o in opps]
            + [f"interaction:{r.interaction_key}" for r in interactions]
        ),
    )


async def _salary(ctx: _Ctx) -> None:
    sal = await ctx.rows(_SALARY)
    v = ctx.v
    current = sal[0] if sal and (sal[0].valid_to is None or sal[0].valid_to > v) else None
    previous = sal[1] if current is not None and len(sal) > 1 else None
    since = v - timedelta(days=ctx.params.salary_lookback_days)
    window = (since, v + timedelta(days=1))
    if current is None:
        ctx.f["salary_change"] = Feature("salary_change", "unknown", note="no verified salary")
        return
    if previous is None or current.valid_from < since or previous.currency != current.currency:
        ctx.f["salary_change"] = Feature(
            "salary_change",
            "known",
            None,
            window=window,
            sources=(f"financial_profile_fact:{current.fact_key}",),
            note="no verified change in the window",
        )
        return
    ctx.f["salary_change"] = Feature(
        "salary_change",
        "known",
        {
            "previous_minor": previous.amount_minor,
            "current_minor": current.amount_minor,
            "currency": current.currency,
            "changed_on": current.valid_from,
        },
        window=window,
        sources=(
            f"financial_profile_fact:{previous.fact_key}",
            f"financial_profile_fact:{current.fact_key}",
        ),
    )


async def _consent(ctx: _Ctx) -> None:
    rows = await ctx.rows(_CONSENT)
    if not rows:
        ctx.f["marketing_consent"] = Feature(
            "marketing_consent", "unknown", note="no consent record: marketing not permitted"
        )
        return
    by_channel = {r.channel: r.status for r in rows}
    do_not_contact = by_channel.get("all") == "withdrawn"
    ctx.f["marketing_consent"] = Feature(
        "marketing_consent",
        "known",
        {
            "do_not_contact": do_not_contact,
            "permitted_channels": []
            if do_not_contact
            else [ch for ch in CONTACT_CHANNELS if by_channel.get(ch) == "granted"],
        },
        sources=tuple(f"marketing_consent:{r.consent_key}" for r in rows),
    )
