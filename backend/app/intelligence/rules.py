"""Versioned rule thresholds for the core intelligence engines (Phase 3 S1, handbook §8).

Every number here is configuration, not code: a rule set version stores its thresholds as JSON
in `rule_set`, validated by the models below. The defaults are the seed's v1 and are
ILLUSTRATIVE AND UNCALIBRATED (handbook §8: "Thresholds are illustrative until calibrated").
They are not anyone's approval and say nothing about real customers.

Ratios are Decimal so that comparisons are exact and reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.intelligence.features import FeatureParams

Engine = Literal["opportunity", "churn", "needs", "next_best_action"]
ENGINES: Final[tuple[Engine, ...]] = ("opportunity", "churn", "needs", "next_best_action")
ProductFamily = Literal[
    "current_account", "savings_account", "term_deposit", "loan", "card", "wealth", "insurance"
]
ActionKind = Literal[
    "resolve_complaint",
    "service_follow_up",
    "retention_conversation",
    "discuss_maturity",
    "discuss_product",
    "confirm_need",
    "no_action",
]

Days = Annotated[int, Field(ge=1, le=730)]
Ratio = Annotated[Decimal, Field(ge=0, le=1, max_digits=6, decimal_places=4)]
SEED_LABEL: Final = "v1 seed: illustrative, uncalibrated thresholds (synthetic data only)"


class _Rules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    # Inputs older than this (relative to the cutoff) are stale and block what depends on them.
    stale_after_days: Days = 45


class OpportunityRules(_Rules):
    maturity_window_days: Days = 30
    interest_lookback_days: Days = 180
    # Families that put the customer in debt: never suggested to customers showing stress.
    credit_families: tuple[ProductFamily, ...] = ("loan", "card")
    # A serious unresolved complaint defers every sales suggestion (service first).
    defer_sales_on_serious_complaint: bool = True
    # Financial stress: an instalment not paid within the grace days, in the lookback.
    stress_lookback_days: Days = 90
    arrears_grace_days: Annotated[int, Field(ge=0, le=60)] = 5


class ChurnRules(_Rules):
    window_days: Days = 90
    # Activity decline: transactions in the last window below this share of the previous window.
    activity_drop_ratio: Ratio = Decimal("0.5")
    # Fewer transactions than this in the previous window: too little history -> unknown.
    min_prior_transactions: Annotated[int, Field(ge=1, le=10_000)] = 10
    # Balance outflow: end-of-window balance below this share of the start (all deposit accounts).
    balance_drop_ratio: Ratio = Decimal("0.5")
    complaint_lookback_days: Days = 180
    repeated_complaints: Annotated[int, Field(ge=2, le=50)] = 2
    closure_lookback_days: Days = 180
    # Signals needed for each tier ("attention" >= watch).
    watch_signals: Annotated[int, Field(ge=1, le=5)] = 1
    attention_signals: Annotated[int, Field(ge=1, le=5)] = 2


class NeedsRules(_Rules):
    interest_lookback_days: Days = 180
    maturity_window_days: Days = 30
    # Verified salary change of at least this share (up or down) between consecutive versions.
    salary_change_ratio: Ratio = Decimal("0.2")
    salary_change_lookback_days: Days = 180
    # Loan close to payoff: this many scheduled instalments or fewer remain.
    loan_payoff_instalments: Annotated[int, Field(ge=1, le=24)] = 3


class NextBestActionRules(_Rules):
    # Fixed priority order (first = highest). "no_action" is always offered, last by default.
    priority: tuple[ActionKind, ...] = (
        "resolve_complaint",
        "service_follow_up",
        "retention_conversation",
        "discuss_maturity",
        "confirm_need",
        "discuss_product",
        "no_action",
    )
    max_actions: Annotated[int, Field(ge=1, le=20)] = 5


RULE_MODELS: Final[dict[str, type[_Rules]]] = {
    "opportunity": OpportunityRules,
    "churn": ChurnRules,
    "needs": NeedsRules,
    "next_best_action": NextBestActionRules,
}


def validate_thresholds(engine: str, thresholds: dict[str, object]) -> _Rules:
    """Parse thresholds for an engine; raises pydantic.ValidationError on anything unknown."""
    model = RULE_MODELS[engine]
    rules = model.model_validate(thresholds)
    if isinstance(rules, ChurnRules) and rules.attention_signals < rules.watch_signals:
        raise ValueError("attention_signals must be >= watch_signals")
    if isinstance(rules, NextBestActionRules):
        if "no_action" not in rules.priority:
            raise ValueError("priority must include no_action (no-action is always valid)")
        if len(set(rules.priority)) != len(rules.priority):
            raise ValueError("priority must not repeat an action kind")
    return rules


def default_thresholds(engine: str) -> dict[str, object]:
    """The seed's v1 thresholds as JSON-ready values."""
    result: dict[str, object] = RULE_MODELS[engine]().model_dump(mode="json")
    return result


def feature_params(active: dict[str, _Rules]) -> FeatureParams:
    """Windows for app.intelligence.features from the approved rule sets of each engine."""
    o = active["opportunity"]
    c = active["churn"]
    n = active["needs"]
    assert isinstance(o, OpportunityRules)
    assert isinstance(c, ChurnRules)
    assert isinstance(n, NeedsRules)
    return FeatureParams(
        activity_window_days=c.window_days,
        min_prior_transactions=c.min_prior_transactions,
        complaint_lookback_days=c.complaint_lookback_days,
        closure_lookback_days=c.closure_lookback_days,
        interest_lookback_days=max(o.interest_lookback_days, n.interest_lookback_days),
        maturity_window_days=max(o.maturity_window_days, n.maturity_window_days),
        salary_lookback_days=n.salary_change_lookback_days,
        stress_lookback_days=o.stress_lookback_days,
        arrears_grace_days=o.arrears_grace_days,
        stale_after_days=min(r.stale_after_days for r in active.values()),
    )


@dataclass(frozen=True)
class ActiveRules:
    """The approved version of each engine's rules, with ids for evidence records."""

    rules: dict[str, _Rules]
    rule_set_ids: dict[str, int]
    versions: dict[str, int]

    @property
    def missing(self) -> list[str]:
        return [e for e in ENGINES if e not in self.rules]


async def load_active(conn: AsyncConnection) -> ActiveRules:
    """Approved rule sets in the caller's RLS scope. An engine without an approved version is
    listed in `missing`; it does not run (no hidden defaults)."""
    rows = (
        await conn.execute(
            text(
                "SELECT rule_set_id, engine, version, thresholds FROM rule_set"
                " WHERE status = 'approved'"
            )
        )
    ).all()
    parsed = {r.engine: validate_thresholds(r.engine, r.thresholds) for r in rows}
    return ActiveRules(
        parsed,
        {r.engine: r.rule_set_id for r in rows},
        {r.engine: r.version for r in rows},
    )
