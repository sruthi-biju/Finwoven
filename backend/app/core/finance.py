"""Deterministic finance arithmetic on exact integers (minor units) and Decimal rates.

Shared by the simulator (to generate coherent records) and reconciliation (to check them), so
both sides use one definition. No binary floats. Rounding is ROUND_HALF_UP to the minor unit.
Rates are basis points per annum (1 bp = 0.01%).
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext

_BP = Decimal(10_000)


def _round_minor(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def add_months(day: date, months: int) -> date:
    """Same day-of-month `months` later, clamped to the month's last day."""
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, last))


def months_between(start: date, end: date) -> int:
    """Whole months from start to end (end >= start), counting a month only once complete."""
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if add_months(start, months) > end:
        months -= 1
    return months


@dataclass(frozen=True)
class Installment:
    installment_no: int
    due_date: date
    principal_minor: int
    interest_minor: int

    @property
    def total_minor(self) -> int:
        return self.principal_minor + self.interest_minor


def emi_minor(principal_minor: int, rate_bps: int, tenor_months: int) -> int:
    """Equated monthly instalment: P*r*(1+r)^n / ((1+r)^n - 1), r = annual rate / 12."""
    if principal_minor < 0 or tenor_months < 1 or rate_bps < 0:
        raise ValueError("principal >= 0, tenor >= 1 and rate >= 0 required")
    if rate_bps == 0:
        return -(-principal_minor // tenor_months)  # ceiling division
    with localcontext() as ctx:
        ctx.prec = 50
        r = Decimal(rate_bps) / _BP / 12
        growth = (1 + r) ** tenor_months
        return _round_minor(Decimal(principal_minor) * r * growth / (growth - 1))


def amortization_schedule(
    principal_minor: int, rate_bps: int, tenor_months: int, disbursed_on: date
) -> list[Installment]:
    """Reducing-balance schedule. Principal parts sum exactly to the principal; the last
    instalment absorbs rounding."""
    emi = emi_minor(principal_minor, rate_bps, tenor_months)
    balance = principal_minor
    items: list[Installment] = []
    with localcontext() as ctx:
        ctx.prec = 50
        r = Decimal(rate_bps) / _BP / 12
        for n in range(1, tenor_months + 1):
            interest = _round_minor(Decimal(balance) * r)
            principal = balance if n == tenor_months else min(balance, max(emi - interest, 0))
            balance -= principal
            items.append(Installment(n, add_months(disbursed_on, n), principal, interest))
    return items


def deposit_maturity_minor(
    principal_minor: int, rate_bps: int, start: date, maturity: date, compounding: str
) -> int:
    """Maturity value of a term deposit.

    simple: P * (1 + rate * days / 365).
    quarterly: compounded each whole quarter (3 calendar months from start), then simple
    interest on the compounded amount for the remaining days. Actual/365 day count.
    """
    if maturity <= start:
        raise ValueError("maturity must be after start")
    with localcontext() as ctx:
        ctx.prec = 50
        rate = Decimal(rate_bps) / _BP
        amount = Decimal(principal_minor)
        if compounding == "quarterly":
            quarters = months_between(start, maturity) // 3
            amount *= (1 + rate / 4) ** quarters
            residual_from = add_months(start, quarters * 3)
        elif compounding == "simple":
            residual_from = start
        else:
            raise ValueError(f"unknown compounding {compounding!r}")
        days = (maturity - residual_from).days
        amount *= 1 + rate * Decimal(days) / Decimal(365)
        return _round_minor(amount)
