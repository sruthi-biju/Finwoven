"""Graph rebuild and reconciliation (CORE-04, ADR-002): a rebuild from PostgreSQL equals the
live projection, canonical and graph counts agree, and stale or repeated events converge."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import psycopg
import pytest
from neo4j import WRITE_ACCESS, AsyncDriver, GraphDatabase

from app.core.db import create_engine_for
from app.core.settings import Settings
from app.graph.driver import GraphReader, create_driver
from app.graph.queries import write_query
from worker import rebuild
from worker.outbox import process_batch

pytestmark = [pytest.mark.integration, pytest.mark.neo4j]


@pytest.fixture
async def driver(settings: Settings, neo4j_available: None) -> AsyncIterator[AsyncDriver]:
    d = create_driver(settings)
    yield d
    await d.close()


@pytest.fixture
def inst(settings: Settings, seed_institution: Callable[..., uuid.UUID]) -> Iterator[uuid.UUID]:
    institution = seed_institution("rb")
    yield institution
    auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
    with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as d:
        with d.session(database=settings.neo4j_database, default_access_mode=WRITE_ACCESS) as s:
            s.run(
                write_query("test.cleanup_institution"), {"institution_id": str(institution)}
            ).consume()


def _enqueue_all(migrator: psycopg.Connection, inst: uuid.UUID) -> list[uuid.UUID]:
    """One party.changed per party, as ingestion would queue them."""
    parties = [
        r[0]
        for r in migrator.execute(
            "SELECT party_id FROM party WHERE institution_id = %s ORDER BY party_key", (inst,)
        ).fetchall()
    ]
    for pid in parties:
        _enqueue(migrator, inst, pid)
    return parties


def _enqueue(migrator: psycopg.Connection, inst: uuid.UUID, pid: uuid.UUID) -> None:
    migrator.execute(
        "INSERT INTO outbox_event (event_id, institution_id, aggregate_type, aggregate_id,"
        " event_type, payload) VALUES (%s, %s, 'party', %s, 'party.changed', %s)",
        (uuid.uuid4(), inst, str(pid), json.dumps({"party_id": str(pid)})),
    )


async def _drain(settings: Settings, driver: AsyncDriver) -> None:
    engine = create_engine_for(settings, "worker")
    try:
        for _ in range(50):
            if (await process_batch(engine, driver, settings, "test-rb")).claimed == 0:
                return
    finally:
        await engine.dispose()


async def _snapshot(settings: Settings, driver: AsyncDriver, inst: uuid.UUID) -> list[Any]:
    rows = await GraphReader(driver, settings.neo4j_database).run(
        "test.snapshot_institution", institution_id=str(inst)
    )
    return [tuple(r.values()) for r in rows]


async def test_rebuild_equals_live_projection(
    settings: Settings, driver: AsyncDriver, migrator: psycopg.Connection, inst: uuid.UUID
) -> None:
    _enqueue_all(migrator, inst)
    await _drain(settings, driver)
    live = await _snapshot(settings, driver, inst)
    assert live

    engine = create_engine_for(settings, "worker")
    try:
        before = await rebuild.check(engine, driver, settings.neo4j_database, inst)
        assert before.ok, before.mismatches
        assert before.pending_events == 0
        assert before.canonical["parties"] > 0 and before.canonical["HOLDS"] > 0

        projected = await rebuild.rebuild(engine, driver, settings.neo4j_database, inst)
        assert projected == before.canonical["parties"]
        after = await rebuild.check(engine, driver, settings.neo4j_database, inst)
        assert after.ok, after.mismatches
        assert after.graph == before.graph
    finally:
        await engine.dispose()
    assert await _snapshot(settings, driver, inst) == live


async def test_check_reports_a_missing_projection(
    settings: Settings, driver: AsyncDriver, migrator: psycopg.Connection, inst: uuid.UUID
) -> None:
    """Before the events are applied the graph is behind, and the check says so."""
    _enqueue_all(migrator, inst)
    engine = create_engine_for(settings, "worker")
    try:
        result = await rebuild.check(engine, driver, settings.neo4j_database, inst)
    finally:
        await engine.dispose()
    assert not result.ok
    assert result.pending_events == result.canonical["parties"]
    assert result.mismatches["parties"] == (result.canonical["parties"], 0)
    migrator.execute(
        "UPDATE outbox_event SET processed_at = now() WHERE institution_id = %s"
        " AND processed_at IS NULL",
        (inst,),
    )


async def test_stale_and_repeated_events_converge(
    settings: Settings, driver: AsyncDriver, migrator: psycopg.Connection, inst: uuid.UUID
) -> None:
    """Events carry only the party id and each one re-reads PostgreSQL, so applying a stale
    event late, or the same party many times, leaves exactly the rebuilt graph."""
    parties = _enqueue_all(migrator, inst)
    await _drain(settings, driver)
    for pid in reversed(parties[:5]):  # out of order and repeated
        _enqueue(migrator, inst, pid)
        _enqueue(migrator, inst, pid)
    await _drain(settings, driver)
    live = await _snapshot(settings, driver, inst)
    engine = create_engine_for(settings, "worker")
    try:
        await rebuild.rebuild(engine, driver, settings.neo4j_database, inst)
    finally:
        await engine.dispose()
    assert await _snapshot(settings, driver, inst) == live
