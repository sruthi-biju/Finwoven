"""Simulator -> outbox -> worker -> Neo4j -> API (P0-S8), with RLS and permission checks."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import psycopg
import pytest
from httpx import AsyncClient

from app.core.settings import Settings
from finwoven_sim.generator import generate_customers
from finwoven_sim.writer import DataModeGuardError, assert_database_synthetic, write_customers

pytestmark = pytest.mark.integration


def test_writer_is_idempotent_and_uses_transactional_outbox(
    settings: Settings, migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    inst = make_institution("sim")
    customers = generate_customers(seed=5, count=2)
    first = write_customers(settings, inst, customers, database=settings.pg_db)
    second = write_customers(settings, inst, customers, database=settings.pg_db)
    assert (first.inserted, first.skipped) == (2, 0)
    assert (second.inserted, second.skipped) == (0, 2)
    rows = migrator.execute(
        "SELECT customer_id, synthetic FROM synthetic_customer WHERE institution_id = %s ORDER BY 1",
        (inst,),
    ).fetchall()
    assert rows == [("SIM-5-0001", True), ("SIM-5-0002", True)]
    events = migrator.execute(
        "SELECT count(*) FROM outbox_event WHERE institution_id = %s AND event_type = 'customer.upserted'",
        (inst,),
    ).fetchone()
    assert events == (2,)


def test_same_seed_gives_identical_rows(
    settings: Settings, migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    a, b = make_institution("d1"), make_institution("d2")
    for inst in (a, b):
        write_customers(
            settings, inst, generate_customers(seed=11, count=3), database=settings.pg_db
        )
    q = (
        "SELECT customer_id, display_name, segment, products FROM synthetic_customer "
        "WHERE institution_id = %s ORDER BY customer_id"
    )
    assert migrator.execute(q, (a,)).fetchall() == migrator.execute(q, (b,)).fetchall()


def test_data_mode_guard_reads_database(settings: Settings, migrated_db: str) -> None:
    with psycopg.connect(settings.pg_conninfo("app")) as conn:
        assert_database_synthetic(conn)  # passes on a synthetic database

    class FakeConn:
        def execute(self, *_: object) -> FakeConn:
            return self

        def fetchone(self) -> tuple[str]:
            return ("real",)

    with pytest.raises(DataModeGuardError):
        assert_database_synthetic(FakeConn())  # type: ignore[arg-type]


async def _login(client: AsyncClient, user: dict[str, object]) -> None:
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text


async def test_customer_list_is_scoped_and_permissioned(
    app_client: AsyncClient,
    settings: Settings,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    a, b = make_institution("ca"), make_institution("cb")
    write_customers(settings, a, generate_customers(seed=21, count=2), database=settings.pg_db)
    write_customers(settings, b, generate_customers(seed=22, count=1), database=settings.pg_db)
    assert (await app_client.get("/api/v1/customers")).status_code == 401

    await _login(app_client, make_user(a, "rm"))
    r = await app_client.get("/api/v1/customers")
    assert r.status_code == 200
    assert [c["customer_id"] for c in r.json()] == ["SIM-21-0001", "SIM-21-0002"]
    assert all(c["synthetic"] for c in r.json())

    await _login(app_client, make_user(a, "admin"))  # admin has no customer:read in phase 0
    assert (await app_client.get("/api/v1/customers")).status_code == 403


@pytest.mark.neo4j
async def test_customer_graph_end_to_end(
    app_client: AsyncClient,
    settings: Settings,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    neo4j_available: None,
) -> None:
    from neo4j import WRITE_ACCESS, GraphDatabase

    from app.core.db import create_engine_for
    from app.graph.driver import create_driver
    from app.graph.queries import write_query
    from worker.outbox import process_batch

    a, b = make_institution("ga"), make_institution("gb")
    customers = generate_customers(seed=31, count=1)
    write_customers(settings, a, customers, database=settings.pg_db)
    driver, engine = create_driver(settings), create_engine_for(settings, "worker")
    try:
        for _ in range(10):
            if (await process_batch(engine, driver, settings, "test")).claimed == 0:
                break
        await _login(app_client, make_user(a, "rm"))
        r = await app_client.get(f"/api/v1/customers/{customers[0].customer_id}/graph")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["synthetic"] is True
        assert len(body["nodes"]) == 1 + len(customers[0].products)
        assert len(body["edges"]) == len(customers[0].products)
        # Another institution cannot see it, even with the same customer id.
        await _login(app_client, make_user(b, "rm"))
        assert (
            await app_client.get(f"/api/v1/customers/{customers[0].customer_id}/graph")
        ).status_code == 404
        assert (await app_client.get("/api/v1/customers/bad%20id/graph")).status_code == 422
    finally:
        await driver.close()
        await engine.dispose()
        auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
        with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as d:
            with d.session(database=settings.neo4j_database, default_access_mode=WRITE_ACCESS) as s:
                for inst in (a, b):
                    s.run(
                        write_query("test.cleanup_institution"), {"institution_id": str(inst)}
                    ).consume()
