"""Allocation policy settings (Phase 5C, WEALTH-03/04, handbook §18.6).

A draft is validated here before it is stored, so an approved version always loads. Seed v1 is
illustrative and uncalibrated (plan choice R2): the ranking weights are the handbook's example,
caps and horizon limits are placeholders a compliance reviewer must replace, and growth and
shock figures are labelled assumptions, never forecasts. IPO and pre-IPO stay out of
allocations (plan choice R3); the validator refuses a version that changes that.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SEED_LABEL = "Seed v1 (illustrative, uncalibrated; not approved by anyone)"
ALLOCATABLE: tuple[str, ...] = (
    "deposits",
    "debt_funds",
    "hybrid_funds",
    "equity_funds",
    "etfs",
    "direct_equity",
)
RESEARCH_ONLY: tuple[str, ...] = ("ipo", "pre_ipo")
HORIZONS: tuple[str, ...] = ("immediate", "short", "medium", "long", "extended")
Bps = Annotated[int, Field(ge=0, le=10000)]
SignedBps = Annotated[int, Field(ge=-10000, le=10000)]
Liquidity = Literal["daily", "weekly", "monthly", "locked"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Weights(_Strict):
    goal_fit: Bps
    interest: Bps
    diversification: Bps
    evidence: Bps


class Caps(_Strict):
    instrument: Bps
    issuer: Bps
    sector: Bps


class Assumption(_Strict):
    """Annual growth before fees (downside / base / upside) and a one-off stress shock, all in
    basis points. Assumptions for illustration, not forecasts or expected returns."""

    downside: SignedBps
    base: SignedBps
    upside: SignedBps
    shock: Bps


class AllocationSettings(_Strict):
    ranking_weights_bps: Weights
    caps_bps: Caps
    min_holdings: Annotated[int, Field(ge=1, le=20)]
    top_candidates: Annotated[int, Field(ge=1, le=20)]
    terms_max_age_days: Annotated[int, Field(ge=1, le=1830)]
    risky_share_max_bps: dict[str, Bps]
    liquidity_allowed: dict[str, list[Liquidity]]
    suited_horizons: dict[str, list[str]]
    assumptions_bps: dict[str, Assumption]
    interest_values_bps: dict[Literal["interested", "unsure", "not_interested"], Bps]

    @model_validator(mode="after")
    def _consistent(self) -> AllocationSettings:
        w = self.ranking_weights_bps
        if w.goal_fit + w.interest + w.diversification + w.evidence != 10000:
            raise ValueError("ranking weights must sum to 10000 bps")
        if set(self.risky_share_max_bps) != set(HORIZONS):
            raise ValueError("risky_share_max_bps must list exactly: " + ", ".join(HORIZONS))
        if self.risky_share_max_bps["immediate"] != 0:
            raise ValueError("immediate needs stay in deposits (risky share 0)")
        if set(self.liquidity_allowed) != set(HORIZONS):
            raise ValueError("liquidity_allowed must list exactly: " + ", ".join(HORIZONS))
        if any("locked" in v for v in self.liquidity_allowed.values()):
            raise ValueError("locked instruments are never allocated")
        if set(self.assumptions_bps) != set(ALLOCATABLE):
            raise ValueError("assumptions_bps must list exactly: " + ", ".join(ALLOCATABLE))
        return self

    @model_validator(mode="after")
    def _families(self) -> AllocationSettings:
        for family, a in self.assumptions_bps.items():
            if not a.downside <= a.base <= a.upside:
                raise ValueError(f"{family}: downside <= base <= upside")
        if self.assumptions_bps["deposits"].shock != 0:
            raise ValueError("deposits carry no market shock in this model")
        unknown = set(self.suited_horizons) - set(ALLOCATABLE)
        if unknown:
            raise ValueError(
                "suited_horizons names families that cannot be allocated: "
                + ", ".join(sorted(unknown))
            )
        for family, bands in self.suited_horizons.items():
            if set(bands) - set(HORIZONS):
                raise ValueError(f"{family}: unknown horizon band")
        c = self.caps_bps
        if c.instrument == 0 or c.issuer == 0 or c.sector == 0:
            raise ValueError("caps must be above zero")
        if self.top_candidates < self.min_holdings:
            raise ValueError("top_candidates must be >= min_holdings")
        return self


SEED_SETTINGS: dict[str, Any] = {
    "ranking_weights_bps": {
        "goal_fit": 3000,
        "interest": 2500,
        "diversification": 2500,
        "evidence": 2000,
    },
    "caps_bps": {"instrument": 2000, "issuer": 1000, "sector": 3500},
    "min_holdings": 3,
    "top_candidates": 6,
    "terms_max_age_days": 365,
    "risky_share_max_bps": {
        "immediate": 0,
        "short": 3000,
        "medium": 7000,
        "long": 10000,
        "extended": 10000,
    },
    "liquidity_allowed": {
        "immediate": [],
        "short": ["daily", "weekly"],
        "medium": ["daily", "weekly", "monthly"],
        "long": ["daily", "weekly", "monthly"],
        "extended": ["daily", "weekly", "monthly"],
    },
    "suited_horizons": {
        "deposits": ["immediate", "short"],
        "debt_funds": ["short", "medium"],
        "hybrid_funds": ["medium", "long"],
        "equity_funds": ["medium", "long", "extended"],
        "etfs": ["medium", "long", "extended"],
        "direct_equity": ["long", "extended"],
    },
    "assumptions_bps": {
        "deposits": {"downside": 300, "base": 500, "upside": 600, "shock": 0},
        "debt_funds": {"downside": 200, "base": 600, "upside": 800, "shock": 500},
        "hybrid_funds": {"downside": 0, "base": 800, "upside": 1200, "shock": 2000},
        "equity_funds": {"downside": -300, "base": 1000, "upside": 1500, "shock": 3500},
        "etfs": {"downside": -300, "base": 1000, "upside": 1500, "shock": 3500},
        "direct_equity": {"downside": -800, "base": 1000, "upside": 2000, "shock": 5000},
    },
    "interest_values_bps": {"interested": 10000, "unsure": 5000, "not_interested": 0},
}


def validate_settings(raw: dict[str, Any]) -> dict[str, Any]:
    """The settings as stored (JSON-safe); raises pydantic.ValidationError or ValueError."""
    return AllocationSettings.model_validate(raw).model_dump(mode="json")


def seed_settings() -> dict[str, Any]:
    return validate_settings(SEED_SETTINGS)
