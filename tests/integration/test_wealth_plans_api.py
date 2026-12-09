"""Wealth 5E API (WEALTH-06, handbook §18.7 steps 6-7): RM plans come only from a feasible,
current scenario; an adviser who is not the author reviews them with every check; stale plans
cannot be submitted, approved or accepted; outcomes create no order or contact; RMs cannot
review and the routes vanish with the flag off. Synthetic data only."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient
from test_allocation_api import _goal_key
from test_wealth_api import _complete_profile, _login, _money, _post

from app.core.settings import Settings
from app.devtools.seed_users import ensure_default_wealth
from app.market_intelligence.loader import load
from finwoven_sim.research import feed

pytestmark = pytest.mark.integration
CHECKS = {"suitability": True, "conflicts": True, "terms": True, "consent": True}


@pytest.fixture
def world(
    settings: Settings,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> dict[str, Any]:
    from datetime import UTC, datetime

    inst = seed_institution("plans", seed=19)
    ensure_default_wealth(migrator, inst)
    catalog, deliveries = feed(datetime.now(UTC).date(), 42)
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        for delivery in deliveries:
            load(conn, inst, delivery, catalog)
    row = migrator.execute(
        "SELECT p.party_key FROM party p JOIN rm_assignment a"
        " ON a.institution_id = p.institution_id AND a.party_id = p.party_id"
        " AND a.system_to IS NULL AND a.valid_to IS NULL"
        " WHERE p.institution_id = %s AND p.party_kind = 'person'"
        " AND NOT EXISTS (SELECT 1 FROM party_merge m WHERE m.merged_party_id = p.party_id"
        "                 AND m.system_to IS NULL)"
        " ORDER BY p.party_key LIMIT 1",
        (inst,),
    ).fetchone()
    assert row is not None
    key = row[0]
    rm_key, _branch = rm_of(inst, key)
    return {
        "inst": inst,
        "key": key,
        "rm": make_user(inst, "rm", rm_key=rm_key),
        "adviser": make_user(inst, "adviser"),
        "compliance": make_user(inst, "compliance"),
    }


async def _plan(client: AsyncClient, h: dict[str, str], base: str) -> dict[str, Any]:
    goal = await _goal_key(client, base)
    r = await client.post(
        f"{base}/scenarios", json={"goal_key": goal, "amount_minor": 400_000_01}, headers=h
    )
    assert r.status_code == 201 and r.json()["status"] == "feasible", r.text
    sc = r.json()["scenario_id"]
    r = await _post(client, h, f"{base}/plans", {"scenario_id": sc, "follow_up_permitted": False})
    assert r.status_code == 201, r.text
    plans = (await client.get(f"{base}/plans")).json()
    assert plans[0]["plan_id"] == r.json()["version_id"]
    return dict(plans[0])


async def test_plan_review_and_outcome_flow(
    wealth_client: AsyncClient, world: dict[str, Any], migrator: psycopg.Connection
) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    await _complete_profile(wealth_client, h, base)
    plan = await _plan(wealth_client, h, base)
    assert plan["status"] == "draft" and plan["stale"] == []
    c = plan["content"]
    assert "not advice" in c["label"]
    assert c["scenario"]["no_new_investment"]["value_minor"] == 400_000_01
    assert any("no new investment" in d for d in c["disclosures"])
    assert c["questions"] and c["evidence"]["scenario_id"] == plan["scenario_id"]
    keys = {b["instrument_key"] for b in c["blocked"]}
    assert "ai-semis-co3-pre" in keys  # pre-IPO stays research-only, with its reasons
    pid = plan["plan_id"]

    # Accepting a draft is refused; the RM cannot review; submit works once.
    r = await _post(wealth_client, h, f"{base}/plans/{pid}/outcomes", {"outcome": "accepted"})
    assert r.status_code == 409
    r = await wealth_client.post(
        f"/api/v1/wealth/plans/{pid}/review",
        json={"decision": "approved", "checks": CHECKS},
        headers=h,
    )
    assert r.status_code == 403
    r = await wealth_client.post(f"{base}/plans/{pid}/submit", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "submitted", r.text
    r = await wealth_client.post(f"{base}/plans/{pid}/submit", headers=h)
    assert r.status_code == 409

    # Adviser: queue, approval needs every check, rejection needs a note.
    ah = await _login(wealth_client, world["adviser"])
    queue = (await wealth_client.get("/api/v1/wealth/plans/review-queue")).json()
    assert [p["plan_id"] for p in queue] == [pid]
    url = f"/api/v1/wealth/plans/{pid}/review"
    r = await wealth_client.post(
        url, json={"decision": "approved", "checks": {**CHECKS, "terms": False}}, headers=ah
    )
    assert r.status_code == 400
    r = await wealth_client.post(url, json={"decision": "rejected", "checks": CHECKS}, headers=ah)
    assert r.status_code == 400
    r = await wealth_client.post(url, json={"decision": "approved", "checks": CHECKS}, headers=ah)
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    assert r.json()["review"]["checks"] == CHECKS
    r = await wealth_client.post(url, json={"decision": "approved", "checks": CHECKS}, headers=ah)
    assert r.status_code == 409
    assert (await wealth_client.get("/api/v1/wealth/plans/review-queue")).json() == []

    # The RM records the outcome; accepting creates nothing else.
    h = await _login(wealth_client, world["rm"])
    before = migrator.execute(
        "SELECT count(*) FROM action_task WHERE institution_id = %s", (world["inst"],)
    ).fetchone()
    r = await _post(wealth_client, h, f"{base}/plans/{pid}/outcomes", {"outcome": "accepted"})
    assert r.status_code == 201, r.text
    assert r.json()["outcomes"][0]["outcome"] == "accepted"
    after = migrator.execute(
        "SELECT count(*) FROM action_task WHERE institution_id = %s", (world["inst"],)
    ).fetchone()
    assert before == after
    actions = {
        a
        for (a,) in migrator.execute(
            "SELECT action FROM audit_event WHERE institution_id = %s AND target_id = %s",
            (world["inst"], str(pid)),
        ).fetchall()
    }
    assert {"wealth.plan.submitted", "wealth.plan.approved"} <= actions
    # One plan is below the minimum cell: the awareness report hides the plan counts.
    report = (await wealth_client.get("/api/v1/wealth/awareness")).json()
    assert report["plans"]["plans"] is None and report["plans"]["accepted"] is None


async def test_stale_plan_is_blocked_and_rebuild_withdraws(
    wealth_client: AsyncClient, world: dict[str, Any]
) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    await _complete_profile(wealth_client, h, base)
    first = await _plan(wealth_client, h, base)
    r = await _post(
        wealth_client, h, f"{base}/facts", _money("essential_expenses_monthly", 101_000_00)
    )
    assert r.status_code == 201, r.text
    listed = (await wealth_client.get(f"{base}/plans")).json()
    assert any(s.startswith("changed:") for s in listed[0]["stale"])
    r = await wealth_client.post(f"{base}/plans/{first['plan_id']}/submit", headers=h)
    assert r.status_code == 409
    # The old scenario cannot become a plan any more either.
    r = await _post(
        wealth_client,
        h,
        f"{base}/plans",
        {"scenario_id": first["scenario_id"], "follow_up_permitted": False},
    )
    assert r.status_code == 409
    second = await _plan(wealth_client, h, base)
    assert second["supersedes"] == first["plan_id"]
    statuses = {
        p["plan_id"]: p["status"] for p in (await wealth_client.get(f"{base}/plans")).json()
    }
    assert statuses[first["plan_id"]] == "withdrawn"
    # Declining or no action is always recordable once submitted.
    r = await wealth_client.post(f"{base}/plans/{second['plan_id']}/submit", headers=h)
    assert r.status_code == 200
    r = await _post(
        wealth_client, h, f"{base}/plans/{second['plan_id']}/outcomes", {"outcome": "no_action"}
    )
    assert r.status_code == 201


async def test_adviser_cannot_review_own_plan_and_flag_off(
    wealth_client: AsyncClient,
    app_client: AsyncClient,
    world: dict[str, Any],
    migrator: psycopg.Connection,
) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    await _complete_profile(wealth_client, h, base)
    plan = await _plan(wealth_client, h, base)
    await wealth_client.post(f"{base}/plans/{plan['plan_id']}/submit", headers=h)
    # Database guard: a review row naming the author as reviewer is refused.
    author = migrator.execute(
        "SELECT created_by FROM wealth_plan WHERE plan_id = %s", (plan["plan_id"],)
    ).fetchone()
    assert author is not None
    with pytest.raises(psycopg.errors.CheckViolation):
        with migrator.transaction():
            migrator.execute(
                "INSERT INTO plan_review (institution_id, plan_id, decision, checks, reviewer,"
                " author) VALUES (%s, %s, 'rejected', '{}', %s, %s)",
                (world["inst"], plan["plan_id"], author[0], author[0]),
            )
    # Compliance has no wealth:review.
    ch = await _login(wealth_client, world["compliance"])
    r = await wealth_client.get("/api/v1/wealth/plans/review-queue")
    assert r.status_code == 403
    r = await wealth_client.post(
        f"/api/v1/wealth/plans/{plan['plan_id']}/review",
        json={"decision": "approved", "checks": CHECKS},
        headers=ch,
    )
    assert r.status_code == 403
    await _login(app_client, world["adviser"])
    assert (await app_client.get("/api/v1/wealth/plans/review-queue")).status_code == 404
    assert (await app_client.get(f"{base}/plans")).status_code == 404


async def test_wealth_tools_read_only_users_only_and_audited(
    wealth_client: AsyncClient,
    app_client: AsyncClient,
    settings: Settings,
    world: dict[str, Any],
    migrator: psycopg.Connection,
) -> None:
    from app.auth import machine_tokens

    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    await _complete_profile(wealth_client, h, base)
    goal = await _goal_key(wealth_client, base)
    tools = (await wealth_client.get("/api/v1/tools/wealth")).json()
    assert {t["name"] for t in tools} == {
        "get_investor_profile",
        "check_suitability",
        "get_goal_constraints",
        "get_sector_dossier",
        "compare_instruments",
        "simulate_allocation",
        "get_education_progress",
        "propose_wealth_discussion",
    }
    assert all(t["args_schema"].get("additionalProperties") is False for t in tools)
    scenarios_before = migrator.execute(
        "SELECT count(*) FROM allocation_scenario WHERE institution_id = %s", (world["inst"],)
    ).fetchone()
    calls: dict[str, dict[str, Any]] = {
        "get_investor_profile": {"customer_id": world["key"]},
        "check_suitability": {"customer_id": world["key"]},
        "get_goal_constraints": {"customer_id": world["key"], "goal_key": goal},
        "compare_instruments": {"customer_id": world["key"], "goal_key": goal},
        "simulate_allocation": {
            "customer_id": world["key"],
            "goal_key": goal,
            "amount_minor": 400_000_01,
        },
        "get_education_progress": {"customer_id": world["key"]},
        "propose_wealth_discussion": {"customer_id": world["key"], "goal_key": goal},
    }
    out = {}
    for name, args in calls.items():
        r = await wealth_client.post(f"/api/v1/tools/wealth/{name}", json=args, headers=h)
        assert r.status_code == 200, (name, r.text)
        out[name] = r.json()
        assert out[name]["evidence_ids"] and out[name]["limitations"], name
    sim = out["simulate_allocation"]["data"]
    assert sim["status"] == "feasible"
    assert sum(ln["amount_minor"] for ln in sim["lines"]) == 400_000_01
    assert out["propose_wealth_discussion"]["data"]["draft"]["status"] == "draft_not_saved"
    assert out["check_suitability"]["data"]["families"]["pre_ipo"]["status"] == "NOT_READY"
    sector = out["get_goal_constraints"]["data"]
    assert sector["horizon"] == "medium" and sector["policy_missing"] is False
    # Nothing written by any tool.
    scenarios_after = migrator.execute(
        "SELECT count(*) FROM allocation_scenario WHERE institution_id = %s", (world["inst"],)
    ).fetchone()
    assert scenarios_before == scenarios_after
    # Free-form arguments are refused (and audited); unknown sector is 404.
    r = await wealth_client.post(
        "/api/v1/tools/wealth/get_investor_profile",
        json={"customer_id": world["key"], "sql": "select 1"},
        headers=h,
    )
    assert r.status_code == 422
    r = await wealth_client.post(
        "/api/v1/tools/wealth/get_sector_dossier", json={"sector_key": "nope"}, headers=h
    )
    assert r.status_code == 404
    audited = migrator.execute(
        "SELECT count(*) FROM audit_event WHERE institution_id = %s AND action = 'tool.call'"
        " AND details ->> 'tool' = 'simulate_allocation'",
        (world["inst"],),
    ).fetchone()
    assert audited is not None and audited[0] == 1
    # Out of scope customer: 404, same as missing.
    r = await wealth_client.post(
        "/api/v1/tools/wealth/get_investor_profile",
        json={"customer_id": "CIF-NOT-THERE"},
        headers=h,
    )
    assert r.status_code == 404

    # Machine clients get no wealth data; the routes vanish with the flag off.
    wealth_client.cookies.clear()
    token = machine_tokens.issue(
        settings,
        institution_id=world["inst"],
        subject="tool-client",
        scopes={"customer:read"},
        minutes=5,
    )
    bearer = {"authorization": f"Bearer {token}"}
    wealth_client.headers.pop("origin", None)
    r = await wealth_client.post(
        "/api/v1/tools/wealth/get_investor_profile",
        json={"customer_id": world["key"]},
        headers=bearer,
    )
    assert r.status_code == 403
    assert (await wealth_client.get("/api/v1/tools/wealth", headers=bearer)).status_code == 403
    await _login(app_client, world["rm"])
    assert (await app_client.get("/api/v1/tools/wealth")).status_code == 404


@pytest.mark.neo4j
async def test_goals_and_plans_reach_the_graph(
    wealth_client: AsyncClient,
    settings: Settings,
    world: dict[str, Any],
    neo4j_available: None,
) -> None:
    from neo4j import WRITE_ACCESS, GraphDatabase

    from app.core.db import create_engine_for
    from app.graph.driver import create_driver
    from app.graph.queries import write_query
    from worker.outbox import process_batch

    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    await _complete_profile(wealth_client, h, base)
    plan = await _plan(wealth_client, h, base)
    driver = create_driver(settings)
    engine = create_engine_for(settings, "worker")
    try:
        for _ in range(50):
            if (await process_batch(engine, driver, settings, "test-plans")).claimed == 0:
                break
        r = await wealth_client.get(f"/api/v1/customers/{world['key']}/graph")
        assert r.status_code == 200, r.text
        nodes = {n["id"]: n for n in r.json()["nodes"]}
        kinds = {e["kind"] for e in r.json()["edges"]}
        assert {"has_goal", "has_plan"} <= kinds
        node = nodes[f"wealth_plan:plan-{plan['plan_id']}"]
        assert node["kind"] == "wealth_plan" and node["status"] == "draft"
        goals = [n for n in nodes.values() if n["kind"] == "goal"]
        assert goals and goals[0]["label"] == "Child's university"
    finally:
        await engine.dispose()
        await driver.close()
        auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
        with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as d:
            with d.session(database=settings.neo4j_database, default_access_mode=WRITE_ACCESS) as s:
                s.run(
                    write_query("test.cleanup_institution"), {"institution_id": str(world["inst"])}
                ).consume()
