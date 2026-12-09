"""Wealth 5C API (WEALTH-03/04, handbook §18.6, §18.12 "Wealth"): declared interest changes the
graph feed and the discussion order but not suitability; the comparison keeps gated instruments
with reasons (research-only, stale terms, stale research, distribution); scenarios sum exactly,
honour caps and the surplus, are stored with their versions, and do not change with personal
attributes. Synthetic data only."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient
from test_wealth_api import _complete_profile, _login, _post

from app.core.settings import Settings
from app.devtools.seed_users import ensure_default_wealth
from app.market_intelligence.loader import load
from finwoven_sim.research import feed

pytestmark = pytest.mark.integration
TODAY = datetime.now(UTC).date()


@pytest.fixture
def world(
    settings: Settings,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> dict[str, Any]:
    inst = seed_institution("alloc", seed=13)
    ensure_default_wealth(migrator, inst)
    catalog, deliveries = feed(TODAY, 42)
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        for delivery in deliveries:
            load(conn, inst, delivery, catalog)
    row = migrator.execute(
        "SELECT p.party_key, p.party_id FROM party p JOIN rm_assignment a"
        " ON a.institution_id = p.institution_id AND a.party_id = p.party_id"
        " AND a.system_to IS NULL AND a.valid_to IS NULL"
        " WHERE p.institution_id = %s AND p.party_kind = 'person'"
        " AND NOT EXISTS (SELECT 1 FROM party_merge m WHERE m.merged_party_id = p.party_id"
        "                 AND m.system_to IS NULL)"
        " ORDER BY p.party_key LIMIT 1",
        (inst,),
    ).fetchone()
    assert row is not None
    key, party_id = row
    rm_key, _branch = rm_of(inst, key)
    return {
        "inst": inst,
        "key": key,
        "party_id": party_id,
        "rm": make_user(inst, "rm", rm_key=rm_key),
        "compliance": make_user(inst, "compliance"),
        "compliance2": make_user(inst, "compliance"),
    }


async def _goal_key(client: AsyncClient, base: str) -> str:
    prof = (await client.get(f"{base}/profile")).json()
    return str(prof["goals"][0]["goal_key"])


def _lines(s: dict[str, Any]) -> list[tuple[str, int, int]]:
    return [(ln["instrument_key"], ln["weight_bps"], ln["amount_minor"]) for ln in s["lines"]]


async def test_interest_needs_consent_and_never_changes_suitability(
    wealth_client: AsyncClient, world: dict[str, Any], migrator: psycopg.Connection
) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    body = {"sector_key": "renewables", "response": "interested", "aspect": "policy_support"}
    r = await _post(wealth_client, h, f"{base}/interests", body)
    assert r.status_code == 409, r.text  # no consent yet
    await _complete_profile(wealth_client, h, base)
    before = (await wealth_client.post(f"{base}/readiness", headers=h)).json()
    goal = await _goal_key(wealth_client, base)
    cmp_before = (await wealth_client.get(f"{base}/candidates", params={"goal_key": goal})).json()

    r = await _post(wealth_client, h, f"{base}/interests", body)
    assert r.status_code == 201, r.text
    assert r.json()["kind"] == "interest"
    bad = await _post(wealth_client, h, f"{base}/interests", {**body, "sector_key": "nope"})
    assert bad.status_code == 400
    r = await _post(
        wealth_client, h, f"{base}/interests", {"sector_key": "ai-semis", "response": "unsure"}
    )
    assert r.status_code == 201
    got = (await wealth_client.get(f"{base}/interests")).json()
    assert {i["sector_key"]: i["response"] for i in got["current"]} == {
        "renewables": "interested",
        "ai-semis": "unsure",
    }
    assert "never used for suitability" in got["note"]

    after = (await wealth_client.post(f"{base}/readiness", headers=h)).json()
    assert after["overall"] == before["overall"]
    assert after["families"] == before["families"]

    # The graph is fed through the outbox (party.changed for this customer).
    events = migrator.execute(
        "SELECT count(*) FROM outbox_event WHERE institution_id = %s"
        " AND event_type = 'party.changed' AND payload->>'party_id' = %s",
        (world["inst"], str(world["party_id"])),
    ).fetchone()
    assert events is not None and events[0] >= 2

    # Interest moves renewables exposure up the discussion order; eligibility is unchanged.
    cmp_after = (await wealth_client.get(f"{base}/candidates", params={"goal_key": goal})).json()

    def eligible(c: dict[str, Any]) -> dict[str, bool]:
        return {x["instrument_key"]: x["eligible"] for x in c["candidates"]}

    assert eligible(cmp_after) == eligible(cmp_before)
    top = next(c for c in cmp_after["candidates"] if c["eligible"])
    assert "renewables" in top["sectors"]
    assert top["components"]["interest"] is not None


async def test_comparison_gates_keep_reasons(
    wealth_client: AsyncClient, world: dict[str, Any]
) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    await _complete_profile(wealth_client, h, base)
    goal = await _goal_key(wealth_client, base)
    r = await wealth_client.get(f"{base}/candidates", params={"goal_key": goal})
    assert r.status_code == 200, r.text
    out = r.json()
    by = {c["instrument_key"]: c for c in out["candidates"]}
    assert "research_only" in by["storage-co3-ipo"]["reasons"]
    assert "research_only" in by["ai-semis-co3-pre"]["reasons"]
    assert "liquidity_horizon_mismatch" in by["ai-semis-co3-pre"]["reasons"]  # locked
    assert "terms_stale" in by["robotics-etf"]["reasons"]
    assert "research_stale:robotics" in by["robotics-fund"]["reasons"]
    assert "distribution_not_approved" in by["cyber-fund"]["reasons"]
    assert "exposure_missing" not in by["infra-etf"]["reasons"]  # the bad redelivery was rejected
    eligible = [c for c in out["candidates"] if c["eligible"]]
    assert len(eligible) >= 3
    # Eligible first, ordered by discussion score.
    scores = [c["score_bps"] for c in eligible]
    assert scores == sorted(scores, reverse=True)
    assert out["policy"]["approval_basis"] == "seed_illustrative"
    assert "not a recommendation" in out["disclaimer"]
    assert (
        await wealth_client.get(f"{base}/candidates", params={"goal_key": "none"})
    ).status_code == 404


async def test_scenario_sums_exactly_is_stored_and_is_invariant(
    wealth_client: AsyncClient, world: dict[str, Any], migrator: psycopg.Connection
) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    await _complete_profile(wealth_client, h, base)
    goal = await _goal_key(wealth_client, base)
    amount = 400_000_01
    r = await wealth_client.post(
        f"{base}/scenarios", json={"goal_key": goal, "amount_minor": amount}, headers=h
    )
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["status"] == "feasible", s["reasons"]
    assert sum(ln["amount_minor"] for ln in s["lines"]) == amount
    assert sum(ln["weight_bps"] for ln in s["lines"]) == 10000
    keys = {ln["instrument_key"] for ln in s["lines"]}
    assert keys.isdisjoint({"storage-co3-ipo", "ai-semis-co3-pre", "robotics-etf", "cyber-fund"})
    caps = s["caps_bps"]
    assert all(
        ln["weight_bps"] <= caps["instrument"] for ln in s["lines"] if ln["family"] != "deposits"
    )
    assert all(v <= caps["sector"] for v in s["sector_exposure_bps"].values())
    assert s["horizon"] == "medium"
    risky = sum(ln["weight_bps"] for ln in s["lines"] if ln["family"] != "deposits")
    assert risky <= 7000
    assert s["stress_loss_minor"] <= s["loss_budget_minor"]
    assert s["no_new_investment"]["value_minor"] == amount
    assert "not advice" in s["label"]

    stored = migrator.execute(
        "SELECT status, inputs, result FROM allocation_scenario WHERE scenario_id = %s",
        (s["scenario_id"],),
    ).fetchone()
    assert stored is not None and stored[0] == "feasible"
    inputs = stored[1]
    assert inputs["allocation_policy_id"] == s["policy"]["policy_id"]
    assert inputs["families"]["pre_ipo"] == "NOT_READY"
    assert set(inputs["terms_versions"]) >= keys - {"deposits"}
    hist = (await wealth_client.get(f"{base}/scenarios")).json()
    assert hist[0]["scenario_id"] == s["scenario_id"] and hist[0]["policy_version"] == 1

    # More than the verified investable surplus: no plan.
    r = await wealth_client.post(
        f"{base}/scenarios", json={"goal_key": goal, "amount_minor": 600_000_00}, headers=h
    )
    assert r.json()["status"] == "infeasible"
    assert r.json()["reasons"] == ["amount_above_investable_surplus"]
    assert r.json()["lines"] == []

    # Personal attributes change, the scenario does not.
    migrator.execute(
        "UPDATE party SET display_name = 'Changed Name (synthetic)', segment = 'mass',"
        " customer_since = DATE '2001-01-01' WHERE institution_id = %s AND party_key = %s",
        (world["inst"], world["key"]),
    )
    again = (
        await wealth_client.post(
            f"{base}/scenarios", json={"goal_key": goal, "amount_minor": amount}, headers=h
        )
    ).json()
    assert _lines(again) == _lines(s)


async def test_allocation_policy_four_eyes_and_flag_off(
    wealth_client: AsyncClient, app_client: AsyncClient, world: dict[str, Any]
) -> None:
    h = await _login(wealth_client, world["compliance"])
    pols = (await wealth_client.get("/api/v1/wealth/allocation-policies")).json()
    settings = pols[0]["settings"]
    bad = {**settings, "liquidity_allowed": {**settings["liquidity_allowed"], "long": ["locked"]}}
    r = await wealth_client.post(
        "/api/v1/wealth/allocation-policies", json={"label": "bad", "settings": bad}, headers=h
    )
    assert r.status_code == 400
    caps = {**settings["caps_bps"], "issuer": 800}
    r = await wealth_client.post(
        "/api/v1/wealth/allocation-policies",
        json={"label": "Tighter issuer cap (test)", "settings": {**settings, "caps_bps": caps}},
        headers=h,
    )
    assert r.status_code == 201, r.text
    draft = r.json()["policy_id"]
    own = await wealth_client.post(
        f"/api/v1/wealth/allocation-policies/{draft}/approve", json={}, headers=h
    )
    assert own.status_code == 403
    h2 = await _login(wealth_client, world["compliance2"])
    ok = await wealth_client.post(
        f"/api/v1/wealth/allocation-policies/{draft}/approve", json={"note": "ok"}, headers=h2
    )
    assert ok.status_code == 200 and ok.json()["status"] == "approved"

    # RMs cannot draft policies; with the flag off every 5C route is 404.
    rm_h = await _login(wealth_client, world["rm"])
    r = await wealth_client.post(
        "/api/v1/wealth/allocation-policies",
        json={"label": "x", "settings": settings},
        headers=rm_h,
    )
    assert r.status_code == 403
    rm_h = await _login(app_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    assert (await app_client.get(f"{base}/interests")).status_code == 404
    assert (await app_client.get(f"{base}/candidates", params={"goal_key": "x"})).status_code == 404
    assert (await app_client.get("/api/v1/wealth/allocation-policies")).status_code == 404
