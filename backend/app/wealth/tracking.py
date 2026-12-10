"""Investment tracking engines (owner guide 2026-12-10, proposed WEALTH-08..11, ADR-074..077).

Pure functions over loaded inputs; no database and no clock (callers pass `as_of`). Everything is
exact: money in integer minor units of one ISO currency, quantities as Decimal, dates as
half-open intervals where a range is meant.

- positions(): a provider account's ledger -> position per instrument at a date. Weighted
  average cost (plan choice T1): a buy or transfer-in adds its net amount to cost; a sale or
  transfer-out removes the average cost of the units it takes; a corporate action (bonus,
  split) adds units at zero cost. A sale that exceeds the units held is a ledger gap, reported,
  never netted to a negative position. Transfers are not income and not sales.
- reconcile(): ledger quantity at each statement date against the provider's statement. A
  difference keeps the last verified position and raises a discrepancy for a reviewer.
- value(): the newest price on or before `as_of`; a price older than the source's freshness
  limit is stale. Stale or missing prices make the total partial; a stale value is still shown
  with its date (the last successful observation), never replaced or extrapolated.
- match_income(): a broker dividend and the matching bank credit are one income, counted once
  (plan choice T5: same amount, bank credit 0..7 days after the pay date, each credit used once).
- target_checks(): a customer-stated target crossed at a fresh quote asks the RM to confirm the
  position and whether the target still applies. A stale quote suppresses it. Never a buy or
  sell signal.
- monthly_summary(): opening and closing value, contributions and withdrawals at cost, income,
  and the change in value that is not new money (plan choice T6).

Nothing here reads demographic attributes, and nothing here is advice or a forecast.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Literal

ZERO = Decimal(0)
FULL_SHARE_BPS = 10000
BANK_MATCH_DAYS = 7  # plan choice T5

Side = Literal["buy", "sell", "transfer_in", "transfer_out", "corporate_action"]


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def evidence_hash(evidence: dict[str, Any]) -> str:
    text = json.dumps(evidence, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------------- ledger


@dataclass(frozen=True)
class Trade:
    trade_key: str
    instrument_key: str
    side: Side
    trade_date: date
    quantity: Decimal
    net_minor: int  # buy: paid incl. fees and taxes; sell: received after them; transfer: cost
    currency: str


@dataclass
class Position:
    instrument_key: str
    quantity: Decimal = ZERO
    cost_minor: int = 0
    realised_minor: int = 0
    first_trade: date | None = None
    last_trade: date | None = None
    gaps: list[str] = field(default_factory=list)

    @property
    def unit_cost_minor(self) -> Decimal | None:
        if self.quantity <= 0:
            return None
        return (Decimal(self.cost_minor) / self.quantity).quantize(Decimal("0.01"))


def positions(trades: Iterable[Trade], as_of: date) -> dict[str, Position]:
    """Positions after every booked trade dated on or before `as_of`, in date then key order."""
    out: dict[str, Position] = {}
    ordered = sorted(
        (t for t in trades if t.trade_date <= as_of), key=lambda t: (t.trade_date, t.trade_key)
    )
    for t in ordered:
        p = out.setdefault(t.instrument_key, Position(t.instrument_key))
        p.first_trade = p.first_trade or t.trade_date
        p.last_trade = t.trade_date
        if t.side in ("buy", "transfer_in"):
            p.quantity += t.quantity
            p.cost_minor += t.net_minor
        elif t.side == "corporate_action":
            p.quantity += t.quantity
        else:
            if t.quantity > p.quantity:
                p.gaps.append(f"{t.trade_key}: {t.side} of {t.quantity} exceeds {p.quantity} held")
                continue
            removed = (
                p.cost_minor
                if t.quantity == p.quantity
                else _round(Decimal(p.cost_minor) * t.quantity / p.quantity)
            )
            p.quantity -= t.quantity
            p.cost_minor -= removed
            if t.side == "sell":
                p.realised_minor += t.net_minor - removed
    return out


# --------------------------------------------------------------------------- reconciliation


@dataclass(frozen=True)
class Statement:
    instrument_key: str
    as_of: date
    quantity: Decimal


@dataclass(frozen=True)
class Reconciled:
    instrument_key: str
    status: Literal["matched", "differs", "unconfirmed"]
    ledger_quantity: Decimal
    statement_quantity: Decimal | None
    statement_as_of: date | None
    last_verified_quantity: Decimal | None
    last_verified_as_of: date | None


def reconcile(
    trades: Sequence[Trade], statements: Sequence[Statement], as_of: date
) -> list[Reconciled]:
    """Per instrument: the newest statement on or before `as_of` against the ledger on that
    date. The last verified position is the newest statement that matched its ledger."""
    by_instrument: dict[str, list[Statement]] = {}
    for s in statements:
        if s.as_of <= as_of:
            by_instrument.setdefault(s.instrument_key, []).append(s)
    current = positions(trades, as_of)
    keys = sorted(set(by_instrument) | {k for k, p in current.items() if p.quantity > 0})
    out: list[Reconciled] = []
    for key in keys:
        stmts = sorted(by_instrument.get(key, []), key=lambda s: s.as_of)
        verified: Statement | None = None
        for s in stmts:
            ledger_then = positions(trades, s.as_of).get(key, Position(key)).quantity
            if ledger_then == s.quantity:
                verified = s
        ledger_now = current.get(key, Position(key)).quantity
        if not stmts:
            out.append(Reconciled(key, "unconfirmed", ledger_now, None, None, None, None))
            continue
        latest = stmts[-1]
        ledger_at = positions(trades, latest.as_of).get(key, Position(key)).quantity
        out.append(
            Reconciled(
                key,
                "matched" if ledger_at == latest.quantity else "differs",
                ledger_now,
                latest.quantity,
                latest.as_of,
                verified.quantity if verified else None,
                verified.as_of if verified else None,
            )
        )
    return out


# -------------------------------------------------------------------------------- valuation


@dataclass(frozen=True)
class Price:
    instrument_key: str
    price_date: date
    price_minor: int
    currency: str
    source_key: str
    freshness_days: int | None  # None: never fresh enough for decisions (owner reference data)


@dataclass(frozen=True)
class Valued:
    instrument_key: str
    quantity: Decimal  # the customer's share
    cost_minor: int
    price: Price | None
    value_minor: int | None
    stale: bool

    @property
    def gain_minor(self) -> int | None:
        return None if self.value_minor is None else self.value_minor - self.cost_minor


def is_stale(price: Price, as_of: date) -> bool:
    if price.freshness_days is None:
        return True
    return (as_of - price.price_date).days > price.freshness_days


def latest_price(prices: Iterable[Price], instrument_key: str, as_of: date) -> Price | None:
    best: Price | None = None
    for p in prices:
        if (
            p.instrument_key == instrument_key
            and p.price_date <= as_of
            and (best is None or p.price_date > best.price_date)
        ):
            best = p
    return best


def share(quantity: Decimal, cost_minor: int, ownership_bps: int) -> tuple[Decimal, int]:
    """A joint holder's share of units and cost (ownership in basis points)."""
    if ownership_bps == FULL_SHARE_BPS:
        return quantity, cost_minor
    q = quantity * ownership_bps / FULL_SHARE_BPS
    return q, _round(Decimal(cost_minor) * ownership_bps / FULL_SHARE_BPS)


def value(
    held: Iterable[Position],
    prices: Sequence[Price],
    as_of: date,
    currency: str,
    ownership_bps: int = FULL_SHARE_BPS,
) -> list[Valued]:
    out: list[Valued] = []
    for p in held:
        if p.quantity <= 0:
            continue
        qty, cost = share(p.quantity, p.cost_minor, ownership_bps)
        price = latest_price(prices, p.instrument_key, as_of)
        if price is not None and price.currency != currency:
            price = None  # no implicit FX: a price in another currency is not used
        out.append(
            Valued(
                p.instrument_key,
                qty,
                cost,
                price,
                None if price is None else _round(qty * price.price_minor),
                price is None or is_stale(price, as_of),
            )
        )
    return out


@dataclass(frozen=True)
class Totals:
    cost_minor: int
    value_minor: int  # sum of the values that exist (stale ones included, with their dates)
    partial: bool
    missing_prices: int
    stale_prices: int
    current_share_bps: int  # share of cost backed by a current (fresh) price, basis points


def totals(valued: Sequence[Valued]) -> Totals:
    cost = sum(v.cost_minor for v in valued)
    fresh_cost = sum(v.cost_minor for v in valued if not v.stale)
    missing = sum(1 for v in valued if v.price is None)
    stale = sum(1 for v in valued if v.price is not None and v.stale)
    return Totals(
        cost,
        sum(v.value_minor or 0 for v in valued),
        bool(missing or stale),
        missing,
        stale,
        0 if cost == 0 else _round(Decimal(fresh_cost) * FULL_SHARE_BPS / cost),
    )


# ---------------------------------------------------------------------------- income match


@dataclass(frozen=True)
class Income:
    income_key: str
    instrument_key: str
    pay_date: date
    net_minor: int
    currency: str


@dataclass(frozen=True)
class BankCredit:
    txn_key: str
    booked_on: date
    amount_minor: int
    currency: str


@dataclass(frozen=True)
class IncomeMatch:
    matched: list[tuple[str, str]]  # (income_key, txn_key)
    unmatched_income: list[str]
    total_income_minor: int  # counted once, from the broker side


def match_income(income: Sequence[Income], credits: Sequence[BankCredit]) -> IncomeMatch:
    used: set[str] = set()
    matched: list[tuple[str, str]] = []
    unmatched: list[str] = []
    for i in sorted(income, key=lambda x: (x.pay_date, x.income_key)):
        window_end = i.pay_date + timedelta(days=BANK_MATCH_DAYS)
        options = [
            c
            for c in credits
            if c.txn_key not in used
            and c.currency == i.currency
            and c.amount_minor == i.net_minor
            and i.pay_date <= c.booked_on <= window_end
        ]
        if len(options) >= 1:
            pick = min(options, key=lambda c: (c.booked_on, c.txn_key))
            used.add(pick.txn_key)
            matched.append((i.income_key, pick.txn_key))
        else:
            unmatched.append(i.income_key)
    return IncomeMatch(matched, unmatched, sum(i.net_minor for i in income))


# ---------------------------------------------------------------------------------- targets


@dataclass(frozen=True)
class Target:
    target_id: int
    instrument_key: str
    direction: Literal["above", "below"]
    target_minor: int
    currency: str
    stated_on: date


@dataclass(frozen=True)
class TargetCheck:
    target: Target
    state: Literal["not_reached", "reached", "suppressed_stale", "no_quote", "not_held"]
    price: Price | None
    reason: str


def target_checks(
    targets: Iterable[Target], prices: Sequence[Price], held: dict[str, Decimal], as_of: date
) -> list[TargetCheck]:
    out: list[TargetCheck] = []
    for t in targets:
        price = latest_price(prices, t.instrument_key, as_of)
        if price is None or price.currency != t.currency:
            out.append(TargetCheck(t, "no_quote", None, "no quote in the target's currency"))
            continue
        crossed = (
            price.price_minor >= t.target_minor
            if t.direction == "above"
            else price.price_minor <= t.target_minor
        )
        if not crossed:
            out.append(TargetCheck(t, "not_reached", price, "quote has not reached the target"))
        elif is_stale(price, as_of):
            out.append(
                TargetCheck(t, "suppressed_stale", price, "quote is stale; no review raised")
            )
        elif held.get(t.instrument_key, ZERO) <= 0:
            out.append(TargetCheck(t, "not_held", price, "no verified position"))
        else:
            out.append(TargetCheck(t, "reached", price, "quote crossed the stated target"))
    return out


# ------------------------------------------------------------------------- monthly summary


def month_bounds(month_start: date) -> tuple[date, date]:
    """[start, next month start), the half-open calendar month."""
    if month_start.day != 1:
        raise ValueError("month_start must be the first day of a month")
    nxt = date(month_start.year + (month_start.month == 12), month_start.month % 12 + 1, 1)
    return month_start, nxt


@dataclass(frozen=True)
class MonthlySummary:
    month_start: date
    currency: str
    opening_value_minor: int
    closing_value_minor: int
    contributions_minor: int
    withdrawals_minor: int
    income_minor: int
    market_change_minor: int  # closing - opening - contributions + withdrawals
    realised_minor: int
    partial: bool
    notes: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "month_start": self.month_start.isoformat(),
            "currency": self.currency,
            "opening_value_minor": self.opening_value_minor,
            "closing_value_minor": self.closing_value_minor,
            "contributions_minor": self.contributions_minor,
            "withdrawals_minor": self.withdrawals_minor,
            "income_minor": self.income_minor,
            "market_change_minor": self.market_change_minor,
            "realised_minor": self.realised_minor,
            "partial": self.partial,
            "notes": self.notes,
        }


def monthly_summary(
    trades: Sequence[Trade],
    income: Sequence[Income],
    prices: Sequence[Price],
    month_start: date,
    currency: str,
    *,
    ownership_bps: int = FULL_SHARE_BPS,
) -> MonthlySummary:
    start, end = month_bounds(month_start)
    last_day = end - timedelta(days=1)
    before = start - timedelta(days=1)
    opening = value(positions(trades, before).values(), prices, before, currency, ownership_bps)
    closing = value(positions(trades, last_day).values(), prices, last_day, currency, ownership_bps)
    in_month = [t for t in trades if start <= t.trade_date < end]
    add = sum(t.net_minor for t in in_month if t.side in ("buy", "transfer_in"))
    out = sum(t.net_minor for t in in_month if t.side in ("sell", "transfer_out"))
    contributions = share(ZERO, add, ownership_bps)[1]
    withdrawals = share(ZERO, out, ownership_bps)[1]
    inc = share(
        ZERO,
        sum(i.net_minor for i in income if start <= i.pay_date < end and i.currency == currency),
        ownership_bps,
    )[1]
    o, c = totals(opening), totals(closing)
    before_pos = positions(trades, before)
    after_pos = positions(trades, last_day)
    realised = share(
        ZERO,
        sum(p.realised_minor for p in after_pos.values())
        - sum(p.realised_minor for p in before_pos.values()),
        ownership_bps,
    )[1]
    notes: list[str] = []
    if o.partial or c.partial:
        notes.append("Some prices are stale or missing; the change in value is partial.")
    if any(p.gaps for p in after_pos.values()):
        notes.append("The ledger has unexplained sales; see discrepancies.")
    return MonthlySummary(
        start,
        currency,
        o.value_minor,
        c.value_minor,
        contributions,
        withdrawals,
        inc,
        c.value_minor - o.value_minor - contributions + withdrawals,
        realised,
        o.partial or c.partial,
        notes,
    )


# ------------------------------------------------------------------------------ case specs


@dataclass(frozen=True)
class CaseSpec:
    """What a material issue needs from the RM. `dedup_key` names the issue; `evidence` is what
    supports it. The same key with the same evidence never opens a second case; a closed case
    reopens only when the evidence changes (or a deferral date passes)."""

    kind: str
    dedup_key: str
    title: str
    question: str
    evidence: dict[str, Any]

    @property
    def evidence_hash(self) -> str:
        return evidence_hash(self.evidence)


def target_case(
    check: TargetCheck,
    instrument_name: str,
    coverage_through: date | None,
    position_as_of: date | None,
) -> CaseSpec | None:
    if check.state != "reached" or check.price is None:
        return None
    t = check.target
    return CaseSpec(
        "target_review",
        f"target:{t.target_id}",
        f"{instrument_name}: quote crossed a target the customer stated",
        f"Confirm whether {instrument_name} is still held and whether the target still applies.",
        {
            "target_id": t.target_id,
            "instrument_key": t.instrument_key,
            "direction": t.direction,
            "target_minor": t.target_minor,
            "currency": t.currency,
            "stated_on": t.stated_on.isoformat(),
            "quote_minor": check.price.price_minor,
            "quote_date": check.price.price_date.isoformat(),
            "quote_source": check.price.source_key,
            "position_as_of": position_as_of.isoformat() if position_as_of else None,
            "coverage_complete_through": coverage_through.isoformat() if coverage_through else None,
            "missing_coverage": coverage_through is None
            or (position_as_of is not None and coverage_through < check.price.price_date),
            "not_a_signal": "A target crossing prompts a review only; no sell alert is raised.",
        },
    )


def discrepancy_case(r: Reconciled, account: str, instrument_name: str) -> CaseSpec | None:
    if r.status != "differs":
        return None
    return CaseSpec(
        "position_discrepancy",
        f"position:{account}:{r.instrument_key}",
        f"{instrument_name}: broker statement differs from the trade history",
        "Ask for an updated broker statement or the missing trade, then confirm the quantity.",
        {
            "account": account,
            "instrument_key": r.instrument_key,
            "ledger_quantity": str(r.ledger_quantity),
            "statement_quantity": str(r.statement_quantity),
            "statement_as_of": r.statement_as_of.isoformat() if r.statement_as_of else None,
            "last_verified_quantity": None
            if r.last_verified_quantity is None
            else str(r.last_verified_quantity),
            "last_verified_as_of": r.last_verified_as_of.isoformat()
            if r.last_verified_as_of
            else None,
        },
    )


# --------------------------------------------------------------------- research matching


@dataclass(frozen=True)
class EventRef:
    event_key: str
    title: str
    sector_key: str
    issuer_key: str | None
    effective_on: date | None
    published_on: date


@dataclass(frozen=True)
class Holding:
    """One verified position of a customer, with what the instrument is."""

    instrument_key: str
    issuer_key: str | None  # direct equity
    sector_key: str | None  # direct equity's sector on the event date
    fund_sectors: dict[str, int] | None = None  # fund look-through (bps), dated
    fund_issuers: dict[str, int] | None = None
    exposure_as_of: date | None = None


@dataclass(frozen=True)
class EventMatch:
    group: Literal["direct_holder", "fund_holder", "interested", "unrelated"]
    reasons: list[str]


def match_event(
    event: EventRef, holdings: Sequence[Holding], interested_sectors: set[str]
) -> EventMatch:
    """Guide p3 "Match to customers": direct holders get an exposure review; fund holders only
    where dated holdings establish the exposure; interested customers may get education;
    everyone else gets nothing. Reasons stay with the match."""
    direct: list[str] = []
    fund: list[str] = []
    for h in holdings:
        if event.issuer_key is not None and h.issuer_key == event.issuer_key:
            direct.append(f"holds {h.instrument_key}, issued by {event.issuer_key}")
        elif event.issuer_key is None and h.sector_key == event.sector_key:
            direct.append(f"holds {h.instrument_key} in sector {event.sector_key}")
        elif h.exposure_as_of is not None and h.exposure_as_of <= event.published_on:
            if event.issuer_key and (h.fund_issuers or {}).get(event.issuer_key):
                bps = (h.fund_issuers or {})[event.issuer_key]
                fund.append(
                    f"fund {h.instrument_key} holds {bps / 100:.2f}% in {event.issuer_key}"
                    f" (holdings dated {h.exposure_as_of.isoformat()})"
                )
            elif event.issuer_key is None and (h.fund_sectors or {}).get(event.sector_key):
                bps = (h.fund_sectors or {})[event.sector_key]
                fund.append(
                    f"fund {h.instrument_key} has {bps / 100:.2f}% in {event.sector_key}"
                    f" (holdings dated {h.exposure_as_of.isoformat()})"
                )
    if direct:
        return EventMatch("direct_holder", direct + fund)
    if fund:
        return EventMatch("fund_holder", fund)
    if event.sector_key in interested_sectors:
        return EventMatch("interested", [f"confirmed interest in {event.sector_key}"])
    return EventMatch("unrelated", [])


def research_case(event: EventRef, match: EventMatch) -> CaseSpec | None:
    if match.group in ("direct_holder", "fund_holder"):
        return CaseSpec(
            "research_exposure",
            f"event:{event.event_key}",
            f"Exposure review: {event.title}"[:200],
            "Review this approved update with the customer against what they hold.",
            {
                "event_key": event.event_key,
                "group": match.group,
                "reasons": match.reasons,
                "effective_on": event.effective_on.isoformat() if event.effective_on else None,
                "published_on": event.published_on.isoformat(),
            },
        )
    if match.group == "interested":
        return CaseSpec(
            "research_education",
            f"event:{event.event_key}",
            f"Education option: {event.title}"[:200],
            "Offer neutral education on this update if the customer wants it; no product.",
            {
                "event_key": event.event_key,
                "group": match.group,
                "reasons": match.reasons,
                "published_on": event.published_on.isoformat(),
            },
        )
    return None
