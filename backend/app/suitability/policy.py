"""Validation of suitability policy thresholds (Phase 5A, WEALTH-01).

A draft is checked here before it is stored, so an approved policy always loads into
`engine.Policy`. Every product family must have a rule; pre-IPO stays research-only by default
(handbook §18: pre-IPO is research-only unless a later, separately approved policy says
otherwise), and the checks keep the thresholds internally consistent.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.suitability.engine import FAMILIES, SEED_POLICY

SEED_LABEL = "Seed v1 (illustrative, uncalibrated; not approved by anyone)"
Bps = Annotated[int, Field(ge=0, le=10000)]


class FamilyRuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min_risk: Literal["low", "moderate", "high"]
    min_knowledge: Annotated[int, Field(ge=0, le=2)]
    illiquid: bool
    research_only: bool


class LossBudget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    low: Bps
    moderate: Bps
    high: Bps


class PolicyThresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reserve_months_min: Annotated[Decimal, Field(ge=0, le=60, decimal_places=2)]
    debt_service_max_bps: Bps
    fact_max_age_days: Annotated[int, Field(ge=1, le=1830)]
    capacity_high_reserve_months: Annotated[Decimal, Field(ge=0, le=120, decimal_places=2)]
    capacity_high_debt_service_max_bps: Bps
    loss_budget_share_bps: LossBudget
    families: dict[str, FamilyRuleIn]

    @model_validator(mode="after")
    def _consistent(self) -> PolicyThresholds:
        if set(self.families) != set(FAMILIES):
            raise ValueError("families must list exactly: " + ", ".join(FAMILIES))
        if self.capacity_high_reserve_months < self.reserve_months_min:
            raise ValueError("capacity_high_reserve_months must be >= reserve_months_min")
        if self.capacity_high_debt_service_max_bps > self.debt_service_max_bps:
            raise ValueError("capacity_high_debt_service_max_bps must be <= debt_service_max_bps")
        lb = self.loss_budget_share_bps
        if not lb.low <= lb.moderate <= lb.high:
            raise ValueError("loss budgets must not fall as capacity rises")
        if not self.families["pre_ipo"].research_only:
            raise ValueError("pre_ipo must stay research_only")
        return self


def validate_thresholds(raw: dict[str, Any]) -> dict[str, Any]:
    """The thresholds as stored (JSON-safe); raises pydantic.ValidationError or ValueError."""
    return PolicyThresholds.model_validate(raw).model_dump(mode="json")


def seed_thresholds() -> dict[str, Any]:
    return validate_thresholds(SEED_POLICY)
