"""Awareness and informed-choice metrics (WEALTH-05, handbook §18.8). Pure functions.

Rules the tests hold this module to:
- Knowledge score = 100 x correct / answered. Nothing answered -> None (unknown), never 0.
  Fewer answered than asked -> flagged incomplete.
- Awareness gain counts only paired customers (a pre-check followed by a post-check); the
  report gives paired N plus pre-only and post-only counts, so missingness is visible.
- Interest transitions compare each customer's first and latest answer per sector
  (not interested 0, unsure 1, interested 2); no answer is "unknown", kept apart.
- Informed choice = a complete understanding check (post-check, all answered) recorded before a
  documented voluntary choice. The denominator is customers with education and a recorded
  choice. No action, keeping savings, deferring and declining count like any other choice.
- Cells under the minimum size are suppressed (None), counts included.
These are associations in synthetic data; nothing here says education caused a change.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

INTEREST_LEVEL = {"not_interested": 0, "unsure": 1, "interested": 2}
CHOICES = ("no_action", "keep_saving", "defer", "decline", "discuss_with_adviser")
DISCLAIMER = (
    "Associations in synthetic data, not evidence that education caused any change. Higher"
    " investment is not a goal; no action is a valid outcome."
)


@dataclass(frozen=True)
class Attempt:
    party: str
    phase: str  # pre | post
    total: int
    answered: int
    correct: int
    at: datetime


@dataclass(frozen=True)
class Choice:
    party: str
    choice: str
    voluntary: bool
    at: datetime


PLAN_STATUSES = ("draft", "submitted", "approved", "rejected", "withdrawn")
PLAN_OUTCOMES = ("accepted", "declined", "no_action", "cancelled", "complaint")


def score_bps(correct: int, answered: int) -> int | None:
    """Knowledge score in basis points of 100 (10000 = 100 points), or None if unanswered."""
    if answered == 0:
        return None
    return int((Decimal(correct) * 10000 / answered).quantize(Decimal(1), ROUND_HALF_EVEN))


def points(diff_bps: int) -> str:
    """A score difference in bps of 100 as points with two decimals: 4000 -> "40.00"."""
    sign = "-" if diff_bps < 0 else ""
    v = abs(diff_bps)
    return f"{sign}{v // 100}.{v % 100:02d}"


def complete(a: Attempt) -> bool:
    return a.answered == a.total


def pairs(attempts: list[Attempt]) -> tuple[dict[str, tuple[Attempt, Attempt]], set[str], set[str]]:
    """Per customer: the latest post-check and the latest pre-check before it.
    Returns (paired, pre_only, post_only)."""
    by_party: dict[str, list[Attempt]] = {}
    for a in attempts:
        by_party.setdefault(a.party, []).append(a)
    paired: dict[str, tuple[Attempt, Attempt]] = {}
    pre_only: set[str] = set()
    post_only: set[str] = set()
    for party, rows in by_party.items():
        posts = sorted((a for a in rows if a.phase == "post"), key=lambda a: a.at)
        pres = sorted((a for a in rows if a.phase == "pre"), key=lambda a: a.at)
        post = posts[-1] if posts else None
        pre = None
        if post is not None:
            before = [a for a in pres if a.at < post.at]
            pre = before[-1] if before else None
        if post is not None and pre is not None:
            paired[party] = (pre, post)
        elif post is not None:
            post_only.add(party)
        elif pres:
            pre_only.add(party)
    return paired, pre_only, post_only


def _mean(values: list[int]) -> Decimal | None:
    if not values:
        return None
    return (Decimal(sum(values)) / len(values)).quantize(Decimal("0.01"), ROUND_HALF_EVEN)


def awareness(attempts: list[Attempt]) -> dict[str, Any]:
    """Mean pre, post and gain (points of 100) over paired customers whose both checks have at
    least one answer; unanswered checks are counted as missing, not as zero."""
    paired, pre_only, post_only = pairs(attempts)
    pre_scores, post_scores, gains = [], [], []
    unscored = 0
    incomplete = 0
    for pre, post in paired.values():
        a, b = score_bps(pre.correct, pre.answered), score_bps(post.correct, post.answered)
        if not complete(pre) or not complete(post):
            incomplete += 1
        if a is None or b is None:
            unscored += 1
            continue
        pre_scores.append(a)
        post_scores.append(b)
        gains.append(b - a)

    def pts(v: Decimal | None) -> str | None:
        return None if v is None else str((v / 100).quantize(Decimal("0.01")))

    return {
        "paired_n": len(gains),
        "paired_unscored": unscored,
        "paired_incomplete": incomplete,
        "pre_only": len(pre_only),
        "post_only": len(post_only),
        "mean_pre_points": pts(_mean(pre_scores)),
        "mean_post_points": pts(_mean(post_scores)),
        "mean_gain_points": pts(_mean(gains)),
    }


def interest_transitions(rows: list[tuple[str, str, str, datetime]]) -> dict[str, int]:
    """rows: (party, sector, response, recorded_at). Counts 'first->latest' per customer and
    sector, e.g. 'unsure->interested'. A single answer counts as 'x->x' (no change)."""
    first: dict[tuple[str, str], tuple[datetime, str]] = {}
    last: dict[tuple[str, str], tuple[datetime, str]] = {}
    for party, sector, response, at in rows:
        if response not in INTEREST_LEVEL:
            continue
        k = (party, sector)
        if k not in first or at < first[k][0]:
            first[k] = (at, response)
        if k not in last or at >= last[k][0]:
            last[k] = (at, response)
    out: Counter[str] = Counter(f"{first[k][1]}->{last[k][1]}" for k in first)
    return dict(sorted(out.items()))


def informed_choice(
    attempts: list[Attempt], choices: list[Choice], educated: set[str]
) -> dict[str, Any]:
    """Denominator: customers with at least one education session and a recorded choice.
    Numerator: those whose latest choice is voluntary and comes after a complete post-check."""
    latest: dict[str, Choice] = {}
    for c in choices:
        if c.party in educated and (c.party not in latest or c.at >= latest[c.party].at):
            latest[c.party] = c
    checks: dict[str, list[datetime]] = {}
    for a in attempts:
        if a.phase == "post" and complete(a):
            checks.setdefault(a.party, []).append(a.at)
    informed = [
        p for p, c in latest.items() if c.voluntary and any(at <= c.at for at in checks.get(p, []))
    ]
    mix = Counter(c.choice for c in latest.values())
    return {
        "denominator": len(latest),
        "numerator": len(informed),
        "rate_bps": score_bps(len(informed), len(latest)),
        "choice_mix": {k: mix.get(k, 0) for k in CHOICES},
    }


def plan_outcomes(
    plans: list[tuple[int, str]], outcomes: list[tuple[int, str, datetime]]
) -> dict[str, Any]:
    """Plan review and customer outcomes (5E): counts by status, the approval rate among
    decided plans, and, by each plan's latest outcome, uptake of approved plans, declines, no
    action, cancellations and complaints. Uptake of an approved plan is not proof that the plan
    was suitable or that it caused anything."""
    status = dict(plans)
    latest: dict[int, tuple[datetime, str]] = {}
    for pid, outcome, at in outcomes:
        if pid in status and (pid not in latest or at >= latest[pid][0]):
            latest[pid] = (at, outcome)
    counts = {k: sum(1 for s in status.values() if s == k) for k in PLAN_STATUSES}
    decided = counts["approved"] + counts["rejected"]
    final = {k: sum(1 for _, o in latest.values() if o == k) for k in PLAN_OUTCOMES}
    accepted_approved = sum(
        1 for pid, (_, o) in latest.items() if o == "accepted" and status[pid] == "approved"
    )
    return {
        "plans": len(status),
        **counts,
        "approval_rate_bps": score_bps(counts["approved"], decided),
        "with_outcome": len(latest),
        **final,
        "approved_uptake_bps": score_bps(accepted_approved, counts["approved"]),
        "complaint_rate_bps": score_bps(final["complaint"], len(latest)),
    }


def suppress(report: dict[str, Any], *, n: int, min_cell: int) -> dict[str, Any]:
    """Replace counts and rates under `min_cell` (and everything when the base `n` is under it)
    with None, so small groups cannot be singled out."""

    def walk(v: Any, key: str) -> Any:
        if isinstance(v, dict):
            return {k: walk(x, k) for k, x in v.items()}
        if n < min_cell:
            return None
        if isinstance(v, int) and not isinstance(v, bool) and 0 < v < min_cell:
            if key.endswith("_bps") or key.endswith("_points"):
                return v
            return None
        return v

    return {k: walk(v, k) for k, v in report.items()}
