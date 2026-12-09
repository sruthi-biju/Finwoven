"""Identity review workflow (CORE-02, GOV-02): reviewers decide, the worker applies; held records
are released or rejected; merges keep lineage and can be split; everything is audited."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator

import psycopg
import pytest
from httpx import AsyncClient

from app.core.settings import Settings
from app.identity.review import apply_case, split_merge
from app.ingestion.load import load
from finwoven_sim.lifecycle import simulate
from finwoven_sim.params import SimParams, hand_set_provenance
from finwoven_sim.store import store

pytestmark = pytest.mark.integration
IDENTITY_PURPOSE = {"X-Finwoven-Purpose": "identity_review"}

IDENTITY_RATES = {
    "unverified_xref": 0.25,
    "missing_xref": 0.2,
    "partial_identity": 0.25,
    "duplicate_onboarding": 0.3,
}


@pytest.fixture(scope="module")
def inst(settings: Settings, migrated_db: str) -> Iterator[uuid.UUID]:
    institution = uuid.uuid4()
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO institution (institution_id, code, name) VALUES (%s, %s, %s)",
            (institution, f"t-idr-{institution.hex[:10]}", "Identity review test institution"),
        )
    rates = {**SimParams().defect_rates, **IDENTITY_RATES}
    params = SimParams(defect_rates=rates, provenance=hand_set_provenance())
    store(settings, institution, simulate(21, "tiny", params=params))
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        load(conn, institution)
    yield institution
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        conn.execute(
            "UPDATE outbox_event SET processed_at = now() WHERE institution_id = %s"
            " AND processed_at IS NULL",
            (institution,),
        )


def _case(migrator: psycopg.Connection, inst: uuid.UUID, reason: str) -> int:
    row = migrator.execute(
        "SELECT c.case_id FROM identity_review_case c WHERE c.institution_id = %s"
        " AND c.reason = %s AND c.status = 'open'"
        " AND EXISTS (SELECT 1 FROM identity_case_record r WHERE r.case_id = c.case_id)"
        " ORDER BY c.case_id LIMIT 1",
        (inst, reason),
    ).fetchone()
    if row is None:  # duplicates hold no records
        row = migrator.execute(
            "SELECT case_id FROM identity_review_case WHERE institution_id = %s"
            " AND reason = %s AND status = 'open' ORDER BY case_id LIMIT 1",
            (inst, reason),
        ).fetchone()
    assert row is not None, f"no open {reason} case"
    return int(row[0])


def _statuses(migrator: psycopg.Connection, case_id: int) -> list[str]:
    return [
        r[0]
        for r in migrator.execute(
            "SELECT s.ingest_status FROM identity_case_record r JOIN source_record s"
            " ON s.source_record_pk = r.source_record_pk WHERE r.case_id = %s",
            (case_id,),
        )
    ]


async def _login(client: AsyncClient, user: dict[str, object]) -> str:
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])


async def test_only_reviewers_see_cases(
    app_client: AsyncClient,
    inst: uuid.UUID,
    make_user: Callable[..., dict[str, object]],
    make_institution: Callable[[str], uuid.UUID],
) -> None:
    assert (await app_client.get("/api/v1/identity/cases")).status_code == 401
    await _login(app_client, make_user(inst, "rm"))
    assert (await app_client.get("/api/v1/identity/cases")).status_code == 403
    await _login(app_client, make_user(inst, "compliance"))
    cases = (await app_client.get("/api/v1/identity/cases")).json()
    assert {c["reason"] for c in cases} >= {
        "unverified_xref",
        "candidate_match",
        "possible_duplicate",
    }
    assert all(c["status"] == "open" for c in cases)
    dup = next(c for c in cases if c["reason"] == "possible_duplicate")
    assert dup["candidate"] and dup["current"] and dup["rule"] == "R1_national_id_and_dob"
    # Another institution's reviewer sees nothing (RLS).
    await _login(app_client, make_user(make_institution("idr-other"), "compliance"))
    assert (await app_client.get("/api/v1/identity/cases")).json() == []


async def test_approved_link_releases_held_records(
    app_client: AsyncClient,
    settings: Settings,
    migrator: psycopg.Connection,
    inst: uuid.UUID,
    make_user: Callable[..., dict[str, object]],
) -> None:
    case_id = _case(migrator, inst, "unverified_xref")
    assert set(_statuses(migrator, case_id)) == {"held"}
    reviewer = make_user(inst, "compliance")
    csrf = await _login(app_client, reviewer)
    r = await app_client.post(
        f"/api/v1/identity/cases/{case_id}/decision",
        json={"decision": "approve", "note": "confirmed with branch (synthetic)"},
        headers={"x-csrf-token": csrf},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    again = await app_client.post(
        f"/api/v1/identity/cases/{case_id}/decision",
        json={"decision": "reject"},
        headers={"x-csrf-token": csrf},
    )
    assert again.status_code == 409
    missing = await app_client.post(
        "/api/v1/identity/cases/999999999/decision",
        json={"decision": "reject"},
        headers={"x-csrf-token": csrf},
    )
    assert missing.status_code == 404
    queued = migrator.execute(
        "SELECT count(*) FROM outbox_event WHERE institution_id = %s"
        " AND event_type = 'identity.case_decided' AND payload->>'case_id' = %s",
        (inst, str(case_id)),
    ).fetchone()
    assert queued == (1,)
    audit = migrator.execute(
        "SELECT actor_id FROM audit_event WHERE institution_id = %s"
        " AND action = 'identity.case.approved' AND target_id = %s",
        (inst, str(case_id)),
    ).fetchall()
    assert audit == [(str(reviewer["user_id"]),)]

    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        applied = apply_case(conn, inst, case_id)
        assert applied.released > 0 and not applied.noop
        assert apply_case(conn, inst, case_id).noop  # idempotent
    assert "held" not in _statuses(migrator, case_id)
    assert "loaded" in _statuses(migrator, case_id)
    link = migrator.execute(
        "SELECT i.link_method, i.verified, i.party_id = c.candidate_party_id"
        " FROM identity_review_case c JOIN party_identifier i"
        " ON i.institution_id = c.institution_id AND i.id_source_system = c.id_source_system"
        " AND i.source_party_key = c.source_party_key AND i.system_to IS NULL"
        " WHERE c.case_id = %s",
        (case_id,),
    ).fetchone()
    assert link == ("reviewed", True, True)
    status = migrator.execute(
        "SELECT status, applied_at IS NOT NULL FROM identity_review_case WHERE case_id = %s",
        (case_id,),
    ).fetchone()
    assert status == ("applied", True)


async def test_rejected_case_rejects_held_records(
    app_client: AsyncClient,
    settings: Settings,
    migrator: psycopg.Connection,
    inst: uuid.UUID,
    make_user: Callable[..., dict[str, object]],
) -> None:
    case_id = _case(migrator, inst, "candidate_match")
    csrf = await _login(app_client, make_user(inst, "compliance"))
    r = await app_client.post(
        f"/api/v1/identity/cases/{case_id}/decision",
        json={"decision": "reject"},
        headers={"x-csrf-token": csrf},
    )
    assert r.status_code == 200
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        apply_case(conn, inst, case_id)
    assert set(_statuses(migrator, case_id)) == {"rejected"}
    linked = migrator.execute(
        "SELECT count(*) FROM identity_review_case c JOIN party_identifier i"
        " ON i.institution_id = c.institution_id AND i.id_source_system = c.id_source_system"
        " AND i.source_party_key = c.source_party_key WHERE c.case_id = %s",
        (case_id,),
    ).fetchone()
    assert linked == (0,)


async def test_merge_hides_duplicate_and_split_restores_it(
    app_client: AsyncClient,
    settings: Settings,
    migrator: psycopg.Connection,
    inst: uuid.UUID,
    make_user: Callable[..., dict[str, object]],
) -> None:
    case_id = _case(migrator, inst, "possible_duplicate")
    survivor, merged = migrator.execute(
        "SELECT cp.party_key, up.party_key FROM identity_review_case c"
        " JOIN party cp ON cp.party_id = c.candidate_party_id"
        " JOIN party up ON up.party_id = c.current_party_id WHERE c.case_id = %s",
        (case_id,),
    ).fetchone() or ("", "")
    reviewer = make_user(inst, "compliance")
    csrf = await _login(app_client, reviewer)
    r = await app_client.post(
        f"/api/v1/identity/cases/{case_id}/decision",
        json={"decision": "approve"},
        headers={"x-csrf-token": csrf},
    )
    assert r.status_code == 200
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        result = apply_case(conn, inst, case_id)
    assert len(result.changed_parties) == 2
    keys = [
        c["customer_id"]
        for c in (
            await app_client.get(
                "/api/v1/customers", headers=IDENTITY_PURPOSE, params={"limit": 100}
            )
        ).json()["items"]
    ]
    assert survivor in keys and merged not in keys
    # Customer 360 of the survivor includes the merged duplicate's accounts, each once (CORE-03).
    merged_accounts = {
        k
        for (k,) in migrator.execute(
            "SELECT a.account_key FROM account_holder h JOIN account a USING (institution_id,"
            " account_id) JOIN party p ON p.party_id = h.party_id WHERE p.party_key = %s"
            " AND h.institution_id = %s AND h.system_to IS NULL AND h.valid_from <= current_date"
            " AND (h.valid_to IS NULL OR h.valid_to > current_date)"
            " AND (a.closed_on IS NULL OR a.closed_on > current_date)",
            (merged, inst),
        ).fetchall()
    }
    view = (
        await app_client.get(f"/api/v1/customers/{survivor}/overview", headers=IDENTITY_PURPOSE)
    ).json()
    listed = [a["account_id"] for a in view["accounts"]]
    assert merged_accounts <= set(listed) and len(listed) == len(set(listed))
    merges = (await app_client.get("/api/v1/identity/merges")).json()
    merge = next(m for m in merges if m["merged"]["customer_id"] == merged)
    assert merge["survivor"]["customer_id"] == survivor and merge["split_at"] is None

    r = await app_client.post(
        f"/api/v1/identity/merges/{merge['merge_id']}/split", headers={"x-csrf-token": csrf}
    )
    assert r.status_code == 202
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        split = split_merge(conn, inst, merge["merge_id"], uuid.UUID(str(reviewer["user_id"])))
        assert not split.noop
        assert split_merge(conn, inst, merge["merge_id"], uuid.UUID(str(reviewer["user_id"]))).noop
    keys = [
        c["customer_id"]
        for c in (
            await app_client.get(
                "/api/v1/customers", headers=IDENTITY_PURPOSE, params={"limit": 100}
            )
        ).json()["items"]
    ]
    assert merged in keys
    lineage = migrator.execute(
        "SELECT system_to IS NOT NULL, split_by FROM party_merge WHERE merge_id = %s",
        (merge["merge_id"],),
    ).fetchone()
    assert lineage == (True, reviewer["user_id"])
    again = await app_client.post(
        f"/api/v1/identity/merges/{merge['merge_id']}/split", headers={"x-csrf-token": csrf}
    )
    assert again.status_code == 409
