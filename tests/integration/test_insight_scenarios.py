"""Scenario matrix for the core engines on loaded simulator data (Phase 3 S8, CORE-05..08).

Every non-merged party of three seeded institutions is computed at five cutoffs and sorted into
scenario labels from its features (maturing deposit, missing consent, do-not-contact, serious
complaint, missed repayment, stale or unknown activity, no signal). Each label has fixed
expectations about candidates, blocks and actions, and every label must occur at least once,
so the matrix covers positive, negative, blocked, missing and stale cases on real loaded rows.

Demographic invariance: changing segment, display name, customer-since and the date-of-birth
match key of every party leaves every engine output unchanged.

These checks show the rules do what they say. They say nothing about how well the rules would
work on real customers (no accuracy claims from synthetic data)."""

from __future__ import annotations

import os
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import create_engine_for, tenant_transaction
from app.core.settings import Settings
from app.core.temporal import AsOf
from app.devtools.seed_users import ensure_default_rule_sets
from app.intelligence import rules, runner
from app.intelligence.runner import Outputs
from finwoven_sim.lifecycle import DEFAULT_WINDOW_END
from finwoven_sim.params import load_params

pytestmark = pytest.mark.integration

CUTOFF = DEFAULT_WINDOW_END - timedelta(days=1)
LABELS = (
    "maturing_deposit",
    "consent_missing",
    "do_not_contact",
    "serious_complaint",
    "missed_repayment",
    "activity_not_known",
    "eligible_candidate",
    "no_signal",
)


@pytest.fixture
async def worker_engine(settings: Settings, migrated_db: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine_for(settings, "worker")
    yield engine
    await engine.dispose()


async def _compute_all(
    engine: AsyncEngine, inst: uuid.UUID, parties: list[uuid.UUID], point: AsOf
) -> dict[uuid.UUID, Outputs]:
    out = {}
    async with tenant_transaction(engine, inst) as conn:
        active = await rules.load_active(conn)
        assert not active.missing
        for party in parties:
            out[party] = await runner.compute(conn, party, point, active)
    return out


def _parties(migrator: psycopg.Connection, inst: uuid.UUID) -> list[uuid.UUID]:
    rows = migrator.execute(
        "SELECT party_id FROM party WHERE institution_id = %s AND status <> 'merged'"
        " ORDER BY party_key",
        (inst,),
    ).fetchall()
    return [r[0] for r in rows]


def _labels(o: Outputs) -> set[str]:
    fs = o.features
    found = set()
    if fs["maturing_deposits"].value:
        found.add("maturing_deposit")
    consent = fs["marketing_consent"]
    if not consent.known:
        found.add("consent_missing")
    elif consent.value["do_not_contact"]:
        found.add("do_not_contact")
    if any(c["serious"] for c in fs["complaints"].value or []):
        found.add("serious_complaint")
    if fs["missed_repayments"].value:
        found.add("missed_repayment")
    if not fs["activity"].known:
        found.add("activity_not_known")
    assert o.opportunity is not None
    if any(c.eligibility == "eligible" for c in o.opportunity.candidates):
        found.add("eligible_candidate")
    if not o.opportunity.candidates and not found:
        found.add("no_signal")
    return found


def _check(o: Outputs, labels: set[str]) -> None:
    assert o.opportunity is not None and o.churn is not None and o.actions is not None
    fs = o.features
    cands = {c.family: c for c in o.opportunity.candidates}
    block_codes = {c.family: {b.code for b in c.blocks} for c in o.opportunity.candidates}
    kinds = [a.kind for a in o.actions.actions]

    # Always: no_action offered exactly once and last; at most max_actions actions.
    assert kinds.count("no_action") == 1 and kinds[-1] == "no_action"
    assert len(kinds) <= rules.NextBestActionRules().max_actions
    # Never: a sales action for a blocked candidate, or a blocked candidate without a reason.
    for c in o.opportunity.candidates:
        assert (c.eligibility == "blocked") == bool(c.blocks)
        assert c.reasons and all(r.evidence or r.code == "deposit_maturing" for r in c.reasons)
    sold = {
        a.title.removeprefix("Discuss ") for a in o.actions.actions if a.kind == "discuss_product"
    }
    assert sold <= {f for f, c in cands.items() if c.eligibility == "eligible"}
    # Churn flag is a tier with its evidence, never a number.
    assert o.churn.tier in ("none", "watch", "attention", "unknown")
    if o.churn.tier in ("watch", "attention"):
        assert o.churn.signals and all(s.evidence for s in o.churn.signals)
        assert o.churn.alternatives  # alternative explanations are always offered

    if "maturing_deposit" in labels:
        assert "term_deposit" in cands
        assert "discuss_maturity" in kinds or "discuss_maturity" in {
            r.text.split(":")[0] for r in o.actions.excluded
        }
    if "consent_missing" in labels:
        assert all("consent_unknown" in b for b in block_codes.values())
        assert "discuss_product" not in kinds
    if "do_not_contact" in labels:
        assert all("do_not_contact" in b for b in block_codes.values())
        assert "discuss_product" not in kinds
    if "serious_complaint" in labels:
        assert all("serious_complaint" in b for b in block_codes.values())
        assert kinds[0] == "resolve_complaint"
    if "missed_repayment" in labels:
        for family in rules.OpportunityRules().credit_families:
            if family in block_codes:
                assert "financial_stress" in block_codes[family]
        assert "service_follow_up" in kinds or "serious_complaint" in labels
    if "activity_not_known" in labels:
        assert fs["activity"].value is None
        assert not any(s.code.startswith("activity") for s in o.churn.signals)
        assert any(u.code.startswith("activity_") for u in o.churn.unknowns)
    if "eligible_candidate" in labels:
        assert fs["marketing_consent"].known
        assert fs["marketing_consent"].value["permitted_channels"]
        assert not any(c["serious"] for c in fs["complaints"].value or [])
    if "no_signal" in labels:
        assert "discuss_product" not in kinds


async def test_scenario_matrix(
    worker_engine: AsyncEngine,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> None:
    seen: Counter[str] = Counter()
    # Two default-rate simulations, plus a labelled stress scenario with many complaints and
    # escalations so that unresolved serious complaints occur at the tiny scale. The stress
    # rates are a test scenario, not a claim about real complaint rates.
    stress = replace(load_params(), complaints_per_year=4.0, p_complaint_escalated=0.6)
    for label, seed, params in (("7", 7, None), ("11", 11, None), ("stress", 7, stress)):
        inst = seed_institution(f"scen-{label}", seed=seed, params=params)
        ensure_default_rule_sets(migrator, inst)
        known = datetime.now(UTC)  # after loading
        for back in (0, 20, 40, 60, 80):  # cutoffs inside the tiny 4-month window
            point = AsOf(CUTOFF - timedelta(days=back), known)
            outputs = await _compute_all(worker_engine, inst, _parties(migrator, inst), point)
            for o in outputs.values():
                labels = _labels(o)
                _check(o, labels)
                seen.update(labels)
    if os.environ.get("FINWOVEN_SCENARIO_REPORT"):
        print(dict(seen))
    missing = [label for label in LABELS if not seen[label]]
    assert not missing, f"scenario labels never produced by the seeds: {missing} ({dict(seen)})"


async def test_stale_cutoff_never_flags_from_activity(
    worker_engine: AsyncEngine,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> None:
    """Long after the last core-banking snapshot, activity and balances are stale: churn is
    'unknown' with the stale inputs listed, not 'attention' from missing movements."""
    inst = seed_institution("scen-stale", seed=7)
    ensure_default_rule_sets(migrator, inst)
    late = AsOf(DEFAULT_WINDOW_END + timedelta(days=200), datetime.now(UTC))
    outputs = await _compute_all(worker_engine, inst, _parties(migrator, inst)[:40], late)
    stale = 0
    for o in outputs.values():
        assert o.churn is not None
        if o.features["core_banking_freshness"].status == "stale":
            stale += 1
            codes = {u.code for u in o.churn.unknowns}
            assert {"activity_stale", "balances_stale"} <= codes
            assert not any(s.code.startswith(("activity", "balance")) for s in o.churn.signals)
            if not o.churn.signals:
                assert o.churn.tier == "unknown"
    assert stale


async def test_demographic_invariance(
    worker_engine: AsyncEngine,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> None:
    """Segment, name, customer-since and date of birth do not change any engine output."""
    inst = seed_institution("scen-invariance", seed=7)
    ensure_default_rule_sets(migrator, inst)
    parties = _parties(migrator, inst)
    point = AsOf(CUTOFF, datetime.now(UTC))
    before = await _compute_all(worker_engine, inst, parties, point)

    migrator.execute(
        "UPDATE party SET"
        " segment = CASE WHEN party_kind = 'person' THEN CASE segment WHEN 'mass' THEN 'private'"
        "   ELSE 'mass' END ELSE segment END,"
        " display_name = 'Renamed ' || left(md5(party_id::text), 8) || ' (synthetic)',"
        " customer_since = COALESCE(customer_since, DATE '2001-01-01') - 3650"
        " WHERE institution_id = %s",
        (inst,),
    )
    changed = migrator.execute(
        "UPDATE match_key SET key_hash = sha256(key_hash || 'shifted'::bytea)"
        " WHERE institution_id = %s AND key_kind = 'date_of_birth' AND system_to IS NULL",
        (inst,),
    ).rowcount
    assert changed > 0

    after = await _compute_all(worker_engine, inst, parties, point)
    for party in parties:
        assert runner.comparable(after[party]) == runner.comparable(before[party]), party
