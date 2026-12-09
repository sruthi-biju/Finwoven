"""Pipeline health (CORE-04): pending and quarantined events, oldest pending age, measured
projection lag and worker liveness, scoped to the caller's institution and permission."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable

import psycopg
import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.integration

URL = "/api/v1/admin/pipeline-health"


def _event(
    migrator: psycopg.Connection,
    inst: uuid.UUID,
    *,
    age_s: int,
    lag_s: int | None = None,
    quarantined: bool = False,
) -> None:
    migrator.execute(
        "INSERT INTO outbox_event (event_id, institution_id, aggregate_type, aggregate_id,"
        " event_type, payload, created_at, processed_at, quarantined_at, attempts)"
        " VALUES (%s, %s, 'party', 'x', 'party.changed', %s,"
        "  now() - make_interval(secs => %s),"
        "  CASE WHEN %s::int IS NULL THEN NULL"
        "       ELSE now() - make_interval(secs => %s) + make_interval(secs => %s::int) END,"
        "  CASE WHEN %s THEN now() END, 1)",
        (
            uuid.uuid4(),
            inst,
            json.dumps({"party_id": str(uuid.uuid4())}),
            age_s,
            lag_s,
            age_s,
            lag_s,
            quarantined,
        ),
    )


def _heartbeat(migrator: psycopg.Connection, alive: bool) -> None:
    migrator.execute(
        "INSERT INTO job_lease (name, owner, leased_until, heartbeat_at)"
        " VALUES ('outbox-projector', 'test', now() + %s * interval '1 minute', now())"
        " ON CONFLICT (name) DO UPDATE SET owner = 'test', leased_until = EXCLUDED.leased_until,"
        " heartbeat_at = now()",
        (1 if alive else -1,),
    )


async def _login(client: AsyncClient, user: dict[str, object]) -> None:
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text


async def test_pipeline_health_measures_lag(
    app_client: AsyncClient,
    migrator: psycopg.Connection,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    inst, other = make_institution("ph"), make_institution("ph-other")
    for lag in (1, 2, 3, 4, 10):
        _event(migrator, inst, age_s=600, lag_s=lag)
    _event(migrator, inst, age_s=120)  # pending for two minutes
    _event(migrator, inst, age_s=300, quarantined=True)
    _event(migrator, other, age_s=5000)  # another institution's backlog is not counted
    _heartbeat(migrator, alive=True)

    await _login(app_client, make_user(inst, "admin"))
    r = await app_client.get(URL)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pending_events"] == 1 and body["quarantined_events"] == 1
    assert 119 <= body["oldest_pending_seconds"] < 300
    assert body["status"] == "lagging"
    lag = body["projection_lag"]
    assert lag["window_events"] == 5
    assert lag["p50_seconds"] == pytest.approx(3, abs=0.01)
    assert lag["max_seconds"] == pytest.approx(10, abs=0.01)
    assert body["worker_alive"] is True

    _heartbeat(migrator, alive=False)
    assert (await app_client.get(URL)).json()["status"] == "stalled"

    await _login(app_client, make_user(other, "compliance"))
    body = (await app_client.get(URL)).json()
    assert body["pending_events"] == 1 and body["projection_lag"]["window_events"] == 0
    _heartbeat(migrator, alive=True)
    # Leave no pending events behind for worker tests that drain the shared outbox.
    migrator.execute(
        "UPDATE outbox_event SET processed_at = now() WHERE institution_id IN (%s, %s)"
        " AND processed_at IS NULL",
        (inst, other),
    )


async def test_pipeline_health_needs_permission(
    app_client: AsyncClient,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    assert (await app_client.get(URL)).status_code == 401
    await _login(app_client, make_user(make_institution("ph-rm"), "rm"))
    r = await app_client.get(URL)
    assert r.status_code == 403
    assert r.headers["content-type"].startswith("application/problem+json")
