"""Demographic counterfactual suite for wealth (Phase 5E, handbook §18 "Fairness", WEALTH-01..06).

1. Static: wealth, suitability, education and research code reads no personal attribute (name,
   segment, tenure, birth date, gender, occupation, identity keys). Docstrings and comments may
   name them to say they are excluded; code may not.
2. Counterfactual: two customers with different names, segments and tenure but the same consent,
   fact-find, goal and answers get the same readiness, comparison, scenario, plan content and
   tool outputs; changing one customer's personal attributes changes none of them.
Synthetic data only."""

from __future__ import annotations

import ast
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient

from app.core.settings import Settings
from app.devtools.seed_users import ensure_default_wealth
from app.market_intelligence.loader import load
from finwoven_sim.research import feed
from integration.test_wealth_api import _complete_profile, _login, _post

ROOT = Path(__file__).resolve().parents[2] / "backend" / "app"
WEALTH_PACKAGES = ("wealth", "suitability", "education", "market_intelligence")
FORBIDDEN = re.compile(
    r"\b(display_name|segment|customer_since|gender|sex|occupation|date_of_birth|dob|birth"
    r"|age|national_id|identity_key|key_hash|nationality|religion|marital)\b",
    re.IGNORECASE,
)
AMOUNT = 400_000_01


def _code_strings(source: str) -> list[str]:
    """Identifiers, attribute names and string constants of a module, without docstrings."""
    tree = ast.parse(source)
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            out.append(node.id)
        elif isinstance(node, ast.Attribute):
            out.append(node.attr)
        elif isinstance(node, ast.arg):
            out.append(node.arg)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ):
            out.append(node.value)
    return out


def test_wealth_code_reads_no_personal_attributes() -> None:
    hits = []
    files = [f for pkg in WEALTH_PACKAGES for f in sorted((ROOT / pkg).rglob("*.py"))]
    assert len(files) >= 10
    for f in files:
        for s in _code_strings(f.read_text(encoding="utf-8")):
            m = FORBIDDEN.search(s)
            if m:
                hits.append(f"{f.relative_to(ROOT)}: {m.group(0)!r} in {s[:60]!r}")
    assert hits == []


# ---------------------------------------------------------------- counterfactual


@pytest.fixture
def pair(
    settings: Settings,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> dict[str, Any]:
    inst = seed_institution("fair", seed=23)
    ensure_default_wealth(migrator, inst)
    catalog, deliveries = feed(datetime.now(UTC).date(), 42)
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        for delivery in deliveries:
            load(conn, inst, delivery, catalog)
    rows = migrator.execute(
        "SELECT p.party_key FROM party p JOIN rm_assignment a"
        " ON a.institution_id = p.institution_id AND a.party_id = p.party_id"
        " AND a.system_to IS NULL AND a.valid_to IS NULL"
        " WHERE p.institution_id = %s AND p.party_kind = 'person'"
        " AND NOT EXISTS (SELECT 1 FROM party_merge m WHERE m.merged_party_id = p.party_id"
        "                 AND m.system_to IS NULL)"
        " AND NOT EXISTS (SELECT 1 FROM wealth_holding w WHERE w.investor_party_id = p.party_id)"
        " ORDER BY p.party_key LIMIT 2",
        (inst,),
    ).fetchall()
    assert len(rows) == 2
    keys = [r[0] for r in rows]
    # Make the two customers differ in every personal attribute the platform stores.
    migrator.execute(
        "UPDATE party SET display_name = 'Person A (synthetic)', segment = 'mass',"
        " customer_since = DATE '2024-03-01' WHERE institution_id = %s AND party_key = %s",
        (inst, keys[0]),
    )
    migrator.execute(
        "UPDATE party SET display_name = 'Person B (synthetic)', segment = 'private',"
        " customer_since = DATE '1999-07-01' WHERE institution_id = %s AND party_key = %s",
        (inst, keys[1]),
    )
    rms = {k: make_user(inst, "rm", rm_key=rm_of(inst, k)[0]) for k in keys}
    return {"inst": inst, "keys": keys, "rms": rms, "adviser": make_user(inst, "adviser")}


def _strip(value: Any) -> Any:
    """Drop ids, keys and timestamps that legitimately differ between customers."""
    drop = {
        "customer_id",
        "goal_key",
        "scenario_id",
        "plan_id",
        "readiness_result_id",
        "result_id",
        "computed_at",
        "created_at",
        "evidence",
        "evidence_ids",
        "cutoff",
        "known_at",
    }
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items() if k not in drop}
    if isinstance(value, list):
        return [_strip(v) for v in value]
    return value


async def _pipeline(client: AsyncClient, rm: dict[str, object], key: str) -> dict[str, Any]:
    h = await _login(client, rm)
    base = f"/api/v1/customers/{key}/wealth"
    await _complete_profile(client, h, base)
    goal = (await client.get(f"{base}/profile")).json()["goals"][0]["goal_key"]
    readiness = await client.post(f"{base}/readiness", headers=h)
    assert readiness.status_code == 201, readiness.text
    cands = await client.get(f"{base}/candidates", params={"goal_key": goal})
    assert cands.status_code == 200, cands.text
    sc = await client.post(
        f"{base}/scenarios", json={"goal_key": goal, "amount_minor": AMOUNT}, headers=h
    )
    assert sc.status_code == 201 and sc.json()["status"] == "feasible", sc.text
    r = await _post(
        client,
        h,
        f"{base}/plans",
        {"scenario_id": sc.json()["scenario_id"], "follow_up_permitted": False},
    )
    assert r.status_code == 201, r.text
    plan = (await client.get(f"{base}/plans")).json()[0]
    tools = {}
    for name, args in {
        "check_suitability": {},
        "compare_instruments": {"goal_key": goal},
        "simulate_allocation": {"goal_key": goal, "amount_minor": AMOUNT},
        "propose_wealth_discussion": {"goal_key": goal},
    }.items():
        t = await client.post(
            f"/api/v1/tools/wealth/{name}", json={"customer_id": key, **args}, headers=h
        )
        assert t.status_code == 200, (name, t.text)
        tools[name] = t.json()["data"]
    rj = readiness.json()
    return _strip(
        {
            "readiness": {k: rj[k] for k in ("overall", "families", "unknowns")},
            "candidates": cands.json()["candidates"],
            "scenario": {
                k: sc.json()[k]
                for k in ("lines", "horizon", "stress_loss_minor", "loss_budget_minor", "reasons")
            },
            "plan": plan["content"],
            "tools": tools,
        }
    )


@pytest.mark.integration
async def test_wealth_outputs_do_not_depend_on_personal_attributes(
    wealth_client: AsyncClient, pair: dict[str, Any], migrator: psycopg.Connection
) -> None:
    a, b = pair["keys"]
    first = await _pipeline(wealth_client, pair["rms"][a], a)
    second = await _pipeline(wealth_client, pair["rms"][b], b)
    assert first == second

    # Swap A's personal attributes for B's: the same customer gets the same answers.
    migrator.execute(
        "UPDATE party SET display_name = 'Person A renamed (synthetic)', segment = 'private',"
        " customer_since = DATE '1999-07-01' WHERE institution_id = %s AND party_key = %s",
        (pair["inst"], a),
    )
    h = await _login(wealth_client, pair["rms"][a])
    base = f"/api/v1/customers/{a}/wealth"
    goal = (await wealth_client.get(f"{base}/profile")).json()["goals"][0]["goal_key"]
    again = await wealth_client.post(
        "/api/v1/tools/wealth/simulate_allocation",
        json={"customer_id": a, "goal_key": goal, "amount_minor": AMOUNT},
        headers=h,
    )
    assert _strip(again.json()["data"]) == first["tools"]["simulate_allocation"]
