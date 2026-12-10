"""Wealth tracking API end to end (proposed WEALTH-08..12): the simulator's planted cases come out
as the guide says (fresh target crossing -> review question, stale quote -> suppressed, statement
differs -> discrepancy with last verified kept, late sale -> case withdrawn, joint account ->
half share, ended access -> case and quarantine), cases dedupe and reopen only on new evidence,
close and defer work in scope, the snapshot downloads as .xlsx, health counts, flag off -> 404,
machines and advisers refused. Synthetic data only."""

from __future__ import annotations

import io
import uuid
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient

from app.core.settings import Settings
from app.market_intelligence.loader import load as load_research
from finwoven_sim.research import feed
from finwoven_sim.tracking import simulate_tracking

pytestmark = pytest.mark.integration
TODAY = datetime.now(UTC).date()
PURPOSE = {"X-Finwoven-Purpose": "audit_review"}


@pytest.fixture
def world(
    settings: Settings,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> dict[str, Any]:
    inst = seed_institution("tracking-api", seed=13)
    catalog, _deliveries = feed(TODAY, 42)
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        load_research(conn, inst, [], catalog)
    parties = migrator.execute(
        "SELECT p.party_id, p.party_key FROM party p JOIN rm_assignment a"
        " ON a.institution_id = p.institution_id AND a.party_id = p.party_id"
        " AND a.system_to IS NULL AND a.valid_to IS NULL"
        " WHERE p.institution_id = %s AND p.party_kind = 'person'"
        " AND NOT EXISTS (SELECT 1 FROM party_merge m WHERE m.merged_party_id = p.party_id"
        "                 AND m.system_to IS NULL)"
        " ORDER BY p.party_key LIMIT 8",
        (inst,),
    ).fetchall()
    assert len(parties) >= 7
    for pid, _key in parties[:7]:
        migrator.execute(
            "INSERT INTO wealth_consent (institution_id, party_id, purpose, status, valid_from,"
            " source) VALUES (%s, %s, 'wealth_fact_find', 'granted', %s, 'simulator')",
            (inst, pid, TODAY - timedelta(days=500)),
        )
    keys = sorted(k for _p, k in parties[:7])
    first_rm, _branch = rm_of(inst, keys[0])
    rm = make_user(inst, "rm", rm_key=first_rm)
    result = simulate_tracking(settings, inst, seed=3, as_of=TODAY)
    assert result.created, result.note
    return {
        "inst": inst,
        "keys": keys,
        "rm": rm,
        "other_rm": make_user(inst, "rm", rm_key="RM-NOBODY"),
        "compliance": make_user(inst, "compliance"),
        "manager": make_user(inst, "manager", branch_code=_branch),
        "adviser": make_user(inst, "adviser"),
        "result": result,
        "migrator": migrator,
    }


async def _login(client: AsyncClient, user: dict[str, object]) -> dict[str, str]:
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return {"x-csrf-token": str(r.json()["csrf_token"])}


async def _tracking(client: AsyncClient, key: str) -> dict[str, Any]:
    r = await client.get(f"/api/v1/customers/{key}/wealth/tracking", headers=PURPOSE)
    assert r.status_code == 200, r.text
    return dict(r.json())


def test_simulator_outcomes(world: dict[str, Any]) -> None:
    r = world["result"]
    assert r.quarantined == 2  # unknown account + delivery after access ended
    assert r.cases == {
        "coverage_ended:open": 1,
        "position_discrepancy:open": 1,
        "position_discrepancy:withdrawn": 1,
        "target_review:open": 1,
    }


async def test_view_shows_each_planted_case(
    wealth_client: AsyncClient, world: dict[str, Any]
) -> None:
    await _login(wealth_client, world["compliance"])
    k = world["keys"]
    first = await _tracking(wealth_client, k[0])
    assert first["positions"][0]["reconciliation"] == "matched"
    assert not first["positions"][0]["stale"]
    [target] = first["targets"]
    assert target["state"] == "reached"
    [case] = [c for c in first["cases"] if c["kind"] == "target_review"]
    assert case["question"].startswith("Confirm whether")
    assert "sell" not in (case["title"] + case["question"]).lower()
    assert len(first["income"]) == 2 and first["income_total_minor"] == 9_900
    # The trade was corrected (version 2): cost reflects the corrected fees.
    assert first["positions"][0]["cost_minor"] == 50 * 60_000 + 1_500

    second = await _tracking(wealth_client, k[1])
    assert second["totals"]["partial"] is True
    assert {t["state"] for t in second["targets"]} == {"suppressed_stale"}
    assert any(p["reconciliation"] == "unconfirmed" for p in second["positions"])

    third = await _tracking(wealth_client, k[2])
    [rec] = third["reconciliation"]
    assert rec["status"] == "differs"
    assert (rec["last_verified_quantity"], rec["statement_quantity"]) == ("100", "40")
    assert third["watchlist"]["holdings"][0]["quantity"] == "100"  # last verified kept

    fourth = await _tracking(wealth_client, k[3])
    assert [c["status"] for c in fourth["cases"]] == ["withdrawn"]
    assert fourth["positions"] == []

    joint_a = await _tracking(wealth_client, k[4])
    joint_b = await _tracking(wealth_client, k[5])
    assert joint_a["positions"][0]["quantity"] == joint_b["positions"][0]["quantity"] == "10"

    ended = await _tracking(wealth_client, k[6])
    assert ended["coverage"][0]["active"] is False
    assert [c["kind"] for c in ended["cases"]] == ["coverage_ended"]


async def test_refresh_does_not_repeat_and_closed_case_stays_closed(
    wealth_client: AsyncClient, world: dict[str, Any]
) -> None:
    h = await _login(wealth_client, world["rm"])
    k = world["keys"][0]
    base = f"/api/v1/customers/{k}/wealth"
    r = await wealth_client.post(
        f"{base}/tracking/refresh",
        json={},
        headers={**h, "Idempotency-Key": f"rf-{uuid.uuid4().hex}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["version_id"] == 0  # nothing new: same evidence
    view = (await wealth_client.get(f"{base}/tracking")).json()
    [case] = [c for c in view["cases"] if c["kind"] == "target_review"]
    r = await wealth_client.post(
        f"/api/v1/wealth/cases/{case['case_id']}/close",
        json={
            "outcome": "no_action",
            "note": "Customer still holds; target no longer applies.",
            "feedback": "useful",
            "feedback_reason": "accurate",
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "no_action"
    r = await wealth_client.post(
        f"/api/v1/wealth/cases/{case['case_id']}/close",
        json={"outcome": "resolved", "note": "again"},
        headers=h,
    )
    assert r.status_code == 409
    r = await wealth_client.post(
        f"{base}/tracking/refresh",
        json={},
        headers={**h, "Idempotency-Key": f"rf-{uuid.uuid4().hex}"},
    )
    view = (await wealth_client.get(f"{base}/tracking")).json()
    assert [c["status"] for c in view["cases"] if c["kind"] == "target_review"] == ["no_action"]


async def test_out_of_scope_rm_and_adviser_are_refused(
    wealth_client: AsyncClient, world: dict[str, Any]
) -> None:
    k = world["keys"][0]
    await _login(wealth_client, world["other_rm"])
    r = await wealth_client.get(f"/api/v1/customers/{k}/wealth/tracking")
    assert r.status_code == 404
    h = await _login(wealth_client, world["adviser"])
    r = await wealth_client.post(
        f"/api/v1/customers/{k}/wealth/targets",
        json={
            "instrument_key": "ai-semis-co1-eq",
            "direction": "above",
            "target_minor": 1,
            "stated_on": TODAY.isoformat(),
        },
        headers={**h, "Idempotency-Key": f"t-{uuid.uuid4().hex}"},
    )
    assert r.status_code == 403


async def test_target_coverage_and_monthly_review_writes(
    wealth_client: AsyncClient, world: dict[str, Any]
) -> None:
    h = await _login(wealth_client, world["rm"])
    k = world["keys"][0]
    base = f"/api/v1/customers/{k}/wealth"

    def idem() -> dict[str, str]:
        return {**h, "Idempotency-Key": f"w-{uuid.uuid4().hex}"}

    r = await wealth_client.post(
        f"{base}/targets",
        json={
            "instrument_key": "ai-semis-co1-eq",
            "direction": "below",
            "target_minor": 100,
            "stated_on": TODAY.isoformat(),
        },
        headers=idem(),
    )
    assert r.status_code == 201, r.text
    tid = r.json()["version_id"]
    r = await wealth_client.post(f"{base}/targets/{tid}/withdraw", json={}, headers=idem())
    assert r.status_code == 200, r.text
    r = await wealth_client.post(
        f"{base}/coverage",
        json={
            "provider_key": "SYNBROKER2",
            "account_ref": "NEW-1",
            "authorised_from": TODAY.isoformat(),
        },
        headers=idem(),
    )
    assert r.status_code == 201, r.text
    last_month = (TODAY.replace(day=1) - timedelta(days=1)).replace(day=1)
    r = await wealth_client.post(
        f"{base}/monthly-reviews", json={"month_start": last_month.isoformat()}, headers=idem()
    )
    assert r.status_code == 201, r.text
    r = await wealth_client.post(
        f"{base}/monthly-reviews",
        json={"month_start": TODAY.replace(day=1).isoformat()},
        headers=idem(),
    )
    assert r.status_code == 400  # the current month is not complete
    view = (await wealth_client.get(f"{base}/tracking")).json()
    assert view["monthly"][0]["month_start"] == last_month.isoformat()
    assert any("statement" in q for q in view["questions"])  # new account, completeness unknown


async def test_snapshot_downloads_as_xlsx(
    wealth_client: AsyncClient, world: dict[str, Any]
) -> None:
    await _login(wealth_client, world["rm"])
    k = world["keys"][0]
    r = await wealth_client.get(f"/api/v1/customers/{k}/wealth/snapshot.xlsx")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        names = z.namelist()
        assert "xl/workbook.xml" in names and "xl/worksheets/sheet2.xml" in names
        about = z.read("xl/worksheets/sheet1.xml").decode()
    assert k in about and "not advice" in about
    audit = (
        world["migrator"]
        .execute(
            "SELECT count(*) FROM audit_event WHERE institution_id = %s AND target_id = %s"
            " AND details ->> 'view' = 'wealth_snapshot_xlsx'",
            (world["inst"], k),
        )
        .fetchone()
    )
    assert audit is not None and audit[0] == 1


async def test_queue_and_health(wealth_client: AsyncClient, world: dict[str, Any]) -> None:
    await _login(wealth_client, world["compliance"])
    r = await wealth_client.get("/api/v1/wealth/cases", headers=PURPOSE)
    assert r.status_code == 200, r.text
    assert r.json()["total"] == 3  # open or deferred only
    r = await wealth_client.get("/api/v1/wealth/tracking-health", headers=PURPOSE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["open_total"] == 3
    assert body["withdrawn_by_new_evidence_last_30_days"] == 1
    assert body["stale_price_instruments"] >= 1
    assert body["quarantined_deliveries_last_30_days"] >= 2
    await _login(wealth_client, world["rm"])
    r = await wealth_client.get("/api/v1/wealth/tracking-health")
    assert r.status_code == 403


async def test_flag_off_is_404(app_client: AsyncClient, world: dict[str, Any]) -> None:
    await _login(app_client, world["compliance"])
    r = await app_client.get(
        f"/api/v1/customers/{world['keys'][0]}/wealth/tracking", headers=PURPOSE
    )
    assert r.status_code == 404
