"""Sector research calculations and contracts (Phase 5B, WEALTH-02)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.market_intelligence.contracts import EventPayload, MetricPayload
from app.market_intelligence.dossier import cagr, in_force, sentiment_index_bps


def _pt(year: int, value: str, months: int = 12) -> dict[str, Any]:
    end_month = 1 + months % 12
    end = date(year + months // 12, end_month, 1)
    return {"period_start": date(year, 1, 1), "period_end": end, "value": Decimal(value)}


def test_cagr_exact_and_labelled() -> None:
    g = cagr(_pt(2019, "100"), _pt(2023, "146.41"))  # 10% a year over 4 years
    assert g["value_bps"] == 1000 and g["years"] == "4"
    assert "not an investor return" in g["label"]


@pytest.mark.parametrize(
    ("a", "b", "reason"),
    [
        (_pt(2019, "0"), _pt(2023, "5"), "positive"),
        (_pt(2019, "-3"), _pt(2023, "5"), "positive"),
        (_pt(2019, "10", months=6), _pt(2023, "20"), "period lengths"),
        (_pt(2023, "10"), _pt(2023, "20"), "different periods"),
    ],
)
def test_cagr_refuses_incomparable(a: dict[str, Any], b: dict[str, Any], reason: str) -> None:
    g = cagr(a, b)
    assert g["value_bps"] is None and reason in g["reason"]


def test_sentiment_index() -> None:
    assert sentiment_index_bps(30, 10, 80) == 2500
    assert sentiment_index_bps(10, 30, 80) == -2500
    assert sentiment_index_bps(0, 0, 0) is None
    assert sentiment_index_bps(1, 0, 3) == 3333


def _event(stage: str, eff: date | None, kind: str = "policy") -> dict[str, Any]:
    return {"event_type": kind, "stage": stage, "effective_on": eff}


def test_policy_in_force_rules() -> None:
    today = date(2026, 6, 1)
    assert not in_force(_event("proposed", None), today)
    assert not in_force(_event("announced", None), today)
    assert not in_force(_event("withdrawn", None), today)
    assert not in_force(_event("enacted", date(2026, 9, 1)), today)
    assert in_force(_event("enacted", date(2026, 6, 1)), today)
    assert in_force(_event("effective", None), today)
    assert not in_force(_event("commercial_deployment", None, "technology"), today)


BASE = {
    "metric_key": "s:m:1",
    "sector_key": "s",
    "metric_name": "Output",
    "definition": "d",
    "geography": "Synthetic",
    "unit": "percent",
    "value": "5",
}


def test_contracts_reject_fabricated_or_incomplete_values() -> None:
    issued = datetime(2026, 1, 2, tzinfo=UTC)
    ok = {
        **BASE,
        "kind": "forecast",
        "issued_at": issued,
        "target_start": "2026-01-01",
        "target_end": "2030-01-01",
        "assumptions": "stated",
    }
    MetricPayload.model_validate(ok)
    bad = [
        {**ok, "assumptions": None},  # a forecast with no assumptions
        {**ok, "assumptions": "  "},
        {**ok, "issued_at": "2026-01-02T00:00:00"},  # naive time
        {**ok, "value": "NaN"},
        {**ok, "value_low": "9", "value_high": "1"},
        {**ok, "unit": "currency_minor"},  # money without a currency
        {
            **BASE,
            "kind": "historical",
            "period_start": "2024-01-01",
            "period_end": "2025-01-01",
            "released_on": "2024-06-01",
        },  # released before the period ended
        {**ok, "extra": 1},
    ]
    for payload in bad:
        with pytest.raises(ValidationError):
            MetricPayload.model_validate(payload)


def test_event_stage_must_match_type() -> None:
    base = {
        "event_key": "e",
        "sector_key": "s",
        "event_type": "policy",
        "title": "t",
        "impact_direction": "unknown",
        "impact_horizon": "unknown",
        "impact_confidence": "low",
        "material": False,
    }
    EventPayload.model_validate({**base, "stage": "proposed"})
    with pytest.raises(ValidationError):
        EventPayload.model_validate({**base, "stage": "prototype"})
    with pytest.raises(ValidationError):
        EventPayload.model_validate({**base, "event_type": "technology", "stage": "enacted"})
