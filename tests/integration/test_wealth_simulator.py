"""Synthetic wealth fact-finds (Phase 5A S4): coherent with core data, idempotent, and every
injected defect makes the readiness gates abstain for the right reason. Ground truth comes from
sim_truth.wealth_truth, which the app cannot read."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient

from app.core.settings import Settings
from finwoven_sim.wealth import fact_finds

pytestmark = pytest.mark.integration
PURPOSE = {"X-Finwoven-Purpose": "audit_review"}

# Which readiness reason each injected defect must produce (prefix match on the reason).
EXPECTED = {
    "missing_fact": "missing_",
    "stale_fact": "stale_",
    "disputed_fact": "disputed_",
    "consent_withdrawn": "consent_withdrawn",
    "no_consent": "consent_missing",
    "no_questionnaire": "questionnaire_missing",
    "questionnaire_unconfirmed": "questionnaire_unconfirmed",
}


async def _login(client: AsyncClient, user: dict[str, object]) -> dict[str, str]:
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return {"x-csrf-token": str(r.json()["csrf_token"]), **PURPOSE}


async def test_simulated_fact_finds_and_defects(
    settings: Settings,
    wealth_client: AsyncClient,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    inst = seed_institution("wealth-sim", seed=5)
    before = datetime.now(UTC)
    first = fact_finds(settings, inst, seed=5, share=1.0, database=settings.pg_db)
    assert first.created and first.profiles > 5
    again = fact_finds(settings, inst, seed=5, share=1.0, database=settings.pg_db)
    assert not again.created

    truth: list[tuple[Any, ...]] = migrator.execute(
        "SELECT t.party_id, p.party_key, t.defects, t.observed FROM sim_truth.wealth_truth t"
        " JOIN party p ON p.party_id = t.party_id WHERE t.institution_id = %s",
        (inst,),
    ).fetchall()
    assert len(truth) == first.profiles
    assert sum(len(t[2]) for t in truth) > 0, "the seed injected no defects at all"
    # Everything the simulator wrote is labelled as simulated.
    sources = migrator.execute(
        "SELECT DISTINCT source FROM investor_fact WHERE institution_id = %s", (inst,)
    ).fetchall()
    assert sources == [("simulator",)]

    h = await _login(wealth_client, make_user(inst, "compliance"))
    clean = 0
    for _party_id, key, defects, observed in truth:
        base = f"/api/v1/customers/{key}/wealth"
        out = (await wealth_client.post(f"{base}/readiness", headers=h)).json()
        reasons = {r for f in out["families"].values() for r in f["reasons"]}
        for defect in defects:
            if defect in EXPECTED:
                assert any(r.startswith(EXPECTED[defect]) for r in reasons), (key, defect, reasons)
        review = {d for d in defects if d in EXPECTED}
        if review:
            # Abstain: no investment family is READY while an input is missing or unverified.
            assert out["families"]["equity_funds"]["status"] != "READY", (key, defects)
        else:
            clean += 1
        # Coherent with core: income matches what the core data showed.
        prof = (await wealth_client.get(f"{base}/profile", headers=PURPOSE)).json()
        income = [f for f in prof["facts"] if f["fact_type"] == "net_income_monthly"]
        if "missing" not in observed or observed["missing"] != "net_income_monthly":
            assert income and income[0]["amount_minor"] == observed["income_monthly"]
        if "income_corrected" in defects and income:
            # As known before the correction, the customer's (wrong) figure applied.
            old = (
                await wealth_client.get(
                    f"{base}/profile",
                    params={"known_at": (before - timedelta(days=3)).isoformat()},
                    headers=PURPOSE,
                )
            ).json()
            earlier = [f for f in old["facts"] if f["fact_type"] == "net_income_monthly"]
            assert earlier and earlier[0]["amount_minor"] != observed["income_monthly"]
    assert clean > 0


async def test_simulated_education_matches_ground_truth(
    settings: Settings,
    wealth_client: AsyncClient,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    from app.devtools.seed_users import ensure_default_wealth
    from finwoven_sim.education import simulate_education

    inst = seed_institution("educ-sim", seed=7)
    ensure_default_wealth(migrator, inst)
    fact_finds(settings, inst, seed=7, share=1.0, database=settings.pg_db)
    first = simulate_education(migrator, inst, 7)
    assert first.created and first.customers > 5 and first.attempts > 0
    assert not simulate_education(migrator, inst, 7).created

    truth = migrator.execute(
        "SELECT p.party_key, t.pre_correct, t.post_correct, t.defects, t.choice"
        " FROM sim_truth.education_truth t JOIN party p ON p.party_id = t.party_id"
        " WHERE t.institution_id = %s",
        (inst,),
    ).fetchall()
    assert len(truth) == first.customers
    h = await _login(wealth_client, make_user(inst, "compliance"))
    for key, pre, post, defects, choice in truth:
        out = (
            await wealth_client.get(f"/api/v1/customers/{key}/wealth/education", headers=h)
        ).json()
        phases = {a["phase"]: a for a in out["attempts"]}
        assert out["opted_out"] is ("opted_out" in defects)
        if "opted_out" in defects:
            assert out["offered"] == [] and out["attempts"] == [] and out["sessions"] == []
        else:
            assert phases["pre"]["correct"] == pre
            assert phases["pre"]["complete"] is ("incomplete_pre" not in defects)
            assert ("post" in phases) is ("no_post_check" not in defects)
            if post is not None:
                assert phases["post"]["correct"] == post
        assert [c["choice"] for c in out["choices"]][:1] == ([choice] if choice else [])
    rep = (await wealth_client.get("/api/v1/wealth/awareness", headers=h)).json()
    assert rep["participants"] == first.sessions
