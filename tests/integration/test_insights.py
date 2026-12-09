"""Insights, evidence and decision snapshots (Phase 3 S7, CORE-05..08): the worker computes and
stores snapshots; a replay at the stored cutoff with the stored rule versions reproduces them; a
recomputation supersedes without deleting; the API shows what was current at a time, with
evidence, under today's authorization; RMs review needs; missing rules mean nothing runs."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import create_engine_for, tenant_transaction
from app.core.settings import Settings
from app.devtools.seed_users import ensure_default_rule_sets
from app.intelligence import runner
from worker import insights

pytestmark = pytest.mark.integration


@pytest.fixture
async def worker_engine(settings: Settings, migrated_db: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine_for(settings, "worker")
    yield engine
    await engine.dispose()


async def _drain(engine: AsyncEngine) -> int:
    total = 0
    while True:
        r = await insights.process_refresh(engine, batch=50)
        assert r.failed == 0
        total += r.computed
        if not r.claimed:
            return total


async def _login(client: AsyncClient, user: dict[str, object]) -> str:
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])


@pytest.fixture
async def computed(
    worker_engine: AsyncEngine,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> uuid.UUID:
    inst = seed_institution("insights", seed=7)
    ensure_default_rule_sets(migrator, inst)
    queued = await insights.enqueue_daily(worker_engine, institution_id=inst)
    assert queued >= 1
    assert await _drain(worker_engine) >= 1
    return inst


async def test_snapshots_for_every_party_and_replay(
    computed: uuid.UUID, worker_engine: AsyncEngine, migrator: psycopg.Connection
) -> None:
    inst = computed
    parties = migrator.execute(
        "SELECT count(*) FROM party WHERE institution_id = %s AND status <> 'merged'", (inst,)
    ).fetchone()
    current = migrator.execute(
        "SELECT count(*), count(*) FILTER (WHERE cardinality(missing_engines) = 0)"
        " FROM decision_snapshot WHERE institution_id = %s AND status = 'current'",
        (inst,),
    ).fetchone()
    assert parties is not None and current == (parties[0], parties[0])
    # no_action is always present, exactly once per snapshot
    no_action = migrator.execute(
        "SELECT count(*) FROM insight WHERE institution_id = %s AND code = 'no_action'", (inst,)
    ).fetchone()
    assert no_action == (parties[0],)
    # every candidate and every inferred or explicit need cites evidence
    uncited = migrator.execute(
        "SELECT count(*) FROM insight i WHERE i.institution_id = %s"
        " AND (i.kind = 'candidate' OR (i.kind = 'need' AND i.payload->>'kind' <> 'unknown'))"
        " AND NOT EXISTS (SELECT 1 FROM insight_evidence e WHERE e.institution_id ="
        " i.institution_id AND e.insight_id = i.insight_id)",
        (inst,),
    ).fetchone()
    assert uncited == (0,)

    snaps = migrator.execute(
        "SELECT snapshot_id FROM decision_snapshot WHERE institution_id = %s ORDER BY snapshot_id",
        (inst,),
    ).fetchall()
    for (snap,) in snaps:
        async with tenant_transaction(worker_engine, inst) as conn:
            out, stored = await runner.replay(conn, snap)
        assert runner.comparable(out) == stored, snap


async def test_recompute_supersedes_and_keeps_history(
    computed: uuid.UUID, worker_engine: AsyncEngine, migrator: psycopg.Connection
) -> None:
    inst = computed
    party = migrator.execute(
        "SELECT party_id, snapshot_id FROM decision_snapshot WHERE institution_id = %s"
        " AND status = 'current' LIMIT 1",
        (inst,),
    ).fetchone()
    assert party is not None
    new = await insights.refresh_party(worker_engine, inst, party[0], "manual")
    rows = migrator.execute(
        "SELECT snapshot_id, status, supersede_reason FROM decision_snapshot"
        " WHERE institution_id = %s AND party_id = %s ORDER BY snapshot_id",
        (inst, party[0]),
    ).fetchall()
    assert rows == [(party[1], "superseded", "manual"), (new, "current", None)]


async def test_engines_without_approved_rules_do_not_run(
    worker_engine: AsyncEngine,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> None:
    inst = seed_institution("insights-norules", seed=7)
    party = migrator.execute(
        "SELECT party_id FROM party WHERE institution_id = %s LIMIT 1", (inst,)
    ).fetchone()[0]
    snap = await insights.refresh_party(worker_engine, inst, party, "manual")
    row = migrator.execute(
        "SELECT missing_engines, (SELECT count(*) FROM insight WHERE snapshot_id = %s)"
        " FROM decision_snapshot WHERE snapshot_id = %s",
        (snap, snap),
    ).fetchone()
    assert row is not None
    assert sorted(row[0]) == ["churn", "needs", "next_best_action", "opportunity"]
    assert row[1] == 0


async def test_api_insights_evidence_and_review(
    computed: uuid.UUID,
    app_client: AsyncClient,
    migrator: psycopg.Connection,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> None:
    inst = computed
    key, first = migrator.execute(
        "SELECT p.party_key, s.computed_at FROM decision_snapshot s JOIN party p"
        " USING (institution_id, party_id) WHERE s.institution_id = %s AND s.status = 'current'"
        " AND EXISTS (SELECT 1 FROM insight i WHERE i.snapshot_id = s.snapshot_id"
        "   AND i.kind = 'need' AND i.review_status = 'open')"
        " AND EXISTS (SELECT 1 FROM rm_assignment a WHERE a.party_id = s.party_id"
        "   AND a.system_to IS NULL AND a.valid_from <= CURRENT_DATE"
        "   AND (a.valid_to IS NULL OR a.valid_to > CURRENT_DATE)) LIMIT 1",
        (inst,),
    ).fetchone()
    rm = make_user(inst, "rm", rm_key=rm_of(inst, key)[0])
    csrf = await _login(app_client, rm)
    r = await app_client.get(f"/api/v1/customers/{key}/insights")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "not predictions" in body["disclaimer"].lower()
    assert body["snapshot"]["rule_versions"]["churn"] == 1
    assert "uncalibrated" in body["snapshot"]["rule_labels"]["churn"]
    assert body["actions"][-1]["code"] == "no_action" or any(
        a["code"] == "no_action" for a in body["actions"]
    )
    assert body["churn"]["code"] in ("none", "watch", "attention", "unknown")

    # Before anything was computed there is nothing to show (not an empty "all clear").
    before = (first - timedelta(seconds=1)).astimezone(UTC).isoformat()
    assert (
        await app_client.get(f"/api/v1/customers/{key}/insights", params={"known_at": before})
    ).status_code == 404
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert (
        await app_client.get(f"/api/v1/customers/{key}/insights", params={"known_at": future})
    ).status_code == 422

    need = body["needs"][0]
    ev = await app_client.get(f"/api/v1/evidence/{need['insight_id']}")
    assert ev.status_code == 200
    assert ev.json()["insight"]["evidence"] == need["evidence"]
    assert ev.json()["customer_id"] == key

    ok = await app_client.post(
        f"/api/v1/insights/{need['insight_id']}/review",
        json={"decision": "confirm", "note": "customer confirmed"},
        headers={"x-csrf-token": csrf},
    )
    assert ok.status_code == 200 and ok.json()["review_status"] == "confirmed"
    again = await app_client.post(
        f"/api/v1/insights/{need['insight_id']}/review",
        json={"decision": "dismiss"},
        headers={"x-csrf-token": csrf},
    )
    assert again.status_code == 409
    action = body["actions"][0]
    not_need = await app_client.post(
        f"/api/v1/insights/{action['insight_id']}/review",
        json={"decision": "confirm"},
        headers={"x-csrf-token": csrf},
    )
    assert not_need.status_code == 409

    # Compliance can read but not review needs.
    csrf = await _login(app_client, make_user(inst, "compliance"))
    assert (
        await app_client.post(
            f"/api/v1/insights/{need['insight_id']}/review",
            json={"decision": "dismiss"},
            headers={"x-csrf-token": csrf},
        )
    ).status_code == 403

    # Another institution sees nothing, not even that the insight exists.
    other = make_institution("insights-other")
    await _login(app_client, make_user(other, "rm"))
    assert (await app_client.get(f"/api/v1/customers/{key}/insights")).status_code == 404
    assert (await app_client.get(f"/api/v1/evidence/{need['insight_id']}")).status_code == 404
    # ... whatever time is asked (404 before the time checks).
    future = await app_client.get(
        f"/api/v1/customers/{key}/insights", params={"known_at": "2999-01-01T00:00:00Z"}
    )
    assert future.status_code == 404

    audit = migrator.execute(
        "SELECT action FROM audit_event WHERE institution_id = %s AND target_type = 'insight'",
        (inst,),
    ).fetchall()
    assert audit == [("insight.need.confirmed",)]


async def test_party_changed_for_unknown_party_is_poison(
    worker_engine: AsyncEngine, make_institution: Callable[[str], uuid.UUID]
) -> None:
    """A party.changed event naming a missing or malformed party can never succeed, so the
    insight queueing step reports it as poison (quarantine), not as a retryable error."""
    from worker.outbox import _queue_insights
    from worker.projector import OutboxEvent, PoisonEventError

    inst = make_institution("insights-poison")
    for payload in ({"party_id": "not-a-uuid"}, {"party_id": str(uuid.uuid4())}, {}):
        event = OutboxEvent(
            outbox_id=0,
            event_id=uuid.uuid4(),
            institution_id=inst,
            event_type="party.changed",
            payload=payload,
            attempts=0,
        )
        with pytest.raises(PoisonEventError):
            await _queue_insights(worker_engine, event)


async def test_customer_scope_on_insights_evidence_and_review(
    computed: uuid.UUID,
    app_client: AsyncClient,
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
) -> None:
    """GOV-01: an RM reaches only their own customers' insights, evidence and needs; compliance
    needs a stated purpose and every read is audited with it; history reads are audited."""
    inst = computed
    rows = migrator.execute(
        "SELECT r.rm_key, p.party_key, i.insight_id FROM insight i"
        " JOIN decision_snapshot s ON s.snapshot_id = i.snapshot_id AND s.status = 'current'"
        " JOIN party p ON p.party_id = i.party_id"
        " JOIN rm_assignment a ON a.party_id = i.party_id AND a.system_to IS NULL"
        "   AND a.valid_from <= CURRENT_DATE AND (a.valid_to IS NULL OR a.valid_to > CURRENT_DATE)"
        " JOIN relationship_manager r ON r.rm_id = a.rm_id"
        " WHERE i.institution_id = %s AND i.kind = 'need' AND i.review_status = 'open'"
        " ORDER BY r.rm_key, p.party_key",
        (inst,),
    ).fetchall()
    by_rm: dict[str, tuple[str, int]] = {}
    for rm_key, key, insight_id in rows:
        by_rm.setdefault(rm_key, (key, insight_id))
    assert len(by_rm) >= 2, "needs customers of two RMs"
    (rm_a, (key_a, need_a)), (_, (key_b, need_b)) = list(by_rm.items())[:2]

    csrf = await _login(app_client, make_user(inst, "rm", rm_key=rm_a))
    assert (await app_client.get(f"/api/v1/customers/{key_a}/insights")).status_code == 200
    assert (await app_client.get(f"/api/v1/customers/{key_b}/insights")).status_code == 404
    assert (await app_client.get(f"/api/v1/evidence/{need_a}")).status_code == 200
    assert (await app_client.get(f"/api/v1/evidence/{need_b}")).status_code == 404
    review = await app_client.post(
        f"/api/v1/insights/{need_b}/review",
        json={"decision": "dismiss"},
        headers={"x-csrf-token": csrf},
    )
    assert review.status_code == 404
    past = datetime.now(UTC).isoformat()
    assert (
        await app_client.get(f"/api/v1/customers/{key_a}/insights", params={"known_at": past})
    ).status_code == 200

    await _login(app_client, make_user(inst, "compliance"))
    assert (await app_client.get(f"/api/v1/customers/{key_b}/insights")).status_code == 403
    bad = await app_client.get(
        f"/api/v1/customers/{key_b}/insights", headers={"X-Finwoven-Purpose": "curiosity"}
    )
    assert bad.status_code == 422
    ok = await app_client.get(
        f"/api/v1/evidence/{need_b}", headers={"X-Finwoven-Purpose": "complaint_review"}
    )
    assert ok.status_code == 200

    audit = migrator.execute(
        "SELECT actor_type, target_id, details->>'view', details->>'purpose',"
        " (details->>'historical')::boolean FROM audit_event"
        " WHERE institution_id = %s AND action = 'customer.read' ORDER BY occurred_at",
        (inst,),
    ).fetchall()
    assert ("user", key_a, "insights", "relationship_service", True) in audit
    assert ("user", key_b, "evidence", "complaint_review", False) in audit
    assert not any(row[1] == key_a and not row[4] for row in audit)  # own, current: not logged


async def test_portfolio_and_attention_sort(
    computed: uuid.UUID,
    app_client: AsyncClient,
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
) -> None:
    """The portfolio counts and the attention-sorted list agree with the stored snapshots, and an
    RM's portfolio covers only their own customers."""
    inst = computed
    await _login(app_client, make_user(inst, "compliance"))
    audit = {"X-Finwoven-Purpose": "audit_review"}
    whole = (await app_client.get("/api/v1/portfolio", headers=audit)).json()
    tiers = dict(
        migrator.execute(
            "SELECT i.code, count(*) FROM insight i JOIN decision_snapshot s"
            " ON s.snapshot_id = i.snapshot_id AND s.status = 'current'"
            " WHERE i.institution_id = %s AND i.kind = 'flag' GROUP BY i.code",
            (inst,),
        ).fetchall()
    )
    assert whole["scope"] == "institution" and whole["purpose"] == "audit_review"
    for tier in ("attention", "watch", "unknown", "none"):
        assert whole["attention"][tier] == tiers.get(tier, 0)
    assert whole["attention"]["not_computed"] == 0
    assert "not probabilities" in whole["note"]

    listed = (
        await app_client.get("/api/v1/customers", headers=audit, params={"limit": 100})
    ).json()["items"]
    rank = {"attention": 0, "watch": 1, "unknown": 2, "none": 3, None: 4}
    order = [rank[c["attention"]] for c in listed]
    assert order == sorted(order)
    watch = (
        await app_client.get(
            "/api/v1/customers", headers=audit, params={"attention": "watch", "limit": 100}
        )
    ).json()
    assert watch["total"] == tiers.get("watch", 0)
    assert all(c["attention"] == "watch" for c in watch["items"])

    rm_key = next(c["rm_id"] for c in listed if c["rm_id"])
    await _login(app_client, make_user(inst, "rm", rm_key=rm_key))
    mine = (await app_client.get("/api/v1/portfolio")).json()
    assert mine["scope"] == "rm"
    assert mine["customers"] == sum(1 for c in listed if c["rm_id"] == rm_key)


async def test_daily_check_finds_every_institution(
    worker_engine: AsyncEngine,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> None:
    """The worker's daily check runs without an institution context: it must still see every
    institution (and then queue each one's customers in that institution's own scope)."""
    inst = seed_institution("insights-daily", seed=7)
    queued = await insights.enqueue_daily(worker_engine)
    mine = migrator.execute(
        "SELECT count(*) FROM insight_refresh WHERE institution_id = %s", (inst,)
    ).fetchone()
    parties = migrator.execute(
        "SELECT count(*) FROM party WHERE institution_id = %s AND status <> 'merged'", (inst,)
    ).fetchone()
    # Leave other (older test) institutions' queues as they were.
    migrator.execute("DELETE FROM insight_refresh WHERE institution_id <> %s", (inst,))
    assert queued >= parties[0] and mine == parties
