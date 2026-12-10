"""Erasure of a customer's optional wealth data (Phase 6 S5, GOV-02, plan choice H3).

An RM asks, a compliance user who did not ask approves, and the customer's wealth rows are gone
while core records, decision snapshots, audit events and the request itself stay. The app role
cannot delete wealth rows on its own; the graph drops the customer's goal and plan nodes."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient
from test_wealth_api import PURPOSE, _complete_profile, _login, _post
from test_wealth_plans_api import _plan, world

from app.core.settings import Settings

pytestmark = pytest.mark.integration
__all__ = ["world"]  # the fixture, re-used

WEALTH_TABLES = (
    "wealth_consent",
    "investor_fact",
    "investor_goal",
    "questionnaire_response",
    "suitability_result",
    "allocation_scenario",
    "wealth_plan",
)


def _count(migrator: psycopg.Connection, table: str, inst: uuid.UUID, key: str) -> int:
    row = migrator.execute(
        f"SELECT count(*) FROM {table} t JOIN party p ON p.institution_id = t.institution_id"
        " AND p.party_id = t.party_id WHERE t.institution_id = %s AND p.party_key = %s",
        (inst, key),
    ).fetchone()
    assert row is not None
    return int(row[0])


async def _ready_customer(client: AsyncClient, w: dict[str, Any]) -> tuple[dict[str, str], str]:
    h = await _login(client, w["rm"])
    base = f"/api/v1/customers/{w['key']}/wealth"
    await _complete_profile(client, h, base)
    r = await client.post(f"{base}/readiness", headers=h)
    assert r.status_code == 201, r.text
    await _plan(client, h, base)
    return h, base


async def test_request_four_eyes_and_erase(
    wealth_client: AsyncClient,
    settings: Settings,
    world: dict[str, Any],
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
) -> None:
    w = world
    inst, key = w["inst"], w["key"]
    h, base = await _ready_customer(wealth_client, w)
    before = {t: _count(migrator, t, inst, key) for t in WEALTH_TABLES}
    assert all(before.values()), before
    core_before = _count(migrator, "account_holder", inst, key)
    audit_before = migrator.execute(
        "SELECT count(*) FROM audit_event WHERE institution_id = %s", (inst,)
    ).fetchone()

    # The app role cannot delete wealth rows itself.
    with psycopg.connect(settings.pg_conninfo("app")) as app_conn:
        app_conn.execute("SELECT set_config('finwoven.institution_id', %s, false)", (str(inst),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app_conn.execute("DELETE FROM investor_goal")

    # Advisers cannot ask; the RM can, once.
    a = await _login(wealth_client, w["adviser"])
    r = await _post(wealth_client, a, f"{base}/erasure-requests", {"reason": "customer asked"})
    assert r.status_code == 403
    h = await _login(wealth_client, w["rm"])
    r = await _post(wealth_client, h, f"{base}/erasure-requests", {"reason": "customer asked"})
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["status"] == "requested" and req["erased"] is None
    r = await _post(wealth_client, h, f"{base}/erasure-requests", {"reason": "again"})
    assert r.status_code == 409
    # The RM cannot decide.
    r = await _post(
        wealth_client,
        h,
        f"/api/v1/wealth/erasure-requests/{req['request_id']}/decision",
        {"decision": "approve"},
    )
    assert r.status_code == 403

    # A compliance request cannot be approved by the same compliance user.
    c = await _login(wealth_client, w["compliance"])
    queue = (await wealth_client.get("/api/v1/wealth/erasure-requests")).json()
    assert [q["request_id"] for q in queue] == [req["request_id"]]
    r = await _post(
        wealth_client,
        c,
        f"/api/v1/wealth/erasure-requests/{req['request_id']}/decision",
        {"decision": "reject"},
    )
    assert r.status_code == 400  # a rejection needs a note
    r = await _post(
        wealth_client,
        c,
        f"/api/v1/wealth/erasure-requests/{req['request_id']}/decision",
        {"decision": "approve", "note": "identity confirmed"},
    )
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["status"] == "executed"
    assert done["erased"]["investor_goal"] == before["investor_goal"]
    assert done["erased"]["wealth_plan"] == before["wealth_plan"]
    after = {t: _count(migrator, t, inst, key) for t in WEALTH_TABLES}
    assert set(after.values()) == {0}, after
    # Kept: core records, audit (grew), the request; a party.changed event is queued.
    assert _count(migrator, "account_holder", inst, key) == core_before
    audit_after = migrator.execute(
        "SELECT count(*) FROM audit_event WHERE institution_id = %s", (inst,)
    ).fetchone()
    assert audit_before is not None and audit_after is not None
    assert audit_after[0] > audit_before[0]
    executed = migrator.execute(
        "SELECT details FROM audit_event WHERE institution_id = %s"
        " AND action = 'wealth.erasure.executed'",
        (inst,),
    ).fetchone()
    assert executed is not None and executed[0]["erased"] == done["erased"]
    queued = migrator.execute(
        "SELECT count(*) FROM outbox_event WHERE institution_id = %s"
        " AND event_type = 'party.changed' AND processed_at IS NULL",
        (inst,),
    ).fetchone()
    assert queued is not None and queued[0] >= 1
    # The profile is empty and the history shows the request; deciding again is refused.
    h = await _login(wealth_client, w["rm"])
    prof = (await wealth_client.get(f"{base}/profile")).json()
    assert prof["goals"] == [] and prof["consent"] is None
    hist = (await wealth_client.get(f"{base}/erasure-requests")).json()
    assert [x["status"] for x in hist] == ["executed"]
    c2 = make_user(inst, "compliance")
    cc = await _login(wealth_client, c2)
    r = await _post(
        wealth_client,
        cc,
        f"/api/v1/wealth/erasure-requests/{req['request_id']}/decision",
        {"decision": "approve"},
    )
    assert r.status_code == 409


async def test_own_request_and_database_four_eyes(
    wealth_client: AsyncClient,
    settings: Settings,
    world: dict[str, Any],
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
) -> None:
    w = world
    base = f"/api/v1/customers/{w['key']}/wealth"
    c = await _login(wealth_client, w["compliance"])
    r = await _post(
        wealth_client, {**c, **PURPOSE}, f"{base}/erasure-requests", {"reason": "complaint"}
    )
    assert r.status_code == 201, r.text
    rid = r.json()["request_id"]
    r = await _post(
        wealth_client,
        c,
        f"/api/v1/wealth/erasure-requests/{rid}/decision",
        {"decision": "approve"},
    )
    assert r.status_code == 403
    # The database refuses the same person too, even if the app check were bypassed.
    requester = migrator.execute(
        "SELECT requested_by FROM erasure_request WHERE request_id = %s", (rid,)
    ).fetchone()
    assert requester is not None
    with psycopg.connect(settings.pg_conninfo("app")) as app_conn:
        app_conn.execute(
            "SELECT set_config('finwoven.institution_id', %s, false)", (str(w["inst"]),)
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app_conn.execute("SELECT erase_wealth_data(%s, %s, NULL)", (rid, requester[0]))
    # Another compliance user rejects with a note; nothing is deleted.
    other = make_user(w["inst"], "compliance")
    o = await _login(wealth_client, other)
    r = await _post(
        wealth_client,
        o,
        f"/api/v1/wealth/erasure-requests/{rid}/decision",
        {"decision": "reject", "note": "legal hold"},
    )
    assert r.status_code == 200 and r.json()["status"] == "rejected", r.text
    assert r.json()["erased"] is None


@pytest.mark.neo4j
async def test_erased_goals_and_plans_leave_the_graph(
    wealth_client: AsyncClient,
    settings: Settings,
    world: dict[str, Any],
    make_user: Callable[..., dict[str, object]],
    neo4j_available: None,
) -> None:
    from neo4j import WRITE_ACCESS, GraphDatabase

    from app.core.db import create_engine_for
    from app.graph.driver import create_driver
    from app.graph.queries import write_query
    from worker.outbox import process_batch

    w = world
    h, base = await _ready_customer(wealth_client, w)
    driver = create_driver(settings)
    engine = create_engine_for(settings, "worker")

    async def drain() -> None:
        for _ in range(50):
            if (await process_batch(engine, driver, settings, "test-erasure")).claimed == 0:
                break

    def wealth_nodes() -> int:
        auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
        with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as d:
            with d.session(database=settings.neo4j_database) as s:
                rec = s.run(
                    "MATCH (n {institution_id: $i}) WHERE n:InvestorGoal OR n:WealthPlan"
                    " RETURN count(n) AS c",
                    i=str(w["inst"]),
                ).single()
                return int(rec["c"]) if rec else 0

    try:
        await drain()
        assert wealth_nodes() > 0
        h = await _login(wealth_client, w["rm"])
        r = await _post(wealth_client, h, f"{base}/erasure-requests", {"reason": "asked"})
        assert r.status_code == 201, r.text
        c = await _login(wealth_client, w["compliance"])
        r = await _post(
            wealth_client,
            c,
            f"/api/v1/wealth/erasure-requests/{r.json()['request_id']}/decision",
            {"decision": "approve"},
        )
        assert r.status_code == 200, r.text
        await drain()
        assert wealth_nodes() == 0
        await _login(wealth_client, w["rm"])
        g = await wealth_client.get(f"/api/v1/customers/{w['key']}/graph")
        assert g.status_code == 200
        assert not {"has_goal", "has_plan"} & {e["kind"] for e in g.json()["edges"]}
    finally:
        await engine.dispose()
        await driver.close()
        auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
        with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as d:
            with d.session(database=settings.neo4j_database, default_access_mode=WRITE_ACCESS) as s:
                s.run(
                    write_query("test.cleanup_institution"), {"institution_id": str(w["inst"])}
                ).consume()
