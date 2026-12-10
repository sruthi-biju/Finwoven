"""Correction requests for bank records (ADR-073): permitted users ask, a different compliance
user decides, the worker lands the fix as a new version of the source record and loads it
through ingestion; stale requests fail instead of overwriting; scope and roles are enforced."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import psycopg
import pytest
from httpx import AsyncClient

from app.core.settings import Settings
from app.corrections.apply import apply_correction

pytestmark = pytest.mark.integration
AUDIT = {"X-Finwoven-Purpose": "audit_review"}


async def _login(client: AsyncClient, user: dict[str, object]) -> dict[str, str]:
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return {"x-csrf-token": str(r.json()["csrf_token"])}


def _apply(settings: Settings, inst: uuid.UUID, correction_id: int) -> str:
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        return apply_correction(conn, inst, correction_id).status


async def test_corrections_four_eyes_and_worker_apply(
    app_client: AsyncClient,
    settings: Settings,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> None:
    inst = seed_institution("corrections", seed=11)
    row = migrator.execute(
        "SELECT p.party_key, p.segment FROM party p"
        " JOIN rm_assignment a ON a.institution_id = p.institution_id AND a.party_id = p.party_id"
        " AND a.system_to IS NULL AND a.valid_from <= CURRENT_DATE"
        " AND (a.valid_to IS NULL OR a.valid_to > CURRENT_DATE)"
        " WHERE p.institution_id = %s AND p.source_system = 'core_banking'"
        " AND p.party_kind = 'person' AND p.status = 'active' AND EXISTS (SELECT 1"
        " FROM financial_profile_fact f WHERE f.party_id = p.party_id AND f.system_to IS NULL"
        " AND f.source_system = 'core_banking') ORDER BY p.party_key LIMIT 1",
        (inst,),
    ).fetchone()
    assert row is not None
    key, segment = row
    rm_key, _ = rm_of(inst, key)
    base = f"/api/v1/customers/{key}"

    # An RM who serves the customer sees the correctable records and can ask.
    rm = make_user(inst, "rm", rm_key=rm_key)
    rm_h = await _login(app_client, rm)
    records = (await app_client.get(f"{base}/correctable-records")).json()
    party = next(r for r in records if r["entity_type"] == "party")
    fact = next(r for r in records if r["entity_type"] == "profile_fact")
    assert {f["field"] for f in party["fields"]} == {"display_name", "segment", "status"}
    new_segment = "private" if segment != "private" else "affluent"
    ask = {
        "source_system": party["source_system"],
        "source_record_id": party["source_record_id"],
        "field": "segment",
        "proposed_value": new_segment,
        "reason": "Branch confirmed the segment (synthetic)",
    }
    r = await app_client.post(f"{base}/corrections", json=ask, headers=rm_h)
    assert r.status_code == 201, r.text
    seg = r.json()
    assert seg["status"] == "requested" and seg["current_value"] == segment
    assert (await app_client.post(f"{base}/corrections", json=ask, headers=rm_h)).status_code == 409
    bad_name = {**ask, "field": "display_name", "proposed_value": "Real Name"}
    assert (
        await app_client.post(f"{base}/corrections", json=bad_name, headers=rm_h)
    ).status_code == 400
    bad_choice = {**ask, "field": "status", "proposed_value": "merged"}
    assert (
        await app_client.post(f"{base}/corrections", json=bad_choice, headers=rm_h)
    ).status_code == 400
    # A second request on the same record, made against the same version (it will go stale).
    stale_ask = {**ask, "field": "status", "proposed_value": "dormant"}
    r = await app_client.post(f"{base}/corrections", json=stale_ask, headers=rm_h)
    assert r.status_code == 201, r.text
    stale = r.json()
    assert (await app_client.get("/api/v1/corrections")).status_code == 403
    assert len((await app_client.get(f"{base}/corrections")).json()) == 2

    # An RM who does not serve the customer cannot see or ask.
    other = make_user(inst, "rm", rm_key="RM-NOBODY")
    other_h = await _login(app_client, other)
    assert (await app_client.get(f"{base}/correctable-records")).status_code == 404
    assert (
        await app_client.post(f"{base}/corrections", json=ask, headers=other_h)
    ).status_code == 404
    # Admin has no customer data; advisers read but cannot ask.
    await _login(app_client, make_user(inst, "admin"))
    assert (await app_client.get(f"{base}/correctable-records")).status_code == 403
    adv_h = await _login(app_client, make_user(inst, "adviser"))
    r = await app_client.post(f"{base}/corrections", json=ask, headers=adv_h)
    assert r.status_code == 403

    # Compliance asks for an amount fix (major units in, minor units stored).
    asker = make_user(inst, "compliance")
    asker_h = {**await _login(app_client, asker), **AUDIT}
    amount = next(f for f in fact["fields"] if f["field"] == "amount_minor")
    digits = amount["minor_unit"]
    new_minor = int(amount["value"]) + 123 * 10**digits
    major = f"{new_minor / 10**digits:.{digits}f}" if digits else str(new_minor)
    r = await app_client.post(
        f"{base}/corrections",
        json={
            "source_system": "core_banking",
            "source_record_id": fact["source_record_id"],
            "field": "amount_minor",
            "proposed_value": major,
            "reason": "Payslip shows a different amount (synthetic)",
        },
        headers=asker_h,
    )
    assert r.status_code == 201, r.text
    amt = r.json()
    assert amt["proposed_value"] == str(new_minor) and amt["currency"] == amount["currency"]
    # Four eyes: never your own.
    r = await app_client.post(
        f"/api/v1/corrections/{amt['correction_id']}/decision",
        json={"decision": "approve"},
        headers=asker_h,
    )
    assert r.status_code == 403

    approver_h = await _login(app_client, make_user(inst, "compliance"))
    queue = (await app_client.get("/api/v1/corrections")).json()
    assert {c["correction_id"] for c in queue} >= {
        seg["correction_id"],
        stale["correction_id"],
        amt["correction_id"],
    }
    decide = "/api/v1/corrections/{}/decision"
    r = await app_client.post(
        decide.format(seg["correction_id"]), json={"decision": "reject"}, headers=approver_h
    )
    assert r.status_code == 400  # a rejection needs a note
    for c in (seg, stale, amt):
        r = await app_client.post(
            decide.format(c["correction_id"]), json={"decision": "approve"}, headers=approver_h
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "approved"
    r = await app_client.post(
        decide.format(seg["correction_id"]), json={"decision": "approve"}, headers=approver_h
    )
    assert r.status_code == 409
    queued = migrator.execute(
        "SELECT count(*) FROM outbox_event WHERE institution_id = %s"
        " AND event_type = 'record.correction_approved' AND processed_at IS NULL",
        (inst,),
    ).fetchone()
    assert queued is not None and queued[0] == 3

    # The worker applies: new source version, loaded through ingestion, history kept.
    assert _apply(settings, inst, seg["correction_id"]) == "applied"
    assert _apply(settings, inst, seg["correction_id"]) == "noop"
    got = migrator.execute(
        "SELECT segment, source_version FROM party WHERE institution_id = %s AND party_key = %s",
        (inst, key),
    ).fetchone()
    assert got == (new_segment, party["source_version"] + 1)
    assert _apply(settings, inst, stale["correction_id"]) == "failed"
    assert _apply(settings, inst, amt["correction_id"]) == "applied"
    versions = migrator.execute(
        "SELECT amount_minor, system_to IS NULL FROM financial_profile_fact"
        " WHERE institution_id = %s AND source_system = 'core_banking'"
        " AND source_record_id = %s ORDER BY system_from",
        (inst, fact["source_record_id"]),
    ).fetchall()
    assert versions[-1] == (new_minor, True)
    assert (int(amount["value"]), False) in versions

    await _login(app_client, rm)
    history = {c["correction_id"]: c for c in (await app_client.get(f"{base}/corrections")).json()}
    assert history[seg["correction_id"]]["status"] == "applied"
    assert history[seg["correction_id"]]["applied_version"] == party["source_version"] + 1
    assert history[stale["correction_id"]]["status"] == "failed"
    assert "changed" in history[stale["correction_id"]]["failure"]
    actions = {
        a
        for (a,) in migrator.execute(
            "SELECT action FROM audit_event WHERE institution_id = %s"
            " AND action LIKE 'record.correction.%%'",
            (inst,),
        ).fetchall()
    }
    assert actions >= {
        "record.correction.requested",
        "record.correction.approved",
        "record.correction.queue_read",
    }
