"""Action queue (Phase 4 S7, CORE-09, GOV-02): follow-ups come only from current next-best-action
insights in scope; idempotent proposals; sales follow-ups need a branch manager who did not
propose them; outcomes and feedback are recorded with history; live updates respect scope."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import create_engine_for
from app.core.settings import Settings
from app.devtools.seed_users import ensure_default_rule_sets
from worker import insights

pytestmark = pytest.mark.integration


@pytest.fixture
async def worker_engine(settings: Settings, migrated_db: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine_for(settings, "worker")
    yield engine
    await engine.dispose()


@pytest.fixture
async def computed(
    worker_engine: AsyncEngine,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> uuid.UUID:
    inst = seed_institution("actions", seed=7)
    ensure_default_rule_sets(migrator, inst)
    await insights.enqueue_daily(worker_engine, institution_id=inst)
    while (await insights.process_refresh(worker_engine, batch=50)).claimed:
        pass
    return inst


async def _login(client: AsyncClient, user: dict[str, object]) -> str:
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])


def _action_insight(migrator: psycopg.Connection, inst: uuid.UUID, code: str) -> Any:
    """(insight_id, party_key, party_id) of a current action insight with this code whose
    customer has a current RM."""
    return migrator.execute(
        "SELECT i.insight_id, p.party_key, p.party_id FROM insight i"
        " JOIN decision_snapshot s ON s.snapshot_id = i.snapshot_id AND s.status = 'current'"
        " JOIN party p ON p.party_id = s.party_id"
        " JOIN rm_assignment a ON a.party_id = p.party_id AND a.system_to IS NULL"
        "   AND a.valid_to IS NULL"
        " WHERE i.institution_id = %s AND i.kind = 'action' AND i.code = %s"
        " ORDER BY i.insight_id LIMIT 1",
        (inst, code),
    ).fetchone()


def _sales_insight(migrator: psycopg.Connection, inst: uuid.UUID, party_id: Any) -> int:
    """A sales next-best-action in the party's current snapshot. Test fixture: the tiny seed may
    have no eligible candidate, so it is written here exactly as the engine would write it."""
    snap = migrator.execute(
        "SELECT snapshot_id FROM decision_snapshot WHERE party_id = %s AND status = 'current'",
        (party_id,),
    ).fetchone()
    assert snap is not None
    payload = {
        "kind": "discuss_product",
        "title": "Discuss card",
        "purpose": "sales",
        "reasons": [],
        "channels": ["email", "app"],
    }
    row = migrator.execute(
        "INSERT INTO insight (institution_id, snapshot_id, party_id, engine, kind, code, rank,"
        " payload) VALUES (%s, %s, %s, 'next_best_action', 'action', 'discuss_product', 90, %s)"
        " RETURNING insight_id",
        (inst, snap[0], party_id, json.dumps(payload)),
    ).fetchone()
    assert row is not None
    return int(row[0])


async def test_action_lifecycle_scope_and_four_eyes(
    app_client: AsyncClient,
    computed: uuid.UUID,
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> None:
    inst = computed
    service = _action_insight(migrator, inst, "no_action")
    assert service is not None
    no_action_id, key, party_id = service
    rm_key, branch = rm_of(inst, key)
    rm = make_user(inst, "rm", rm_key=rm_key)
    manager = make_user(inst, "manager", branch_code=branch)
    other_rm = make_user(inst, "rm", rm_key="RM-NOBODY")

    # "No action" is a valid, recorded outcome.
    csrf = await _login(app_client, rm)
    h = {"x-csrf-token": csrf, "Idempotency-Key": "test-noaction-0001"}
    r = await app_client.post("/api/v1/actions", json={"insight_id": no_action_id}, headers=h)
    assert r.status_code == 201, r.text
    done = r.json()
    assert done["status"] == "done" and done["outcome"] == "no_action_chosen"
    assert done["purpose"] == "none" and done["customer_id"] == key
    # Same key, same body: the same task. Same key, other body: refused.
    r = await app_client.post("/api/v1/actions", json={"insight_id": no_action_id}, headers=h)
    assert r.status_code == 201 and r.json()["action_id"] == done["action_id"]
    r = await app_client.post(
        "/api/v1/actions", json={"insight_id": no_action_id, "note": "x"}, headers=h
    )
    assert r.status_code == 409
    # The key is required, and only insights, never free-form actions, are accepted.
    r = await app_client.post(
        "/api/v1/actions", json={"insight_id": no_action_id}, headers={"x-csrf-token": csrf}
    )
    assert r.status_code == 422
    r = await app_client.post(
        "/api/v1/actions",
        json={"insight_id": no_action_id, "purpose": "service", "title": "send money"},
        headers={**h, "Idempotency-Key": "test-extra-0001"},
    )
    assert r.status_code == 422
    # A candidate is not an action.
    cand = migrator.execute(
        "SELECT insight_id FROM insight WHERE institution_id = %s AND kind <> 'action' LIMIT 1",
        (inst,),
    ).fetchone()
    assert cand is not None
    r = await app_client.post(
        "/api/v1/actions",
        json={"insight_id": cand[0]},
        headers={**h, "Idempotency-Key": "test-cand-0001"},
    )
    assert r.status_code in {404, 422}

    # Sales follow-up: needs a consented channel, then waits for the manager.
    sales_id = _sales_insight(migrator, inst, party_id)
    hs = {**h, "Idempotency-Key": "test-sales-0001"}
    r = await app_client.post("/api/v1/actions", json={"insight_id": sales_id}, headers=hs)
    assert r.status_code == 422 and "channel" in r.json()["detail"]
    r = await app_client.post(
        "/api/v1/actions", json={"insight_id": sales_id, "channel": "phone"}, headers=hs
    )
    assert r.status_code == 422  # not a consented channel
    r = await app_client.post(
        "/api/v1/actions",
        json={"insight_id": sales_id, "channel": "email", "note": "Asked about cards"},
        headers=hs,
    )
    assert r.status_code == 201, r.text
    sale = r.json()
    assert sale["status"] == "pending_approval" and sale["purpose"] == "sales"
    assert sale["can_review"] is False and sale["can_close"] is True  # may withdraw
    r = await app_client.post(
        "/api/v1/actions",
        json={"insight_id": sales_id, "channel": "email"},
        headers={**h, "Idempotency-Key": "test-sales-0002"},
    )
    assert r.status_code == 409  # already in the queue
    url = f"/api/v1/actions/{sale['action_id']}"
    r = await app_client.post(f"{url}/review", json={"decision": "approve"}, headers=h)
    assert r.status_code == 403  # RMs do not approve
    r = await app_client.post(f"{url}/close", json={"outcome": "completed"}, headers=h)
    assert r.status_code == 409  # pending: only withdrawal

    # Another RM sees none of it.
    csrf_o = await _login(app_client, other_rm)
    r = await app_client.get("/api/v1/actions")
    assert r.status_code == 200 and r.json()["total"] == 0
    assert (await app_client.get(url)).status_code == 404
    r = await app_client.post(
        f"{url}/close",
        json={"outcome": "no_longer_relevant"},
        headers={"x-csrf-token": csrf_o},
    )
    assert r.status_code == 404
    r = await app_client.post(
        "/api/v1/actions",
        json={"insight_id": no_action_id},
        headers={"x-csrf-token": csrf_o, "Idempotency-Key": "test-other-0001"},
    )
    assert r.status_code == 404

    # The branch manager approves; a manager's own sales proposal needs someone else.
    csrf_m = await _login(app_client, manager)
    hm = {"x-csrf-token": csrf_m}
    r = await app_client.get("/api/v1/actions", params={"needs_my_review": "true"})
    assert [a["action_id"] for a in r.json()["items"]] == [sale["action_id"]]
    assert r.json()["items"][0]["can_review"] is True
    r = await app_client.post(
        f"{url}/review", json={"decision": "approve", "note": "ok"}, headers=hm
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "open" and r.json()["reviewed_by_name"]
    r = await app_client.post(f"{url}/review", json={"decision": "reject"}, headers=hm)
    assert r.status_code == 409  # already decided
    migrator.execute(
        "UPDATE action_task SET status = 'cancelled', outcome = 'no_longer_relevant',"
        " closed_at = now() WHERE action_id = %s",
        (sale["action_id"],),
    )
    r = await app_client.post(
        "/api/v1/actions",
        json={"insight_id": sales_id, "channel": "app"},
        headers={**hm, "Idempotency-Key": "test-mgr-sale-01"},
    )
    assert r.status_code == 201, r.text
    own = r.json()
    assert own["can_review"] is False
    r = await app_client.post(
        f"/api/v1/actions/{own['action_id']}/review", json={"decision": "approve"}, headers=hm
    )
    assert r.status_code == 403
    with pytest.raises(psycopg.errors.CheckViolation):  # the database refuses it too
        migrator.execute(
            "UPDATE action_task SET reviewed_by = created_by WHERE action_id = %s",
            (own["action_id"],),
        )

    # The RM records the outcome and feedback; history shows every step.
    migrator.execute(
        "UPDATE action_task SET status = 'open', reviewed_by = %s, reviewed_at = now()"
        " WHERE action_id = %s",
        (rm["user_id"], own["action_id"]),
    )
    csrf = await _login(app_client, rm)
    h = {"x-csrf-token": csrf}
    oid = own["action_id"]
    r = await app_client.post(
        f"/api/v1/actions/{oid}/close", json={"outcome": "customer_declined"}, headers=h
    )
    assert r.status_code == 403  # assigned to the manager who proposed it
    csrf_m = await _login(app_client, manager)
    r = await app_client.post(
        f"/api/v1/actions/{oid}/close",
        json={"outcome": "customer_declined", "note": "Not interested now"},
        headers={"x-csrf-token": csrf_m},
    )
    assert r.status_code == 200 and r.json()["status"] == "done"
    r = await app_client.post(
        f"/api/v1/actions/{oid}/close",
        json={"outcome": "completed"},
        headers={"x-csrf-token": csrf_m},
    )
    assert r.status_code == 409
    r = await app_client.post(
        f"/api/v1/actions/{oid}/feedback",
        json={"feedback": "not_useful", "reason": "bad_timing"},
        headers={"x-csrf-token": csrf_m},
    )
    assert r.status_code == 200 and r.json()["feedback"] == "not_useful"
    detail = (await app_client.get(f"/api/v1/actions/{oid}")).json()
    assert [e["event"] for e in detail["events"]] == ["created", "closed", "feedback"]

    audited = migrator.execute(
        "SELECT array_agg(DISTINCT action) FROM audit_event WHERE institution_id = %s"
        " AND action LIKE 'action.%%'",
        (inst,),
    ).fetchone()
    assert audited is not None
    assert {"action.propose", "action.approve", "action.close"} <= set(audited[0])


async def test_action_stream_respects_scope(
    app_client: AsyncClient,
    computed: uuid.UUID,
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> None:
    inst = computed
    found = _action_insight(migrator, inst, "no_action")
    assert found is not None
    insight_id, key, _ = found
    rm_key, _ = rm_of(inst, key)
    rm = make_user(inst, "rm", rm_key=rm_key)
    other = make_user(inst, "rm", rm_key="RM-NOBODY")
    csrf = await _login(app_client, rm)
    r = await app_client.post(
        "/api/v1/actions",
        json={"insight_id": insight_id},
        headers={"x-csrf-token": csrf, "Idempotency-Key": "test-stream-0001"},
    )
    assert r.status_code == 201
    action_id = r.json()["action_id"]

    r = await app_client.get("/api/v1/actions/stream", params={"after": 0, "max_seconds": 1})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [
        json.loads(line.removeprefix("data: "))
        for line in r.text.splitlines()
        if line.startswith("data: ")
    ]
    assert {e["action_id"] for e in events} == {action_id}
    assert [e["event"] for e in events] == ["created", "closed"]
    assert "id: " in r.text and "retry: " in r.text

    await _login(app_client, other)
    r = await app_client.get("/api/v1/actions/stream", params={"after": 0, "max_seconds": 1})
    assert r.status_code == 200
    assert "data: " not in r.text  # nothing outside scope

    await _login(app_client, make_user(inst, "admin"))
    r = await app_client.get("/api/v1/actions/stream", params={"max_seconds": 1})
    assert r.status_code == 403


async def test_team_summary_counts_branch_only(
    app_client: AsyncClient,
    computed: uuid.UUID,
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> None:
    inst = computed
    found = _action_insight(migrator, inst, "no_action")
    assert found is not None
    insight_id, key, _ = found
    rm_key, branch = rm_of(inst, key)
    rm = make_user(inst, "rm", rm_key=rm_key)
    manager = make_user(inst, "manager", branch_code=branch)
    elsewhere = make_user(inst, "manager", branch_code="BR-NOWHERE")
    compliance = make_user(inst, "compliance")

    csrf = await _login(app_client, rm)
    r = await app_client.post(
        "/api/v1/actions",
        json={"insight_id": insight_id},
        headers={"x-csrf-token": csrf, "Idempotency-Key": "team-noaction-0001"},
    )
    assert r.status_code == 201, r.text
    action_id = r.json()["action_id"]
    r = await app_client.post(
        f"/api/v1/actions/{action_id}/feedback",
        json={"feedback": "useful", "reason": "accurate"},
        headers={"x-csrf-token": csrf},
    )
    assert r.status_code == 200, r.text
    # Relationship managers do not see team figures.
    assert (await app_client.get("/api/v1/actions/team")).status_code == 403

    await _login(app_client, manager)
    r = await app_client.get("/api/v1/actions/team", params={"window_days": 30})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["window_days"] == 30
    mine = [m for m in body["members"] if m["user_name"] == "Synthetic rm"]
    assert len(mine) == 1
    assert mine[0]["closed_in_window"] == 1
    assert mine[0]["outcomes"] == {"no_action_chosen": 1}
    assert mine[0]["useful"] == 1 and mine[0]["not_useful"] == 0
    assert body["outcomes"]["no_action_chosen"] >= 1
    assert "not measure performance" in body["note"]
    assert (
        await app_client.get("/api/v1/actions/team", params={"window_days": 0})
    ).status_code == 422

    # A manager of another branch sees none of it.
    await _login(app_client, elsewhere)
    r = await app_client.get("/api/v1/actions/team")
    assert r.status_code == 200
    assert r.json()["members"] == [] and r.json()["outcomes"] == {}

    # Compliance has no approval role here.
    await _login(app_client, compliance)
    assert (await app_client.get("/api/v1/actions/team")).status_code == 403
