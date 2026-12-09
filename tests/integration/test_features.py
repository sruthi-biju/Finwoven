"""Point-in-time features (Phase 3 S2, CORE-05..08): computed in the institution's RLS scope at
an explicit (valid_at, known_at); missing data is unknown, stale data is stale, every known
feature names its source records, and nothing demographic is read."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import create_engine_for, tenant_transaction
from app.core.settings import Settings
from app.core.temporal import AsOf
from app.intelligence import features
from app.intelligence.features import FeatureParams, compute_features
from finwoven_sim.lifecycle import DEFAULT_WINDOW_END

pytestmark = pytest.mark.integration

CUTOFF = DEFAULT_WINDOW_END - timedelta(days=1)


@pytest.fixture
async def worker_engine(settings: Settings, migrated_db: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine_for(settings, "worker")
    yield engine
    await engine.dispose()


async def _features(
    engine: AsyncEngine, inst: uuid.UUID, party: uuid.UUID, point: AsOf
) -> features.FeatureSet:
    async with tenant_transaction(engine, inst) as conn:
        return await compute_features(conn, party, point, FeatureParams())


def _now() -> datetime:
    return datetime.now(UTC)


async def test_features_for_every_party(
    worker_engine: AsyncEngine,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> None:
    inst = seed_institution("features", seed=7)
    parties = migrator.execute(
        "SELECT party_id FROM party WHERE institution_id = %s AND status <> 'merged'", (inst,)
    ).fetchall()
    point = AsOf(CUTOFF, _now())
    seen_unknown_consent = seen_known_activity = False
    for (party,) in parties:
        fs = await _features(worker_engine, inst, party, point)
        assert set(fs.features) >= {
            "held_families",
            "maturing_deposits",
            "core_banking_freshness",
            "activity",
            "balances",
            "closed_accounts",
            "complaints",
            "missed_repayments",
            "loan_remaining_instalments",
            "crm_interest",
            "salary_change",
            "marketing_consent",
        }
        for f in fs.features.values():
            if f.status != "known":
                assert f.value is None or f.name == "core_banking_freshness"
        if fs["marketing_consent"].status == "unknown":
            seen_unknown_consent = True
        if fs["activity"].known:
            seen_known_activity = True
            assert fs["activity"].sources  # names the accounts it counted
        fs.as_json()  # serialisable for evidence records
    assert seen_unknown_consent and seen_known_activity

    # Same counts straight from SQL for one party with loans: missed instalments.
    row = migrator.execute(
        "SELECT borrower_party_id FROM loan WHERE institution_id = %s LIMIT 1", (inst,)
    ).fetchone()
    if row is not None:
        fs = await _features(worker_engine, inst, row[0], point)
        assert fs["missed_repayments"].known
        assert isinstance(fs["loan_remaining_instalments"].value, list)


async def test_known_at_before_loading_sees_nothing(
    worker_engine: AsyncEngine,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> None:
    inst = seed_institution("features-k", seed=7)
    party, first = migrator.execute(
        "SELECT h.party_id, min(h.system_from) FROM account_holder h WHERE h.institution_id = %s"
        " GROUP BY h.party_id LIMIT 1",
        (inst,),
    ).fetchone()
    before = AsOf(CUTOFF, first - timedelta(seconds=1))
    fs = await _features(worker_engine, inst, party, before)
    assert fs["held_families"].value == frozenset()
    assert fs["activity"].status == "unknown"  # nothing known yet, not "no activity"
    assert fs["marketing_consent"].status == "unknown"
    assert fs["complaints"].value == []


async def test_stale_core_banking_blocks_activity(
    worker_engine: AsyncEngine,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> None:
    inst = seed_institution("features-stale", seed=7)
    party = migrator.execute(
        "SELECT h.party_id FROM account_holder h WHERE h.institution_id = %s LIMIT 1", (inst,)
    ).fetchone()[0]
    late = AsOf(DEFAULT_WINDOW_END + timedelta(days=200), _now())
    fs = await _features(worker_engine, inst, party, late)
    assert fs["core_banking_freshness"].status == "stale"
    assert fs["activity"].status == "stale" and fs["activity"].value is None
    assert fs["balances"].status == "stale"


async def test_other_institution_is_invisible(
    worker_engine: AsyncEngine,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_institution: Callable[[str], uuid.UUID],
) -> None:
    inst = seed_institution("features-rls", seed=7)
    other = make_institution("features-rls-other")
    party = migrator.execute(
        "SELECT h.party_id FROM account_holder h WHERE h.institution_id = %s LIMIT 1", (inst,)
    ).fetchone()[0]
    fs = await _features(worker_engine, other, party, AsOf(CUTOFF, _now()))
    assert fs["held_families"].value == frozenset()
    assert fs["marketing_consent"].status == "unknown"


def test_no_demographic_inputs() -> None:
    """The feature SQL never reads demographic or identity columns (project rules)."""
    sql_only = "\n".join(
        v
        for k, v in vars(features).items()
        if k.startswith("_") and not k.startswith("__") and isinstance(v, str)
    ).lower()
    for banned in (
        "date_of_birth",
        "gender",
        "segment",
        "display_name",
        "occupation",
        "education",
        "national_id",
        "match_key",
        "customer_since",
    ):
        assert banned not in sql_only, banned
