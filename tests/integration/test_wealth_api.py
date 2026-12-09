"""Wealth 5A API (WEALTH-01, handbook §18.3-18.4): flag, scope and purpose, idempotent writes
with history, bitemporal reads, consent withdrawal, verified facts, policy four eyes, and the
readiness gates stored with the versions they used. Synthetic data only."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient

from app.devtools.seed_users import ensure_default_wealth
from app.suitability.engine import SEED_POLICY

pytestmark = pytest.mark.integration
PURPOSE = {"X-Finwoven-Purpose": "audit_review"}
TODAY = datetime.now(UTC).date()


@pytest.fixture
def world(
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> dict[str, Any]:
    inst = seed_institution("wealth", seed=11)
    ensure_default_wealth(migrator, inst)
    ensure_default_wealth(migrator, inst)  # idempotent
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
        "other_rm": make_user(inst, "rm", rm_key="RM-NOBODY"),
        "compliance": make_user(inst, "compliance"),
        "compliance2": make_user(inst, "compliance"),
    }


async def _login(client: AsyncClient, user: dict[str, object]) -> dict[str, str]:
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return {"x-csrf-token": str(r.json()["csrf_token"])}


_n = 0


def _key() -> str:
    global _n  # noqa: PLW0603 - unique keys within the test run
    _n += 1
    return f"wealth-test-{uuid.uuid4().hex[:8]}-{_n}"


async def _post(
    client: AsyncClient, h: dict[str, str], path: str, body: dict[str, Any], key: str | None = None
) -> Any:
    return await client.post(path, json=body, headers={**h, "Idempotency-Key": key or _key()})


def _money(fact: str, amount: int, **extra: Any) -> dict[str, Any]:
    return {
        "fact_type": fact,
        "amount_minor": amount,
        "currency": "INR",
        "verification_status": "verified",
        "note": "Synthetic salary slip and bank statement checked",
        **extra,
    }


FULL_FACTS = [
    _money("essential_expenses_monthly", 100_000_00),
    _money("emergency_reserve", 1_500_000_00),
    _money("debt_service_monthly", 100_000_00),
    _money("net_income_monthly", 1_000_000_00),
    _money("investable_surplus", 500_000_00),
    {
        "fact_type": "legal_age_verified",
        "flag_value": True,
        "verification_status": "verified",
        "note": "Synthetic KYC record checked",
    },
    {"fact_type": "external_holdings_known", "flag_value": True},
]


async def _complete_profile(client: AsyncClient, h: dict[str, str], base: str) -> None:
    r = await _post(client, h, f"{base}/consent", {"status": "granted"})
    assert r.status_code == 201, r.text
    for fact in FULL_FACTS:
        r = await _post(client, h, f"{base}/facts", fact)
        assert r.status_code == 201, r.text
    r = await _post(
        client,
        h,
        f"{base}/goals",
        {
            "kind": "education",
            "label": "Child's university",
            "target_amount_minor": 2_000_000_00,
            "currency": "INR",
            "target_date": (TODAY + timedelta(days=365 * 5)).isoformat(),
            "priority": 1,
        },
    )
    assert r.status_code == 201, r.text
    q = (await client.get("/api/v1/wealth/questionnaire")).json()
    assert q["status"] == "illustrative" and q["validated"] is False
    answers = dict.fromkeys(("loss_10", "loss_20", "loss_35"), "add_more")
    answers |= {"funds_needed_in_downturn": "no", "gain_vs_loss": "yes"}
    answers |= {qid: "good" for qid in q["questions"] if qid.startswith("knowledge_")}
    r = await _post(
        client,
        h,
        f"{base}/questionnaire",
        {"questionnaire_id": q["questionnaire_id"], "answers": answers, "customer_confirmed": True},
    )
    assert r.status_code == 201, r.text


async def test_flag_off_hides_every_wealth_route(
    app_client: AsyncClient, world: dict[str, Any]
) -> None:
    h = await _login(app_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    assert (await app_client.get(f"{base}/profile")).status_code == 404
    assert (await _post(app_client, h, f"{base}/consent", {"status": "granted"})).status_code == 404
    assert (await app_client.get("/api/v1/wealth/questionnaire")).status_code == 404


async def test_full_profile_readiness_and_stored_result(
    wealth_client: AsyncClient, world: dict[str, Any], migrator: psycopg.Connection
) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    await _complete_profile(wealth_client, h, base)

    prof = (await wealth_client.get(f"{base}/profile")).json()
    assert prof["consent"]["status"] == "granted"
    assert {f["fact_type"] for f in prof["facts"]} == {f["fact_type"] for f in FULL_FACTS}
    assert prof["goals"][0]["horizon"] == "medium"
    assert prof["questionnaire"]["review_due"] > TODAY.isoformat()

    r = await wealth_client.post(f"{base}/readiness", headers=h)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["overall"] == "READY"
    assert out["policy"]["approval_basis"] == "seed_illustrative"
    assert out["capacity"]["band"] == "high" and out["capacity"]["reserve_months"] == "15.00"
    assert out["willingness"]["band"] == "high" and out["willingness"]["validated"] is False
    assert out["families"]["equity_funds"]["status"] == "READY"
    # Pre-IPO stays research-only whatever the profile.
    assert out["families"]["pre_ipo"]["status"] == "NOT_READY"
    assert "research_only" in out["families"]["pre_ipo"]["reasons"]
    # No decision snapshot for this customer in this test: stress is unknown, never guessed.
    assert out["financial_stress"] is None and "financial_stress" in out["unknowns"]
    assert "not advice" in out["disclaimer"]

    stored = migrator.execute(
        "SELECT inputs, result FROM suitability_result WHERE result_id = %s", (out["result_id"],)
    ).fetchone()
    assert stored is not None
    inputs, result = stored
    assert set(inputs["fact_versions"]) == {f["fact_type"] for f in FULL_FACTS}
    assert inputs["policy_id"] == out["policy"]["policy_id"]
    assert result["overall"] == "READY"
    hist = (await wealth_client.get(f"{base}/readiness")).json()
    assert hist[0]["result_id"] == out["result_id"] and hist[0]["policy_version"] == 1

    # Every write and read is audited; nothing personal goes into the details.
    actions = {
        r[0]
        for r in migrator.execute(
            "SELECT action FROM audit_event WHERE institution_id = %s AND actor_id = %s",
            (world["inst"], str(world["rm"]["user_id"])),
        ).fetchall()
    }
    assert {
        "wealth.consent.recorded",
        "wealth.fact.recorded",
        "wealth.goal.recorded",
        "wealth.questionnaire.recorded",
        "wealth.read",
    } <= actions


async def test_idempotency(wealth_client: AsyncClient, world: dict[str, Any]) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    body = _money("emergency_reserve", 10_000_00)
    first = await _post(wealth_client, h, f"{base}/facts", body, key="idem-same-0001")
    again = await _post(wealth_client, h, f"{base}/facts", body, key="idem-same-0001")
    assert first.status_code == again.status_code == 201
    assert again.json()["version_id"] == first.json()["version_id"]
    assert again.json()["replayed"] is True and first.json()["replayed"] is False
    other = await _post(
        wealth_client, h, f"{base}/facts", {**body, "amount_minor": 1}, key="idem-same-0001"
    )
    assert other.status_code == 409
    no_key = await wealth_client.post(f"{base}/facts", json=body, headers=h)
    assert no_key.status_code == 422


async def test_history_corrections_and_verified_rule(
    wealth_client: AsyncClient, world: dict[str, Any]
) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    d1, d2 = TODAY - timedelta(days=60), TODAY - timedelta(days=20)
    r = await _post(
        wealth_client,
        h,
        f"{base}/facts",
        {**_money("net_income_monthly", 300_000_00), "valid_from": d1.isoformat()},
    )
    assert r.status_code == 201
    before_change = datetime.now(UTC)
    # A raise from d2: the earlier version is kept for [d1, d2) as a trimmed copy.
    r = await _post(
        wealth_client,
        h,
        f"{base}/facts",
        {**_money("net_income_monthly", 350_000_00), "valid_from": d2.isoformat()},
    )
    assert r.status_code == 201 and r.json()["trimmed"] == 1

    async def income(valid_at: date, known_at: datetime | None = None) -> int | None:
        params: dict[str, str] = {"valid_at": valid_at.isoformat()}
        if known_at:
            params["known_at"] = known_at.isoformat()
        prof = (await wealth_client.get(f"{base}/profile", params=params)).json()
        vals = [f["amount_minor"] for f in prof["facts"] if f["fact_type"] == "net_income_monthly"]
        return vals[0] if vals else None

    assert await income(TODAY) == 350_000_00
    assert await income(d1 + timedelta(days=5)) == 300_000_00
    assert await income(d1 - timedelta(days=1)) is None
    # As known before the raise was recorded, today's income was still the old value.
    assert await income(TODAY, before_change) == 300_000_00

    # A declared value cannot replace a verified one; a dispute is recorded explicitly.
    declared = {
        "fact_type": "net_income_monthly",
        "amount_minor": 1,
        "currency": "INR",
        "verification_status": "declared",
    }
    assert (await _post(wealth_client, h, f"{base}/facts", declared)).status_code == 409
    # Verified needs a note naming what was checked.
    no_note = {**_money("net_income_monthly", 2), "note": None}
    assert (await _post(wealth_client, h, f"{base}/facts", no_note)).status_code == 400


async def test_consent_withdrawal_blocks_and_history_keeps_grant(
    wealth_client: AsyncClient, world: dict[str, Any]
) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    await _complete_profile(wealth_client, h, base)
    granted_on = TODAY
    r = await _post(wealth_client, h, f"{base}/consent", {"status": "withdrawn", "note": "call"})
    assert r.status_code == 201 and r.json()["replaced"]
    out = (await wealth_client.post(f"{base}/readiness", headers=h)).json()
    assert out["overall"] != "READY"
    assert all("consent_withdrawn" in f["reasons"] for f in out["families"].values())
    # The grant is history, not erased.
    prof = (await wealth_client.get(f"{base}/profile")).json()
    assert prof["consent"]["status"] == "withdrawn" and prof["consent"]["valid_from"] == str(
        granted_on
    )


async def test_scope_purpose_and_roles(
    wealth_client: AsyncClient, world: dict[str, Any], migrator: psycopg.Connection
) -> None:
    base = f"/api/v1/customers/{world['key']}/wealth"
    h = await _login(wealth_client, world["other_rm"])
    assert (await wealth_client.get(f"{base}/profile")).status_code == 404
    r = await _post(wealth_client, h, f"{base}/consent", {"status": "granted"})
    assert r.status_code == 404
    assert (await wealth_client.post(f"{base}/readiness", headers=h)).status_code == 404

    h = await _login(wealth_client, world["compliance"])
    assert (await wealth_client.get(f"{base}/profile")).status_code == 403  # no purpose
    r = await wealth_client.get(f"{base}/profile", headers=PURPOSE)
    assert r.status_code == 200
    r = await wealth_client.post(f"{base}/readiness", headers={**h, **PURPOSE})
    assert r.status_code == 201
    # Compliance reads with a purpose but does not record fact-finds.
    r = await _post(wealth_client, {**h, **PURPOSE}, f"{base}/consent", {"status": "granted"})
    assert r.status_code == 403
    details = migrator.execute(
        "SELECT details FROM audit_event WHERE institution_id = %s AND actor_id = %s"
        " AND action = 'wealth.read' ORDER BY audit_id DESC LIMIT 1",
        (world["inst"], str(world["compliance"]["user_id"])),
    ).fetchone()
    assert details is not None and details[0]["purpose"] == "audit_review"


async def test_validation(wealth_client: AsyncClient, world: dict[str, Any]) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    bad = [
        ("facts", {"fact_type": "dependants", "amount_minor": 5, "currency": "INR"}),
        ("facts", {"fact_type": "emergency_reserve", "amount_minor": 5}),
        ("facts", {"fact_type": "emergency_reserve", "amount_minor": 5, "currency": "XXX"}),
        (
            "facts",
            {
                "fact_type": "emergency_reserve",
                "amount_minor": 5,
                "currency": "INR",
                "valid_from": (TODAY + timedelta(days=3)).isoformat(),
            },
        ),
        ("consent", {"status": "withdrawn", "expires_on": "2099-01-01"}),
        (
            "goals",
            {
                "kind": "home",
                "label": "Flat",
                "target_amount_minor": 10,
                "currency": "INR",
                "target_date": (TODAY - timedelta(days=1)).isoformat(),
            },
        ),
        ("questionnaire", {"questionnaire_id": 1, "answers": {}, "customer_confirmed": True}),
    ]
    for path, body in bad:
        r = await _post(wealth_client, h, f"{base}/{path}", body)
        assert r.status_code == 400, (path, body, r.text)
    q = (await wealth_client.get("/api/v1/wealth/questionnaire")).json()
    for answers in ({"loss_10": "panic"}, {"shoe_size": "add_more"}):
        r = await _post(
            wealth_client,
            h,
            f"{base}/questionnaire",
            {
                "questionnaire_id": q["questionnaire_id"],
                "answers": answers,
                "customer_confirmed": True,
            },
        )
        assert r.status_code == 400
    # Extra fields (such as a gender or age) are rejected outright.
    r = await _post(wealth_client, h, f"{base}/consent", {"status": "granted", "age": 40})
    assert r.status_code == 422
    # A goal key that belongs to nobody (or another customer) is not found.
    r = await _post(
        wealth_client,
        h,
        f"{base}/goals",
        {
            "goal_key": "g-nobody",
            "kind": "home",
            "label": "Flat",
            "target_amount_minor": 10,
            "currency": "INR",
            "target_date": "2040-01-01",
        },
    )
    assert r.status_code == 404


async def test_stress_signal_from_core_blocks_investment_families(
    wealth_client: AsyncClient, world: dict[str, Any], migrator: psycopg.Connection
) -> None:
    h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    await _complete_profile(wealth_client, h, base)
    feature = {
        "note": "test",
        "value": [{"loan": "synthetic", "due_on": str(TODAY - timedelta(days=10))}],
        "status": "known",
        "window": [],
        "sources": [],
    }
    migrator.execute(
        "UPDATE decision_snapshot SET status = 'superseded', superseded_at = now()"
        " WHERE party_id = %s AND status = 'current'",
        (world["party_id"],),
    )
    migrator.execute(
        "INSERT INTO decision_snapshot (institution_id, party_id, valid_at, known_at, trigger,"
        " rule_set_ids, features) VALUES (%s, %s, %s, now() - interval '1 second', 'manual',"
        " '{}', %s)",
        (world["inst"], world["party_id"], TODAY, json.dumps({"missed_repayments": feature})),
    )
    out = (await wealth_client.post(f"{base}/readiness", headers=h)).json()
    assert out["financial_stress"] is True
    assert out["families"]["equity_funds"]["status"] == "NOT_READY"
    assert "financial_stress" in out["families"]["equity_funds"]["reasons"]
    assert out["families"]["deposits"]["status"] == "READY"


async def test_policy_four_eyes_and_replay_uses_policy_then_in_force(
    wealth_client: AsyncClient, world: dict[str, Any]
) -> None:
    rm_h = await _login(wealth_client, world["rm"])
    base = f"/api/v1/customers/{world['key']}/wealth"
    await _complete_profile(wealth_client, rm_h, base)
    before = datetime.now(UTC)

    h = await _login(wealth_client, world["compliance"])
    listed = (await wealth_client.get("/api/v1/wealth/policies")).json()
    assert [p["version"] for p in listed] == [1]
    bad = json.loads(json.dumps(SEED_POLICY))
    bad["families"]["pre_ipo"]["research_only"] = False
    r = await wealth_client.post(
        "/api/v1/wealth/policies", json={"label": "x", "thresholds": bad}, headers=h
    )
    assert r.status_code == 400
    stricter = json.loads(json.dumps(SEED_POLICY))
    stricter["reserve_months_min"] = "24"
    stricter["capacity_high_reserve_months"] = "36"
    r = await wealth_client.post(
        "/api/v1/wealth/policies", json={"label": "Stricter", "thresholds": stricter}, headers=h
    )
    assert r.status_code == 201, r.text
    draft = r.json()
    assert draft["version"] == 2 and draft["status"] == "draft"
    own = await wealth_client.post(
        f"/api/v1/wealth/policies/{draft['policy_id']}/approve", json={}, headers=h
    )
    assert own.status_code == 403
    h2 = await _login(wealth_client, world["compliance2"])
    ok = await wealth_client.post(
        f"/api/v1/wealth/policies/{draft['policy_id']}/approve", json={"note": "ok"}, headers=h2
    )
    assert ok.status_code == 200 and ok.json()["approval_basis"] == "reviewer"

    rm_h = await _login(wealth_client, world["rm"])
    now_out = (await wealth_client.post(f"{base}/readiness", headers=rm_h)).json()
    assert now_out["policy"]["version"] == 2
    assert now_out["families"]["equity_funds"]["status"] == "NOT_READY"
    assert "reserve_shortfall" in now_out["families"]["equity_funds"]["reasons"]
    replay = (
        await wealth_client.post(
            f"{base}/readiness", params={"known_at": before.isoformat()}, headers=rm_h
        )
    ).json()
    assert replay["policy"]["version"] == 1
    assert replay["families"]["equity_funds"]["status"] == "READY"
    # RMs do not see or change policies.
    assert (await wealth_client.get("/api/v1/wealth/policies")).status_code == 403


def _comparable(out: dict[str, Any]) -> dict[str, Any]:
    keep = ("overall", "willingness", "capacity", "knowledge", "families", "unknowns", "notes")
    return {k: out[k] for k in keep} | {"goals": [g["horizon"] for g in out["goals"]]}


async def test_readiness_is_invariant_to_personal_attributes(
    wealth_client: AsyncClient,
    world: dict[str, Any],
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
) -> None:
    """Same consent, finances, goals and answers give the same gates for two customers whose
    names, segments, tenure and (hashed) birth dates differ, and for one customer after those
    attributes change. Gender, age and education are not stored at all (handbook §18)."""
    inst = world["inst"]
    other = migrator.execute(
        "SELECT p.party_key FROM party p JOIN rm_assignment a ON a.party_id = p.party_id"
        " AND a.system_to IS NULL AND a.valid_to IS NULL"
        " WHERE p.institution_id = %s AND p.party_kind = 'person' AND p.party_key <> %s"
        " AND NOT EXISTS (SELECT 1 FROM party_merge m WHERE m.merged_party_id = p.party_id"
        "                 AND m.system_to IS NULL)"
        " ORDER BY p.party_key LIMIT 1",
        (inst, world["key"]),
    ).fetchone()
    assert other is not None
    results = []
    for key in (world["key"], other[0]):
        # Each customer's own RM records the identical fact-find.
        rm_key = migrator.execute(
            "SELECT r.rm_key FROM rm_assignment a JOIN relationship_manager r USING"
            " (institution_id, rm_id) JOIN party p USING (institution_id, party_id)"
            " WHERE p.institution_id = %s AND p.party_key = %s AND a.system_to IS NULL"
            " AND a.valid_to IS NULL",
            (inst, key),
        ).fetchone()
        assert rm_key is not None
        rm_h = await _login(wealth_client, make_user(inst, "rm", rm_key=rm_key[0]))
        await _complete_profile(wealth_client, rm_h, f"/api/v1/customers/{key}/wealth")
        r = await wealth_client.post(f"/api/v1/customers/{key}/wealth/readiness", headers=rm_h)
        assert r.status_code == 201, r.text
        results.append(_comparable(r.json()))
    assert results[0] == results[1]

    migrator.execute(
        "UPDATE party SET display_name = 'Changed Name (synthetic)', segment = 'mass',"
        " customer_since = DATE '2001-01-01' WHERE institution_id = %s AND party_key = %s",
        (inst, world["key"]),
    )
    h = await _login(wealth_client, world["rm"])
    r = await wealth_client.post(f"/api/v1/customers/{world['key']}/wealth/readiness", headers=h)
    assert _comparable(r.json()) == results[0]
