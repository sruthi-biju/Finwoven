"""Simulator -> landing -> canonical model -> outbox -> worker -> Neo4j -> API, with RLS and
permission checks (Phase 1 S7: the customer list and graph read the canonical party model)."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import psycopg
import pytest
from httpx import AsyncClient

from app.core.settings import Settings
from finwoven_sim.store import DataModeGuardError, assert_database_synthetic

pytestmark = pytest.mark.integration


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
    migrator: psycopg.Connection,
    make_institution: Callable[[str], uuid.UUID],
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    a, empty = seed_institution("ca"), make_institution("cb")
    assert (await app_client.get("/api/v1/customers")).status_code == 401

    await _login(app_client, make_user(a, "rm"))
    r = await app_client.get("/api/v1/customers")
    assert r.status_code == 200
    body = r.json()
    expected = migrator.execute(
        "SELECT party_key FROM party WHERE institution_id = %s ORDER BY party_kind DESC, party_key",
        (a,),
    ).fetchall()
    assert [c["customer_id"] for c in body] == [k for (k,) in expected][:200]
    assert all(c["synthetic"] and c["display_name"].endswith("(synthetic)") for c in body)
    assert {c["kind"] for c in body} == {"person", "organization"}
    assert any(c["product_count"] > 0 for c in body)

    # Another institution sees none of them (RLS), even with the same role.
    await _login(app_client, make_user(empty, "rm"))
    assert (await app_client.get("/api/v1/customers")).json() == []

    await _login(app_client, make_user(a, "admin"))  # admin has no customer:read
    assert (await app_client.get("/api/v1/customers")).status_code == 403


@pytest.mark.neo4j
async def test_customer_graph_end_to_end(
    app_client: AsyncClient,
    settings: Settings,
    migrator: psycopg.Connection,
    make_institution: Callable[[str], uuid.UUID],
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    neo4j_available: None,
) -> None:
    from neo4j import WRITE_ACCESS, GraphDatabase

    from app.core.db import create_engine_for
    from app.graph.driver import create_driver
    from app.graph.queries import write_query
    from worker.outbox import process_batch

    a, b = seed_institution("ga"), make_institution("gb")
    # Re-open the seeded party events so the worker projects every party of institution a.
    migrator.execute("UPDATE outbox_event SET processed_at = NULL WHERE institution_id = %s", (a,))
    key, holdings = migrator.execute(
        "SELECT p.party_key, count(h.account_id) FROM party p JOIN account_holder h"
        " ON h.party_id = p.party_id AND h.system_to IS NULL AND h.valid_to IS NULL"
        " WHERE p.institution_id = %s GROUP BY p.party_key ORDER BY 2 DESC, 1 LIMIT 1",
        (a,),
    ).fetchone() or ("", 0)
    assert holdings > 0
    driver, engine = create_driver(settings), create_engine_for(settings, "worker")
    try:
        for _ in range(20):
            if (await process_batch(engine, driver, settings, "test")).claimed == 0:
                break
        await _login(app_client, make_user(a, "rm"))
        r = await app_client.get(f"/api/v1/customers/{key}/graph")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["synthetic"] is True
        assert body["customer_id"] == key
        centre = [n for n in body["nodes"] if n["kind"] == "customer"]
        assert len(centre) == 1
        accounts = [n for n in body["nodes"] if n["kind"] == "account"]
        assert len(accounts) == holdings
        ids = {n["id"] for n in body["nodes"]}
        assert all(e["source"] == centre[0]["id"] and e["target"] in ids for e in body["edges"])
        assert {e["role"] for e in body["edges"] if e["target"] in {n["id"] for n in accounts}} <= {
            "primary",
            "joint",
            "authorized_signatory",
        }
        # Another institution cannot see it, even with the same customer id.
        await _login(app_client, make_user(b, "rm"))
        assert (await app_client.get(f"/api/v1/customers/{key}/graph")).status_code == 404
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
