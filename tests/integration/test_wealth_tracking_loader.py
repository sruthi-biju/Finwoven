"""Broker feed and price loading for wealth tracking (proposed WEALTH-08, ADR-075/076): coverage
quarantine, ownership, exact money, duplicate and conflicting deliveries, corrections that keep
history, and price observations with a currency check. Synthetic data only; provider and
account names are fictional. Behind FINWOVEN_FEATURE_WEALTH (the loaders do not check the flag;
the worker and API do)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from app.market_intelligence.contracts import Catalog, InstrumentIn, IssuerIn, SourceIn
from app.market_intelligence.loader import load as load_research
from app.wealth.broker_feed import load as load_broker
from app.core.settings import Settings

pytestmark = pytest.mark.integration
PUBLISHED = datetime(2024, 5, 18, 10, 0, tzinfo=UTC)


@pytest.fixture
def world(
    settings: Settings,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> dict[str, Any]:
    inst = seed_institution("tracking", seed=5)
    parties = [
        r[0]
        for r in migrator.execute(
            "SELECT p.party_id FROM party p WHERE p.institution_id = %s"
            " AND p.party_kind = 'person' AND NOT EXISTS (SELECT 1 FROM party_merge m"
            " WHERE m.merged_party_id = p.party_id AND m.system_to IS NULL)"
            " ORDER BY p.party_key LIMIT 2",
            (inst,),
        ).fetchall()
    ]
    assert len(parties) == 2
    catalog = Catalog(
        sources=[
            SourceIn(
                source_key="owner-workbook",
                name="Owner-provided reference workbook (test)",
                kind="owner_reference",
                rights_note="Owner-provided, unverified, internal demonstration only.",
                excerpts_allowed=False,
                synthetic=True,
                verified_note="test fixture",
                freshness_days=None,
            )
        ],
        issuers=[IssuerIn(issuer_key="ISS-ATGL", name="Test Gas Ltd", listed=True, synthetic=True)],
        instruments=[
            InstrumentIn(
                instrument_key="ATGL",
                issuer_key="ISS-ATGL",
                name="Test Gas Ltd",
                family="direct_equity",
                currency="INR",
                synthetic=True,
            )
        ],
    )
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        load_research(conn, inst, [], catalog)
    migrator.execute(
        "INSERT INTO broker_coverage (institution_id, party_id, provider_key, account_ref,"
        " ownership_bps, authorised_from, synthetic) VALUES (%s, %s, 'PROV1', 'ACC1', 10000,"
        " '2023-01-01', true)",
        (inst, parties[0]),
    )
    return {"inst": inst, "parties": parties, "settings": settings, "migrator": migrator}


def _env(
    record_id: str, version: int, record_type: str, payload: dict[str, Any], provider: str = "PROV1"
) -> dict[str, Any]:
    return {
        "provider_key": provider,
        "source_record_id": record_id,
        "source_version": version,
        "record_type": record_type,
        "published_at": PUBLISHED.isoformat(),
        "payload": payload,
    }


def _buy(
    record_id: str = "T1", version: int = 1, fees: int = 10_200, **over: Any
) -> dict[str, Any]:
    """A fictional buy of 50 units; the trade key is the record id."""
    payload = {
        "account_ref": "ACC1",
        "trade_key": record_id,
        "instrument_key": "ATGL",
        "side": "buy",
        "trade_date": "2023-02-28",
        "quantity": "50",
        "price_minor": 67_855,
        "fees_minor": fees,
        "tax_minor": 3_850,
        "net_minor": 3_406_800,
        "currency": "INR",
        **over,
    }
    return _env(record_id, version, "trade", payload)


def _run(world: dict[str, Any], envelopes: list[dict[str, Any]]) -> Any:
    with psycopg.connect(world["settings"].pg_conninfo("worker")) as conn:
        return load_broker(conn, world["inst"], envelopes)


def test_trade_loads_once_and_redelivery_is_a_duplicate(world: dict[str, Any]) -> None:
    first = _run(world, [_buy()])
    again = _run(world, [_buy()])
    assert first.accepted == 1 and first.quarantined == 0
    assert again.duplicates == 1 and again.accepted == 0


def test_no_authorised_coverage_is_quarantined(world: dict[str, Any]) -> None:
    res = _run(
        world,
        [_env("T9", 1, "trade", {**_buy()["payload"], "account_ref": "NOPE"}, provider="PROV2")],
    )
    assert res.quarantined == 1
    assert res.reasons["no authorised coverage"] == 1


def test_access_ended_is_quarantined(world: dict[str, Any]) -> None:
    world["migrator"].execute(
        "UPDATE broker_coverage SET authorised_to = '2024-01-01' WHERE provider_key = 'PROV1'"
    )
    res = _run(world, [_buy("T2")])
    assert res.quarantined == 1 and res.reasons["access ended"] == 1


def test_ambiguous_ownership_is_quarantined(world: dict[str, Any]) -> None:
    world["migrator"].execute(
        "INSERT INTO broker_coverage (institution_id, party_id, provider_key, account_ref,"
        " ownership_bps, authorised_from, synthetic) VALUES (%s, %s, 'PROV1', 'ACC1', 5000,"
        " '2023-01-01', true)",
        (world["inst"], world["parties"][1]),
    )
    res = _run(world, [_buy("T3")])
    assert res.quarantined == 1 and res.reasons["ambiguous ownership"] == 1


def test_correction_keeps_history_and_older_versions_are_refused(world: dict[str, Any]) -> None:
    _run(world, [_buy("T4", 1)])
    corrected = _run(world, [_buy("T4", 2, fees=12_000)])
    assert corrected.accepted == 1
    old = _run(world, [_buy("T4", 1, fees=99_999)])
    assert old.rejected == 1
    rows = (
        world["migrator"]
        .execute(
            "SELECT fees_minor, system_to IS NULL FROM broker_trade WHERE institution_id = %s"
            " AND provider_key = 'PROV1' AND trade_key = 'T4' ORDER BY version_id",
            (world["inst"],),
        )
        .fetchall()
    )
    assert rows == [(10_200, False), (12_000, True)]


def test_conflicting_redelivery_is_rejected(world: dict[str, Any]) -> None:
    _run(world, [_buy("T5", 1)])
    res = _run(world, [_buy("T5", 1, fees=1)])
    assert res.rejected == 1 and res.reasons["conflicting redelivery"] == 1


def test_money_must_be_integer_minor_units(world: dict[str, Any]) -> None:
    bad = _buy("T6")
    bad["payload"]["fees_minor"] = 102.5
    res = _run(world, [bad])
    assert res.rejected == 1 and res.reasons["invalid trade"] == 1


def test_income_net_must_match_gross_less_tax(world: dict[str, Any]) -> None:
    payload = {
        "account_ref": "ACC1",
        "income_key": "D1",
        "instrument_key": "ATGL",
        "kind": "dividend",
        "pay_date": "2024-03-05",
        "gross_minor": 5_000,
        "tax_minor": 500,
        "net_minor": 5_000,
        "currency": "INR",
    }
    res = _run(world, [_env("D1", 1, "income", payload)])
    assert res.rejected == 1


def _price(record_id: str, version: int, minor: int, currency: str = "INR") -> dict[str, Any]:
    return {
        "source_key": "owner-workbook",
        "source_record_id": record_id,
        "source_version": version,
        "record_type": "price",
        "published_at": PUBLISHED.isoformat(),
        "payload": {
            "instrument_key": "ATGL",
            "price_date": "2024-05-17",
            "kind": "close",
            "price_minor": minor,
            "currency": currency,
        },
    }


def test_price_correction_closes_the_previous_observation(world: dict[str, Any]) -> None:
    with psycopg.connect(world["settings"].pg_conninfo("worker")) as conn:
        first = load_research(conn, world["inst"], [_price("P1", 1, 91_300)])
        second = load_research(conn, world["inst"], [_price("P1", 2, 91_500)])
    assert first.accepted == 1 and second.accepted == 1
    rows = (
        world["migrator"]
        .execute(
            "SELECT price_minor, system_to IS NULL FROM price_observation"
            " WHERE institution_id = %s AND instrument_key = 'ATGL' ORDER BY observation_id",
            (world["inst"],),
        )
        .fetchall()
    )
    assert rows == [(91_300, False), (91_500, True)]


def test_price_in_another_currency_is_rejected(world: dict[str, Any]) -> None:
    with psycopg.connect(world["settings"].pg_conninfo("worker")) as conn:
        res = load_research(conn, world["inst"], [_price("P2", 1, 1_100, currency="USD")])
    assert res.rejected == 1
    assert res.reasons["price currency differs from the instrument's currency"] == 1


def test_owner_reference_source_is_registered_without_freshness(world: dict[str, Any]) -> None:
    row = (
        world["migrator"]
        .execute(
            "SELECT kind, freshness_days FROM research_source WHERE institution_id = %s"
            " AND source_key = 'owner-workbook'",
            (world["inst"],),
        )
        .fetchone()
    )
    assert row == ("owner_reference", None)
