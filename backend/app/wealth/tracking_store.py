"""Loads a customer's investment record and keeps their review cases in step (wealth tracking,
proposed WEALTH-08..11, ADR-074..077). Fixed SQL only; no input reaches SQL text.

`build()` assembles the dated portfolio, income history, watchlist, open questions and case
specs at a point (business date `as_of`, knowledge time `known_at`); `sync_cases()` turns specs
into cases:
- same issue (dedup key) and same evidence as an open or deferred case: nothing new;
- same issue with changed evidence: the open case's evidence is updated in place (one case per
  issue, guide p2 step 06);
- a deferred case whose date has passed is reopened;
- a closed case is reopened as a new case only when its evidence changed (new evidence or a
  scheduled review), never just because the same facts were seen again;
- an open case whose issue no longer holds (for example a late sale was loaded) is withdrawn,
  with the evidence kept for audit (guide p3 "On correction").
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.wealth import tracking as t

KNOWN = "{a}.system_from <= :known_at AND ({a}.system_to IS NULL OR {a}.system_to > :known_at)"
RESEARCH_LOOKBACK_DAYS = 90
CASHFLOW_MONTHS = 3
BANK_CREDIT_CATEGORIES = ("investment", "transfer", "other")


def _known(alias: str) -> str:
    if not alias.isidentifier():
        raise ValueError("alias must be an identifier")
    return KNOWN.format(a=alias)


@dataclass
class Account:
    coverage_id: int
    provider_key: str
    account_ref: str
    ownership_bps: int
    authorised_from: date
    authorised_to: date | None
    complete_through: date | None
    synthetic: bool
    trades: list[t.Trade] = field(default_factory=list)
    income: list[t.Income] = field(default_factory=list)
    statements: list[t.Statement] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.provider_key}:{self.account_ref}"

    def active(self, day: date) -> bool:
        return self.authorised_from <= day and (
            self.authorised_to is None or self.authorised_to > day
        )


@dataclass(frozen=True)
class InstrumentInfo:
    key: str
    name: str
    family: str
    issuer_key: str | None
    currency: str
    synthetic: bool
    sector_key: str | None
    fund_sectors: dict[str, int] | None
    fund_issuers: dict[str, int] | None
    exposure_as_of: date | None


async def accounts(conn: AsyncConnection, party: str, known_at: datetime) -> list[Account]:
    rows = (
        await conn.execute(
            text(
                "SELECT coverage_id, provider_key, account_ref, ownership_bps, authorised_from,"
                " authorised_to, complete_through, synthetic FROM broker_coverage"
                " WHERE party_id = :p AND recorded_at <= :known_at ORDER BY coverage_id"
            ),
            {"p": party, "known_at": known_at},
        )
    ).all()
    out = [Account(*r) for r in rows]
    for a in out:
        params = {"pk": a.provider_key, "acc": a.account_ref, "known_at": known_at}
        for r in (
            await conn.execute(
                text(
                    "SELECT trade_key, instrument_key, side, trade_date, quantity, net_minor,"  # noqa: S608 - fixed predicate
                    f" currency FROM broker_trade b WHERE provider_key = :pk AND account_ref = :acc"
                    f" AND status = 'booked' AND {_known('b')}"
                ),
                params,
            )
        ).all():
            a.trades.append(t.Trade(r[0], r[1], r[2], r[3], Decimal(r[4]), int(r[5]), r[6]))
        for r in (
            await conn.execute(
                text(
                    "SELECT income_key, instrument_key, pay_date, net_minor, currency"  # noqa: S608 - fixed predicate
                    " FROM broker_income b WHERE provider_key = :pk AND account_ref = :acc"
                    f" AND status = 'paid' AND {_known('b')}"
                ),
                params,
            )
        ).all():
            a.income.append(t.Income(r[0], r[1], r[2], int(r[3]), r[4]))
        for r in (
            await conn.execute(
                text(
                    "SELECT instrument_key, as_of, quantity FROM broker_statement b"  # noqa: S608 - fixed predicate
                    f" WHERE provider_key = :pk AND account_ref = :acc AND {_known('b')}"
                ),
                params,
            )
        ).all():
            a.statements.append(t.Statement(r[0], r[1], Decimal(r[2])))
    return out


async def instrument_info(
    conn: AsyncConnection, keys: set[str], as_of: date, known_at: datetime
) -> dict[str, InstrumentInfo]:
    if not keys:
        return {}
    rows = (
        await conn.execute(
            text(
                "SELECT i.instrument_key, i.name, i.family, i.issuer_key, i.currency, i.synthetic,"  # noqa: S608 - fixed predicate
                " s.sector_key, e.sectors, e.issuers, e.valid_from AS e_from"
                " FROM instrument i"
                " LEFT JOIN issuer_sector s ON s.institution_id = i.institution_id"
                "  AND s.issuer_key = i.issuer_key AND s.valid_from <= :valid_at"
                "  AND (s.valid_to IS NULL OR s.valid_to > :valid_at) AND "
                + _known("s")
                + " LEFT JOIN instrument_exposure_version e ON e.institution_id = i.institution_id"
                "  AND e.instrument_key = i.instrument_key AND e.valid_from <= :valid_at"
                "  AND (e.valid_to IS NULL OR e.valid_to > :valid_at) AND "
                + _known("e")
                + " WHERE i.instrument_key = ANY(:keys)"
            ),
            {"keys": sorted(keys), "valid_at": as_of, "known_at": known_at},
        )
    ).all()
    return {
        r[0]: InstrumentInfo(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9])
        for r in rows
    }


async def prices(
    conn: AsyncConnection, keys: set[str], as_of: date, known_at: datetime
) -> list[t.Price]:
    """Every price up to `as_of` for the instruments (small: one row per instrument per day)."""
    if not keys:
        return []
    rows = (
        await conn.execute(
            text(
                "SELECT p.instrument_key, p.price_date, p.price_minor, p.currency, p.source_key,"  # noqa: S608 - fixed predicate
                " CASE WHEN s.kind = 'owner_reference' THEN NULL ELSE s.freshness_days END"
                " FROM price_observation p JOIN research_source s"
                "  ON s.institution_id = p.institution_id AND s.source_key = p.source_key"
                " WHERE p.instrument_key = ANY(:keys) AND p.price_date <= :valid_at"
                f" AND p.published_at <= :known_at AND {_known('p')}"
            ),
            {"keys": sorted(keys), "valid_at": as_of, "known_at": known_at},
        )
    ).all()
    return [t.Price(r[0], r[1], int(r[2]), r[3], r[4], r[5]) for r in rows]


async def targets(conn: AsyncConnection, party: str, known_at: datetime) -> list[t.Target]:
    rows = (
        await conn.execute(
            text(
                "SELECT target_id, instrument_key, direction, target_minor, currency, stated_on"
                " FROM customer_price_target WHERE party_id = :p AND recorded_at <= :known_at"
                " AND (withdrawn_at IS NULL OR withdrawn_at > :known_at) ORDER BY target_id"
            ),
            {"p": party, "known_at": known_at},
        )
    ).all()
    return [t.Target(int(r[0]), r[1], r[2], int(r[3]), r[4], r[5]) for r in rows]


async def interests(conn: AsyncConnection, party: str, known_at: datetime) -> dict[str, str]:
    """Newest declared response per sector (5C interest_feedback)."""
    rows = (
        await conn.execute(
            text(
                "SELECT DISTINCT ON (sector_key) sector_key, response FROM interest_feedback"
                " WHERE party_id = :p AND recorded_at <= :known_at"
                " ORDER BY sector_key, recorded_at DESC, feedback_id DESC"
            ),
            {"p": party, "known_at": known_at},
        )
    ).all()
    return {r[0]: r[1] for r in rows}


async def bank_credits(
    conn: AsyncConnection, party: str, since: date, until: date, known_at: datetime
) -> list[t.BankCredit]:
    rows = (
        await conn.execute(
            text(
                "SELECT DISTINCT x.txn_key, x.value_date, x.amount_minor, x.currency FROM txn x"  # noqa: S608 - fixed predicate
                " JOIN account_holder h ON h.institution_id = x.institution_id"
                "  AND h.account_id = x.account_id AND h.party_id = :p AND h.system_to IS NULL"
                " WHERE x.amount_minor > 0 AND x.category = ANY(:cats)"
                " AND x.value_date >= :since AND x.value_date < :until"
                f" AND {_known('x')}"
            ),
            {
                "p": party,
                "cats": list(BANK_CREDIT_CATEGORIES),
                "since": since,
                "until": until,
                "known_at": known_at,
            },
        )
    ).all()
    return [t.BankCredit(r[0], r[1], int(r[2]), r[3]) for r in rows]


async def cash_flow(
    conn: AsyncConnection, party: str, as_of: date, known_at: datetime
) -> dict[str, Any]:
    """Bank-only view (guide p1): inflows and outflows per month over the last months, from the
    customer's own bank accounts. Facts only; nothing is inferred about investable surplus."""
    first = date(as_of.year, as_of.month, 1)
    start = first
    for _ in range(CASHFLOW_MONTHS):
        start = (start - timedelta(days=1)).replace(day=1)
    rows = (
        await conn.execute(
            text(
                "SELECT date_trunc('month', x.value_date)::date AS m, x.currency,"  # noqa: S608 - fixed predicate
                " sum(CASE WHEN x.amount_minor > 0 THEN x.amount_minor ELSE 0 END) AS inflow,"
                " sum(CASE WHEN x.amount_minor < 0 THEN -x.amount_minor ELSE 0 END) AS outflow"
                " FROM txn x JOIN account_holder h ON h.institution_id = x.institution_id"
                "  AND h.account_id = x.account_id AND h.party_id = :p AND h.system_to IS NULL"
                f" WHERE x.value_date >= :s AND x.value_date < :e AND {_known('x')}"
                " GROUP BY 1, 2 ORDER BY 1, 2"
            ),
            {"p": party, "s": start, "e": first, "known_at": known_at},
        )
    ).all()
    return {
        "from": start.isoformat(),
        "to": first.isoformat(),
        "months": [
            {
                "month": r[0].isoformat(),
                "currency": r[1],
                "inflow_minor": int(r[2]),
                "outflow_minor": int(r[3]),
            }
            for r in rows
        ],
        "label": "Bank account flows only. External holdings remain unconfirmed.",
    }


async def approved_events(
    conn: AsyncConnection, as_of: date, known_at: datetime
) -> list[t.EventRef]:
    """Material events approved by a reviewer, published in the lookback window, not
    withdrawn (5B reviews)."""
    rows = (
        await conn.execute(
            text(
                "SELECT v.event_key, v.title, v.sector_key, v.issuer_key, v.effective_on,"  # noqa: S608 - fixed predicate
                " v.published_at FROM market_event_version v"
                " JOIN market_event_review r ON r.institution_id = v.institution_id"
                "  AND r.event_version_id = v.version_id AND r.decision = 'approved'"
                "  AND r.reviewed_at <= :known_at"
                " WHERE v.material AND v.stage <> 'withdrawn' AND v.published_at <= :known_at"
                " AND v.published_at::date > :since AND v.published_at::date <= :valid_at"
                f" AND {_known('v')} ORDER BY v.published_at"
            ),
            {
                "since": as_of - timedelta(days=RESEARCH_LOOKBACK_DAYS),
                "valid_at": as_of,
                "known_at": known_at,
            },
        )
    ).all()
    return [t.EventRef(r[0], r[1], r[2], r[3], r[4], r[5].date()) for r in rows]


async def corrected_since(conn: AsyncConnection, accs: list[Account]) -> datetime | None:
    """When a correction (source version > 1) last landed on the customer's accounts."""
    latest: datetime | None = None
    for a in accs:
        row = (
            await conn.execute(
                text(
                    "SELECT max(ingested_at) FROM broker_record WHERE provider_key = :pk"
                    " AND outcome = 'accepted' AND source_version > 1"
                    " AND payload ->> 'account_ref' = :acc"
                ),
                {"pk": a.provider_key, "acc": a.account_ref},
            )
        ).first()
        if row and row[0] and (latest is None or row[0] > latest):
            latest = row[0]
    return latest


async def plans_before(conn: AsyncConnection, party: str, when: datetime) -> list[int]:
    rows = (
        await conn.execute(
            text(
                "SELECT plan_id FROM wealth_plan WHERE party_id = :p AND created_at < :w"
                " AND status IN ('submitted', 'approved') ORDER BY plan_id"
            ),
            {"p": party, "w": when},
        )
    ).all()
    return [int(r[0]) for r in rows]


# ------------------------------------------------------------------------------- assemble


def _d(value: date | None) -> str | None:
    return value.isoformat() if value else None


@dataclass
class _Section:
    """What one provider account contributes to the view."""

    coverage: dict[str, Any]
    positions: list[dict[str, Any]] = field(default_factory=list)
    reconciliation: list[dict[str, Any]] = field(default_factory=list)
    specs: list[t.CaseSpec] = field(default_factory=list)
    verified: dict[str, Decimal] = field(default_factory=dict)
    valued: list[t.Valued] = field(default_factory=list)
    income: list[dict[str, Any]] = field(default_factory=list)
    raw_income: list[t.Income] = field(default_factory=list)


def _qty(value: Decimal | None) -> str | None:
    """Quantities without trailing zeros, never in exponent form ("100", "2.5")."""
    if value is None:
        return None
    text = format(value.normalize(), "f")
    return "0" if text in {"-0", ""} else text


def _account_section(
    a: Account, as_of: date, pxs: list[t.Price], currency: str, names: dict[str, str]
) -> _Section:
    out = _Section(
        {
            "coverage_id": a.coverage_id,
            "account": a.label,
            "ownership_bps": a.ownership_bps,
            "authorised_from": _d(a.authorised_from),
            "authorised_to": _d(a.authorised_to),
            "complete_through": _d(a.complete_through),
            "active": a.active(as_of),
            "synthetic": a.synthetic,
        }
    )
    if a.authorised_to is not None and a.authorised_to <= as_of:
        out.specs.append(
            t.CaseSpec(
                "coverage_ended",
                f"coverage:{a.coverage_id}",
                f"Access to {a.label} ended",
                "Confirm whether the customer wants to re-authorise this account; until then no"
                " new data is retrieved and history is shown as of the end date.",
                {"account": a.label, "authorised_to": _d(a.authorised_to)},
            )
        )
    point = min(as_of, a.complete_through) if a.complete_through else as_of
    recs = {r.instrument_key: r for r in t.reconcile(a.trades, a.statements, point)}
    for r in recs.values():
        name = names.get(r.instrument_key, r.instrument_key)
        out.reconciliation.append(
            {
                "account": a.label,
                "instrument_key": r.instrument_key,
                "name": name,
                "status": r.status,
                "ledger_quantity": _qty(r.ledger_quantity),
                "statement_quantity": _qty(r.statement_quantity),
                "statement_as_of": _d(r.statement_as_of),
                "last_verified_quantity": _qty(r.last_verified_quantity),
                "last_verified_as_of": _d(r.last_verified_as_of),
            }
        )
        spec = t.discrepancy_case(r, a.label, name)
        if spec:
            out.specs.append(spec)
        # A differing statement keeps the last verified position (guide p3 "On receipt").
        qty = {"differs": r.last_verified_quantity, "matched": r.statement_quantity}.get(r.status)
        if qty is not None and qty > 0:
            out.verified[r.instrument_key] = qty
    for p in t.positions(a.trades, point).values():
        vals = t.value([p], pxs, as_of, currency, a.ownership_bps)
        if not vals:
            continue
        v = vals[0]
        out.valued.append(v)
        rec = recs.get(p.instrument_key)
        out.positions.append(
            {
                "account": a.label,
                "instrument_key": p.instrument_key,
                "name": names.get(p.instrument_key, p.instrument_key),
                "quantity": _qty(v.quantity),
                "cost_minor": v.cost_minor,
                "unit_cost_minor": _qty(p.unit_cost_minor),
                "price_minor": v.price.price_minor if v.price else None,
                "price_date": _d(v.price.price_date) if v.price else None,
                "price_source": v.price.source_key if v.price else None,
                "value_minor": v.value_minor,
                "gain_minor": v.gain_minor,
                "stale": v.stale,
                "position_as_of": _d(point),
                "reconciliation": rec.status if rec else "unconfirmed",
                "gaps": p.gaps,
            }
        )
    for i in a.income:
        if i.pay_date > as_of:
            continue
        out.raw_income.append(i)
        out.income.append(
            {
                "account": a.label,
                "income_key": i.income_key,
                "instrument_key": i.instrument_key,
                "name": names.get(i.instrument_key, i.instrument_key),
                "pay_date": _d(i.pay_date),
                "net_minor": t.share(Decimal(0), i.net_minor, a.ownership_bps)[1],
                "currency": i.currency,
            }
        )
    return out


def _holdings(verified: dict[str, Decimal], info: dict[str, InstrumentInfo]) -> list[t.Holding]:
    out: list[t.Holding] = []
    for key in sorted(verified):
        meta = info.get(key)
        if meta is None:
            continue
        direct = meta.family in ("direct_equity", "ipo")
        out.append(
            t.Holding(
                key,
                meta.issuer_key if direct else None,
                meta.sector_key if direct else None,
                None if direct else meta.fund_sectors,
                None if direct else meta.fund_issuers,
                meta.exposure_as_of,
            )
        )
    return out


def _target_rows(
    checks: list[t.TargetCheck], accs: list[Account], as_of: date, names: dict[str, str]
) -> tuple[list[dict[str, Any]], list[t.CaseSpec]]:
    rows: list[dict[str, Any]] = []
    specs: list[t.CaseSpec] = []
    cover_through = max((a.complete_through for a in accs if a.complete_through), default=None)
    for check in checks:
        tg = check.target
        name = names.get(tg.instrument_key, tg.instrument_key)
        rows.append(
            {
                "target_id": tg.target_id,
                "instrument_key": tg.instrument_key,
                "name": name,
                "direction": tg.direction,
                "target_minor": tg.target_minor,
                "currency": tg.currency,
                "stated_on": _d(tg.stated_on),
                "state": check.state,
                "reason": check.reason,
                "quote_minor": check.price.price_minor if check.price else None,
                "quote_date": _d(check.price.price_date) if check.price else None,
            }
        )
        pos_as_of = max(
            (
                s.as_of
                for a in accs
                for s in a.statements
                if s.instrument_key == tg.instrument_key and s.as_of <= as_of
            ),
            default=None,
        )
        spec = t.target_case(check, name, cover_through, pos_as_of)
        if spec:
            specs.append(spec)
    return rows, specs


def _questions(
    accs: list[Account], as_of: date, tot: t.Totals, declared: dict[str, str]
) -> list[str]:
    questions: list[str] = []
    if not accs:
        questions.append(
            "No broker account is authorised: ask whether the customer holds investments"
            " elsewhere and wants to link them."
        )
    questions += [
        f"{a.label}: ask for a statement; completeness is unknown."
        for a in accs
        if a.complete_through is None and a.active(as_of)
    ]
    if tot.stale_prices or tot.missing_prices:
        questions.append("Some quotes are stale or missing: totals are partial.")
    questions += [
        f"Customer was unsure about {sector}: confirm interest or drop it."
        for sector, response in sorted(declared.items())
        if response == "unsure"
    ]
    return questions


async def build(
    conn: AsyncConnection, party: str, as_of: date, known_at: datetime, currency: str
) -> dict[str, Any]:
    """The customer's tracking view and the case specs that follow from it."""
    accs = await accounts(conn, party, known_at)
    tgs = await targets(conn, party, known_at)
    keys: set[str] = {x.instrument_key for x in tgs}
    for a in accs:
        keys |= {x.instrument_key for x in a.trades}
        keys |= {x.instrument_key for x in a.income}
        keys |= {x.instrument_key for x in a.statements}
    info = await instrument_info(conn, keys, as_of, known_at)
    names = {k: v.name for k, v in info.items()}
    pxs = await prices(conn, keys, as_of, known_at)
    declared = await interests(conn, party, known_at)

    sections = [_account_section(a, as_of, pxs, currency, names) for a in accs]
    specs = [s for sec in sections for s in sec.specs]
    verified: dict[str, Decimal] = {}
    for sec in sections:
        for k, q in sec.verified.items():
            verified[k] = verified.get(k, Decimal(0)) + q
    income_rows = [r for sec in sections for r in sec.income]
    raw_income = [i for sec in sections for i in sec.raw_income]

    # Income counted once against bank credits.
    match = t.IncomeMatch([], [], 0)
    if raw_income:
        first = min(i.pay_date for i in raw_income)
        credits = await bank_credits(
            conn, party, first, as_of + timedelta(days=t.BANK_MATCH_DAYS + 1), known_at
        )
        match = t.match_income(raw_income, credits)
    matched = dict(match.matched)
    for row in income_rows:
        row["bank_credit"] = matched.get(row["income_key"])

    target_rows, target_specs = _target_rows(
        t.target_checks(tgs, pxs, verified, as_of), accs, as_of, names
    )
    specs += target_specs

    # Research updates matched to what the customer holds or said they are interested in.
    interested = {k for k, v in declared.items() if v == "interested"}
    holdings = _holdings(verified, info)
    for ev in await approved_events(conn, as_of, known_at):
        spec = t.research_case(ev, t.match_event(ev, holdings, interested))
        if spec:
            specs.append(spec)

    # A correction after a plan was made means the plan may rest on old quantities.
    corrected = await corrected_since(conn, accs)
    if corrected is not None:
        specs += [
            t.CaseSpec(
                "evidence_expired",
                f"plan:{plan_id}",
                f"Plan {plan_id} relied on positions that were corrected",
                "Review the plan against the corrected positions before discussing it.",
                {"plan_id": plan_id, "corrected_at": corrected.isoformat()},
            )
            for plan_id in await plans_before(conn, party, corrected)
        ]

    tot = t.totals([v for sec in sections for v in sec.valued])
    return {
        "as_of": as_of.isoformat(),
        "currency": currency,
        "coverage": [sec.coverage for sec in sections],
        "positions": [r for sec in sections for r in sec.positions],
        "reconciliation": [r for sec in sections for r in sec.reconciliation],
        "totals": {
            "cost_minor": tot.cost_minor,
            "value_minor": tot.value_minor,
            "partial": tot.partial,
            "missing_prices": tot.missing_prices,
            "stale_prices": tot.stale_prices,
            "current_share_bps": tot.current_share_bps,
        },
        "income": income_rows,
        "income_total_minor": sum(r["net_minor"] for r in income_rows),
        "unmatched_income": match.unmatched_income,
        "watchlist": {
            "holdings": [
                {"instrument_key": k, "name": names.get(k, k), "quantity": _qty(q)}
                for k, q in sorted(verified.items())
            ],
            "interests": sorted(interested),
        },
        "targets": target_rows,
        "questions": _questions(accs, as_of, tot, declared),
        "specs": specs,
    }


# --------------------------------------------------------------------------- case syncing


async def _event(  # noqa: PLR0917 - one argument per column of the event row
    conn: AsyncConnection,
    inst: uuid.UUID,
    case_id: int,
    event: str,
    actor: str | None,
    details: dict[str, Any],
) -> None:
    await conn.execute(
        text(
            "INSERT INTO wealth_review_event (institution_id, case_id, event, actor_id, details)"
            " VALUES (:i, :c, :e, :a, CAST(:d AS jsonb))"
        ),
        {"i": inst, "c": case_id, "e": event, "a": actor, "d": json.dumps(details)},
    )


async def sync_cases(
    conn: AsyncConnection, inst: uuid.UUID, party: str, specs: list[t.CaseSpec], as_of: date
) -> dict[str, int]:
    counts = {"opened": 0, "updated": 0, "reopened": 0, "withdrawn": 0}
    wanted = {s.dedup_key: s for s in specs}
    open_rows = (
        await conn.execute(
            text(
                "SELECT case_id, dedup_key, evidence_hash, status, deferred_until"
                " FROM wealth_review_case WHERE party_id = :p AND status IN ('open', 'deferred')"
                " FOR UPDATE"
            ),
            {"p": party},
        )
    ).all()
    open_by_key = {r[1]: r for r in open_rows}
    for row in open_rows:
        if row[1] not in wanted:
            await conn.execute(
                text(
                    "UPDATE wealth_review_case SET status = 'withdrawn', closed_at ="
                    " clock_timestamp(), deferred_until = NULL, outcome_note = :n"
                    " WHERE case_id = :c"
                ),
                {"c": row[0], "n": "Withdrawn: the evidence no longer supports this issue."},
            )
            await _event(conn, inst, row[0], "withdrawn", None, {"reason": "evidence_changed"})
            counts["withdrawn"] += 1
    for key, spec in wanted.items():
        current = open_by_key.get(key)
        if current is not None:
            row = current
            if row[2] != spec.evidence_hash:
                await conn.execute(
                    text(
                        "UPDATE wealth_review_case SET evidence = CAST(:e AS jsonb),"
                        " evidence_hash = :h, title = :t, question = :q WHERE case_id = :c"
                    ),
                    {
                        "c": row[0],
                        "e": json.dumps(spec.evidence),
                        "h": spec.evidence_hash,
                        "t": spec.title,
                        "q": spec.question,
                    },
                )
                counts["updated"] += 1
            if row[3] == "deferred" and row[4] is not None and row[4] <= as_of:
                await conn.execute(
                    text(
                        "UPDATE wealth_review_case SET status = 'open', deferred_until = NULL"
                        " WHERE case_id = :c"
                    ),
                    {"c": row[0]},
                )
                await _event(conn, inst, row[0], "reopened", None, {"reason": "review_due"})
                counts["reopened"] += 1
            continue
        last = (
            await conn.execute(
                text(
                    "SELECT case_id, evidence_hash FROM wealth_review_case WHERE party_id = :p"
                    " AND dedup_key = :k ORDER BY case_id DESC LIMIT 1"
                ),
                {"p": party, "k": key},
            )
        ).first()
        if last is not None and last[1] == spec.evidence_hash:
            continue  # closed with the same evidence: no repeated alert
        new_id = (
            await conn.execute(
                text(
                    "INSERT INTO wealth_review_case (institution_id, party_id, kind, dedup_key,"
                    " evidence_hash, title, question, evidence) VALUES (:i, :p, :k, :d, :h, :t,"
                    " :q, CAST(:e AS jsonb)) RETURNING case_id"
                ),
                {
                    "i": inst,
                    "p": party,
                    "k": spec.kind,
                    "d": key,
                    "h": spec.evidence_hash,
                    "t": spec.title,
                    "q": spec.question,
                    "e": json.dumps(spec.evidence),
                },
            )
        ).scalar_one()
        await _event(
            conn,
            inst,
            int(new_id),
            "opened" if last is None else "reopened",
            None,
            {} if last is None else {"previous_case": int(last[0]), "reason": "new_evidence"},
        )
        counts["opened" if last is None else "reopened"] += 1
    return counts


async def institution_currency(conn: AsyncConnection) -> str:
    row = (
        await conn.execute(
            text("SELECT currency FROM instrument GROUP BY currency ORDER BY count(*) DESC LIMIT 1")
        )
    ).first()
    return str(row[0]) if row else "INR"


async def refresh_party(
    conn: AsyncConnection, inst: uuid.UUID, party: str, as_of: date, known_at: datetime
) -> dict[str, int]:
    currency = await institution_currency(conn)
    view = await build(conn, party, as_of, known_at, currency)
    return await sync_cases(conn, inst, party, view["specs"], as_of)
