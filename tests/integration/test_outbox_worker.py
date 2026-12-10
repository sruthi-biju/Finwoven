"""Outbox -> Neo4j projection: wake-up, idempotency, crash replay, retries and quarantine (CORE-04)."""

from __future__ import annotations

import asyncio
import json
import socket
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, date, datetime
from typing import Any

import psycopg
import pytest
from neo4j import WRITE_ACCESS, AsyncDriver

from app.core.db import create_engine_for
from app.core.settings import Settings
from app.graph.driver import GraphReader, create_driver
from app.graph.queries import write_query
from worker import insights as worker_insights
from worker import main as worker_main
from worker import projector
from worker.outbox import process_batch
from worker.party_state import read_party
from worker.projector import OutboxEvent

pytestmark = pytest.mark.integration


def party_ids(migrator: psycopg.Connection, inst: uuid.UUID) -> list[uuid.UUID]:
    """Parties of a seeded institution, those holding the most accounts first."""
    rows = migrator.execute(
        "SELECT p.party_id FROM party p LEFT JOIN account_holder h ON h.party_id = p.party_id"
        " AND h.institution_id = p.institution_id"
        " WHERE p.institution_id = %s GROUP BY p.party_id, p.party_key"
        " ORDER BY count(h.account_id) DESC, p.party_key",
        (inst,),
    ).fetchall()
    return [r[0] for r in rows]


@pytest.fixture
def enqueue(migrator: psycopg.Connection) -> Callable[..., uuid.UUID]:
    def _enqueue(
        institution_id: uuid.UUID,
        party_id: uuid.UUID | None = None,
        *,
        event_type: str = "party.changed",
        payload: dict[str, Any] | None = None,
    ) -> uuid.UUID:
        event_id = uuid.uuid4()
        body = payload if payload is not None else {"party_id": str(party_id or uuid.uuid4())}
        migrator.execute(
            "INSERT INTO outbox_event (event_id, institution_id, aggregate_type, aggregate_id, "
            "event_type, payload) VALUES (%s, %s, 'party', %s, %s, %s)",
            (
                event_id,
                institution_id,
                str(body.get("party_id", "x")),
                event_type,
                json.dumps(body),
            ),
        )
        return event_id

    return _enqueue


def outbox_row(migrator: psycopg.Connection, event_id: uuid.UUID) -> dict[str, Any]:
    cur = migrator.execute(
        "SELECT processed_at, quarantined_at, attempts, last_error, available_at, leased_until "
        "FROM outbox_event WHERE event_id = %s",
        (event_id,),
    )
    cols = [d.name for d in cur.description or []]
    row = cur.fetchone()
    assert row is not None
    return dict(zip(cols, row, strict=True))


@pytest.fixture
async def driver(settings: Settings, neo4j_available: None) -> AsyncIterator[AsyncDriver]:
    d = create_driver(settings)
    yield d
    await d.close()


@pytest.fixture
def neo4j_namespace(
    settings: Settings, make_institution: Callable[[str], uuid.UUID]
) -> Iterator[list[uuid.UUID]]:
    """Institutions whose Neo4j nodes are deleted after the test (test-<run id> namespace)."""
    created: list[uuid.UUID] = []
    yield created
    from neo4j import GraphDatabase

    auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
    with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as d:
        with d.session(database=settings.neo4j_database, default_access_mode=WRITE_ACCESS) as s:
            for inst in created:
                s.run(
                    write_query("test.cleanup_institution"), {"institution_id": str(inst)}
                ).consume()


async def drain(settings: Settings, driver: AsyncDriver, owner: str = "test-worker") -> None:
    engine = create_engine_for(settings, "worker")
    try:
        for _ in range(10):
            result = await process_batch(engine, driver, settings, owner)
            if result.claimed == 0:
                return
    finally:
        await engine.dispose()


async def graph(
    settings: Settings, driver: AsyncDriver, inst: uuid.UUID, party_key: str
) -> list[dict[str, Any]]:
    return await GraphReader(driver, settings.neo4j_database).run(
        "party.graph",
        institution_id=str(inst),
        party_key=party_key,
        valid_at=datetime.now(UTC).date(),
        known_at=datetime.now(UTC),
        limit=1000,
    )


async def expected_state(
    settings: Settings, inst: uuid.UUID, party_id: uuid.UUID
) -> dict[str, Any]:
    engine = create_engine_for(settings, "worker")
    try:
        state = await read_party(engine, inst, party_id)
    finally:
        await engine.dispose()
    assert state is not None
    return state


def visible_now(state: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The versions a current read should see: valid today and not superseded."""
    today = datetime.now(UTC).date()

    def visible(i: dict[str, Any]) -> bool:
        return (
            (i["valid_from"] is None or date.fromisoformat(i["valid_from"]) <= today)
            and (i["valid_to"] is None or date.fromisoformat(i["valid_to"]) > today)
            and i["system_to"] is None
        )

    return {k: [i for i in v if visible(i)] for k, v in state.items() if k != "party"}


def edge_count(state: dict[str, Any]) -> int:
    return sum(len(v) for v in visible_now(state).values())


@pytest.mark.neo4j
async def test_event_projected_once(
    settings: Settings,
    driver: AsyncDriver,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    neo4j_namespace: list[uuid.UUID],
    enqueue: Callable[..., uuid.UUID],
) -> None:
    inst = seed_institution("w")
    neo4j_namespace.append(inst)
    party_id = party_ids(migrator, inst)[0]
    event_id = enqueue(inst, party_id)
    await drain(settings, driver)
    row = outbox_row(migrator, event_id)
    assert row["processed_at"] is not None
    assert row["attempts"] == 1
    state = await expected_state(settings, inst, party_id)
    rows = await graph(settings, driver, inst, state["party"]["key"])
    assert len(rows) == 1
    assert rows[0]["party"]["synthetic"] is True
    assert rows[0]["party"]["display_name"].endswith("(synthetic)")
    assert len(rows[0]["neighbours"]) == edge_count(state) > 0
    held = sorted(n["node"]["key"] for n in rows[0]["neighbours"] if n["rel"] == "HOLDS")
    now = visible_now(state)
    assert held == sorted(
        i["key"] for k in ("accounts", "loans", "cards", "policies", "holdings") for i in now[k]
    )
    checkpoint = migrator.execute(
        "SELECT last_outbox_id FROM projection_checkpoint WHERE projection = 'neo4j'"
    ).fetchone()
    assert checkpoint is not None and checkpoint[0] > 0


@pytest.mark.neo4j
async def test_crash_replay_creates_no_duplicate(
    settings: Settings,
    driver: AsyncDriver,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    neo4j_namespace: list[uuid.UUID],
    enqueue: Callable[..., uuid.UUID],
) -> None:
    inst = seed_institution("w")
    neo4j_namespace.append(inst)
    party_id = party_ids(migrator, inst)[0]
    event_id = enqueue(inst, party_id)
    payload = {"party_id": str(party_id)}
    # Simulate a worker that wrote to Neo4j and crashed before acknowledging in PostgreSQL.
    event = OutboxEvent(0, event_id, inst, "party.changed", payload, 1)
    engine = create_engine_for(settings, "worker")
    try:
        assert await projector.apply(driver, settings.neo4j_database, event, engine) is True
        assert await projector.apply(driver, settings.neo4j_database, event, engine) is False
    finally:
        await engine.dispose()
    await drain(settings, driver)
    assert outbox_row(migrator, event_id)["processed_at"] is not None
    # Replaying a processed event (e.g. rebuild) is also a no-op, and a second event for the
    # same party rebuilds the same subgraph instead of adding to it.
    migrator.execute("UPDATE outbox_event SET processed_at = NULL WHERE event_id = %s", (event_id,))
    enqueue(inst, party_id)
    await drain(settings, driver)
    state = await expected_state(settings, inst, party_id)
    rows = await graph(settings, driver, inst, state["party"]["key"])
    assert len(rows) == 1
    assert len(rows[0]["neighbours"]) == edge_count(state)


@pytest.mark.neo4j
@pytest.mark.parametrize(
    ("event_type", "payload"),
    [
        ("party.deleted_everything", {"party_id": str(uuid.uuid4())}),
        ("party.changed", {"party_id": "not-a-uuid"}),
        ("party.changed", {"party_id": str(uuid.uuid4()), "ssn": "not allowed"}),
        ("party.changed", {"party_id": str(uuid.uuid4())}),  # not in the canonical model
    ],
)
async def test_poison_event_quarantined_and_audited(
    settings: Settings,
    driver: AsyncDriver,
    migrator: psycopg.Connection,
    make_institution: Callable[[str], uuid.UUID],
    enqueue: Callable[..., uuid.UUID],
    event_type: str,
    payload: dict[str, Any],
) -> None:
    inst = make_institution("p")
    event_id = enqueue(inst, event_type=event_type, payload=payload)
    await drain(settings, driver)
    row = outbox_row(migrator, event_id)
    assert row["quarantined_at"] is not None
    assert row["processed_at"] is None
    assert row["attempts"] == 1
    audit = migrator.execute(
        "SELECT action, outcome, target_id FROM audit_event WHERE institution_id = %s", (inst,)
    ).fetchall()
    assert audit == [("outbox.quarantine", "failure", str(event_id))]


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def test_transient_failure_backs_off_then_quarantines(
    settings: Settings,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    enqueue: Callable[..., uuid.UUID],
) -> None:
    """Neo4j unreachable: the event is retried with backoff, then quarantined after max attempts."""
    broken = settings.model_copy(
        update={
            "neo4j_uri": f"bolt://127.0.0.1:{_closed_port()}",
            "worker_max_attempts": 2,
            "neo4j_retry_seconds": 0.0,
        }
    )
    inst = seed_institution("t")
    event_id = enqueue(inst, party_ids(migrator, inst)[0])
    driver = create_driver(broken)
    engine = create_engine_for(broken, "worker")
    try:
        await process_batch(engine, driver, broken, "test-worker")
        row = outbox_row(migrator, event_id)
        assert row["attempts"] == 1
        assert row["processed_at"] is None and row["quarantined_at"] is None
        assert row["available_at"] > row["leased_until"] if row["leased_until"] else True
        assert "ServiceUnavailable" in (row["last_error"] or "")
        migrator.execute(
            "UPDATE outbox_event SET available_at = now() WHERE event_id = %s", (event_id,)
        )
        await process_batch(engine, driver, broken, "test-worker")
        row = outbox_row(migrator, event_id)
        assert row["attempts"] == 2
        assert row["quarantined_at"] is not None
    finally:
        await driver.close()
        await engine.dispose()


async def test_leased_event_is_not_claimed_twice(
    settings: Settings,
    migrator: psycopg.Connection,
    make_institution: Callable[[str], uuid.UUID],
    enqueue: Callable[..., uuid.UUID],
) -> None:
    from worker.outbox import claim

    inst = make_institution("l")
    event_id = enqueue(inst)
    engine = create_engine_for(settings, "worker")
    try:
        first = await claim(engine, settings, "worker-a")
        second = await claim(engine, settings, "worker-b")
    finally:
        await engine.dispose()
    assert event_id in {e.event_id for e in first}
    assert event_id not in {e.event_id for e in second}


async def test_poll_fallback_wait_times_out_without_notify(
    settings: Settings, migrated_db: str
) -> None:
    conn = await psycopg.AsyncConnection.connect(settings.pg_conninfo("worker"), autocommit=True)
    try:
        await conn.execute(f"LISTEN {worker_main.CHANNEL}")
        assert await worker_main.wait_for_notify(conn, 0.2) is False
    finally:
        await conn.close()


async def test_insert_notifies_listener(
    settings: Settings,
    make_institution: Callable[[str], uuid.UUID],
    enqueue: Callable[..., uuid.UUID],
) -> None:
    conn = await psycopg.AsyncConnection.connect(settings.pg_conninfo("worker"), autocommit=True)
    try:
        await conn.execute(f"LISTEN {worker_main.CHANNEL}")
        waiter = asyncio.ensure_future(worker_main.wait_for_notify(conn, 5.0))
        await asyncio.sleep(0.1)
        enqueue(make_institution("n"))
        assert await waiter is True
    finally:
        await conn.close()


@pytest.mark.neo4j
async def test_running_worker_wakes_on_notify(
    settings: Settings,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    neo4j_namespace: list[uuid.UUID],
    enqueue: Callable[..., uuid.UUID],
    neo4j_available: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With a 60 s poll interval, only NOTIFY can make the worker process within a few seconds."""

    # The worker's first idle pass queues a daily insight refresh for every party with no
    # snapshot from today; on a shared test database that can be hundreds of parties and keep
    # it busy far longer than this test waits. The daily job is not what is tested here.
    async def no_daily(*_args: object, **_kwargs: object) -> int:
        return 0

    monkeypatch.setattr(worker_insights, "enqueue_daily", no_daily)
    slow_poll = settings.model_copy(update={"worker_poll_seconds": 60.0})
    stop = asyncio.Event()
    task = asyncio.create_task(worker_main.run(slow_poll, stop, owner="test-notify"))
    try:
        await asyncio.sleep(1.0)  # let it drain and go idle
        inst = seed_institution("wake")
        neo4j_namespace.append(inst)
        event_id = enqueue(inst, party_ids(migrator, inst)[0])
        for _ in range(50):
            if outbox_row(migrator, event_id)["processed_at"] is not None:
                break
            await asyncio.sleep(0.1)
        assert outbox_row(migrator, event_id)["processed_at"] is not None
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=10)
