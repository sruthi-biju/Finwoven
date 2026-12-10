"""Research feed contracts (Phase 5B, WEALTH-02, handbook §18.5).

A delivery is an envelope (source, record id and version, type, payload, optional excerpt). The
payload is structured data, never an article body. Validation is strict (extra fields refused)
and checks what the handbook asks for: forecasts carry an issue time, a target period and their
assumptions; historical values carry a period and a release date; ranges are ordered; event
stages match the event type. Everything here is untrusted input until it passes.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")]
Text = Annotated[str, Field(min_length=1, max_length=500)]

POLICY_STAGES = ("proposed", "announced", "enacted", "effective", "amended", "withdrawn")
TECH_STAGES = (
    "announcement",
    "prototype",
    "trial",
    "regulatory_approval",
    "commercial_deployment",
    "withdrawn",
)
OTHER_STAGES = ("reported", "confirmed", "withdrawn")
STAGES: dict[str, tuple[str, ...]] = {
    "policy": POLICY_STAGES,
    "technology": TECH_STAGES,
    "corporate": OTHER_STAGES,
    "macro": OTHER_STAGES,
}
# Policy stages that mean the rule applies (from effective_on when given).
IN_FORCE = frozenset({"enacted", "effective", "amended"})


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MetricPayload(_Strict):
    metric_key: Key
    sector_key: Key
    kind: Literal["historical", "forecast", "assumption"]
    metric_name: Annotated[str, Field(min_length=1, max_length=120)]
    definition: Text
    geography: Annotated[str, Field(min_length=2, max_length=60)]
    unit: Literal["currency_minor", "percent", "count", "index", "units"]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    value: Decimal
    value_low: Decimal | None = None
    value_high: Decimal | None = None
    period_start: date | None = None
    period_end: date | None = None
    released_on: date | None = None
    issued_at: datetime | None = None
    target_start: date | None = None
    target_end: date | None = None
    assumptions: Annotated[str, Field(max_length=1000)] | None = None
    method: Annotated[str, Field(max_length=300)] | None = None

    @model_validator(mode="after")
    def _shape(self) -> MetricPayload:
        if (self.unit == "currency_minor") != (self.currency is not None):
            raise ValueError("currency is required exactly when unit is currency_minor")
        if not self.value.is_finite():
            raise ValueError("value must be a finite number")
        low, high = self.value_low, self.value_high
        if low is not None and high is not None and low > high:
            raise ValueError("value_low must not exceed value_high")
        if self.kind == "historical":
            self._historical()
        else:
            self._projection()
        return self

    def _historical(self) -> None:
        if not (self.period_start and self.period_end and self.released_on):
            raise ValueError("historical values need period_start, period_end, released_on")
        if self.period_end <= self.period_start:
            raise ValueError("period_end must be after period_start")
        if self.released_on < self.period_end:
            raise ValueError("a historical value cannot be released before its period ends")

    def _projection(self) -> None:
        if not (self.issued_at and self.target_start and self.target_end):
            raise ValueError(f"{self.kind} values need issued_at, target_start, target_end")
        if self.issued_at.tzinfo is None:
            raise ValueError("issued_at must include a UTC offset")
        if self.target_end <= self.target_start:
            raise ValueError("target_end must be after target_start")
        if not (self.assumptions and self.assumptions.strip()):
            raise ValueError(f"{self.kind} values must state their assumptions")


class EventPayload(_Strict):
    event_key: Key
    sector_key: Key
    issuer_key: Key | None = None
    event_type: Literal["policy", "technology", "corporate", "macro"]
    stage: str
    title: Annotated[str, Field(min_length=1, max_length=200)]
    effective_on: date | None = None
    impact_direction: Literal["positive", "negative", "mixed", "unknown"]
    impact_mechanism: Annotated[str, Field(max_length=500)] | None = None
    impact_horizon: Literal["short", "medium", "long", "unknown"]
    impact_confidence: Literal["low", "medium", "high"]
    counterevidence: Annotated[str, Field(max_length=500)] | None = None
    material: bool

    @model_validator(mode="after")
    def _stage(self) -> EventPayload:
        if self.stage not in STAGES[self.event_type]:
            raise ValueError(f"stage {self.stage!r} is not a {self.event_type} stage")
        return self


class SentimentPayload(_Strict):
    sector_key: Key
    window_start: date
    window_end: date
    positive: Annotated[int, Field(ge=0)]
    neutral: Annotated[int, Field(ge=0)]
    negative: Annotated[int, Field(ge=0)]
    unclassified: Annotated[int, Field(ge=0)]
    distinct_sources: Annotated[int, Field(ge=0)]
    spam_removed: Annotated[int, Field(ge=0)]
    languages: list[Annotated[str, Field(pattern=r"^[a-z]{2,3}$")]] = []
    language_coverage_bps: Annotated[int, Field(ge=0, le=10000)]

    @model_validator(mode="after")
    def _window(self) -> SentimentPayload:
        if self.window_end <= self.window_start:
            raise ValueError("window_end must be after window_start")
        return self


class ClassificationPayload(_Strict):
    issuer_key: Key
    sector_key: Key
    valid_from: date


class TermsPayload(_Strict):
    """Product terms of a catalog instrument (5C). Fees in basis points per year (ongoing) or
    per transaction (entry, exit); a locked instrument names when the lockup ends."""

    instrument_key: Key
    valid_from: date
    reference_code: Key | None = None
    asset_class: Literal["equity", "debt", "hybrid"]
    ongoing_fee_bps: Annotated[int, Field(ge=0, le=1000)]
    entry_fee_bps: Annotated[int, Field(ge=0, le=1000)]
    exit_fee_bps: Annotated[int, Field(ge=0, le=1000)]
    settlement_days: Annotated[int, Field(ge=0, le=3650)]
    liquidity_class: Literal["daily", "weekly", "monthly", "locked"]
    lockup_until: date | None = None
    min_investment_minor: Annotated[int, Field(ge=0)]
    distribution_approved: bool

    @model_validator(mode="after")
    def _lockup(self) -> TermsPayload:
        if self.liquidity_class == "locked" and self.lockup_until is None:
            raise ValueError("a locked instrument needs lockup_until")
        return self


class ExposurePayload(_Strict):
    """Look-through weights of a catalog instrument (5C): sectors and issuers in basis points,
    each set summing to exactly 10000."""

    instrument_key: Key
    valid_from: date
    sectors: dict[Key, Annotated[int, Field(gt=0, le=10000)]]
    issuers: dict[Key, Annotated[int, Field(gt=0, le=10000)]]

    @model_validator(mode="after")
    def _sums(self) -> ExposurePayload:
        if sum(self.sectors.values()) != 10000:
            raise ValueError("sector weights must sum to 10000 bps")
        if self.issuers and sum(self.issuers.values()) != 10000:
            raise ValueError("issuer weights must sum to 10000 bps")
        return self


class PricePayload(_Strict):
    """A dated closing price or fund value (wealth tracking, ADR-076). Exact minor units; the
    source's freshness limit decides whether it may be used for decisions."""

    instrument_key: Key
    price_date: date
    kind: Literal["close", "nav"]
    price_minor: Annotated[int, Field(gt=0, strict=True)]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


class Envelope(_Strict):
    source_key: Key
    source_record_id: Key
    source_version: Annotated[int, Field(ge=1)]
    record_type: Literal[
        "metric", "event", "sentiment", "classification", "terms", "exposure", "price"
    ]
    published_at: datetime
    payload: dict[str, object]
    excerpt: Annotated[str, Field(max_length=300)] | None = None

    @model_validator(mode="after")
    def _utc(self) -> Envelope:
        if self.published_at.tzinfo is None:
            raise ValueError("published_at must include a UTC offset")
        return self


PAYLOADS: dict[str, type[_Strict]] = {
    "metric": MetricPayload,
    "event": EventPayload,
    "sentiment": SentimentPayload,
    "classification": ClassificationPayload,
    "terms": TermsPayload,
    "exposure": ExposurePayload,
    "price": PricePayload,
}


class SourceIn(_Strict):
    source_key: Key
    name: Annotated[str, Field(min_length=1, max_length=200)]
    kind: Literal[
        "regulator",
        "statistics_agency",
        "exchange_filing",
        "licensed_data",
        "news",
        "sentiment_aggregate",
        "owner_reference",
    ]
    rights_note: Text
    excerpts_allowed: bool = False
    synthetic: bool
    verified_note: Annotated[str, Field(max_length=500)] | None = None
    # Days a price from this source may be old and still be used for decisions (wealth
    # tracking). None: never fresh enough (owner reference data, ADR-078).
    freshness_days: Annotated[int, Field(ge=0, le=3650)] | None = None


class SectorIn(_Strict):
    sector_key: Key
    parent_key: Key | None = None
    name: Annotated[str, Field(min_length=1, max_length=120)]
    description: Annotated[str, Field(max_length=500)] | None = None
    synthetic: bool


class IssuerIn(_Strict):
    issuer_key: Key
    name: Annotated[str, Field(min_length=1, max_length=200)]
    listed: bool
    synthetic: bool


class InstrumentIn(_Strict):
    instrument_key: Key
    issuer_key: Key | None = None
    name: Annotated[str, Field(min_length=1, max_length=200)]
    family: Literal["direct_equity", "ipo", "mutual_fund", "etf", "pre_ipo"]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    synthetic: bool


class Catalog(_Strict):
    """Reference data delivered with a feed: sources, sectors, issuers, instruments."""

    sources: list[SourceIn] = []
    sectors: list[SectorIn] = []
    issuers: list[IssuerIn] = []
    instruments: list[InstrumentIn] = []
