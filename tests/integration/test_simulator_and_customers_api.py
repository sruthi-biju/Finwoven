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
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> None:
    a, empty = seed_institution("ca"), make_institution("cb")
    assert (await app_client.get("/api/v1/customers")).status_code == 401

    # Compliance sees every customer of the institution, only with a stated purpose.
    await _login(app_client, make_user(a, "compliance"))
    assert (await app_client.get("/api/v1/customers")).status_code == 403
    audit = {"X-Finwoven-Purpose": "audit_review"}
    r = await app_client.get(
        "/api/v1/customers", headers=audit, params={"sort": "customer_id", "limit": 100}
    )
    assert r.status_code == 200
    page = r.json()
    body = page["items"]
    expected = migrator.execute(
        "SELECT party_key FROM party WHERE institution_id = %s AND status <> 'merged'"
        " ORDER BY party_key",
        (a,),
    ).fetchall()
    assert [c["customer_id"] for c in body] == [k for (k,) in expected]
    assert page["total"] == len(expected)
    assert all(c["synthetic"] and c["display_name"].endswith("(synthetic)") for c in body)
    assert {c["kind"] for c in body} == {"person", "organization"}
    assert any(c["product_count"] > 0 for c in body)

    # Paging: pages of 5 cover everything once, in order; past the end is empty with a total.
    seen: list[str] = []
    for offset in range(0, page["total"], 5):
        part = (
            await app_client.get(
                "/api/v1/customers",
                headers=audit,
                params={"sort": "customer_id", "limit": 5, "offset": offset},
            )
        ).json()
        assert part["total"] == page["total"] and len(part["items"]) <= 5
        seen += [c["customer_id"] for c in part["items"]]
    assert seen == [c["customer_id"] for c in body]
    beyond = (
        await app_client.get("/api/v1/customers", headers=audit, params={"offset": 10_000})
    ).json()
    assert beyond["items"] == [] and beyond["total"] == page["total"]

    # Search by name fragment or id prefix; filters; wildcards are literal.
    target = body[0]
    word = target["display_name"].split()[0][1:4]
    found = (
        await app_client.get("/api/v1/customers", headers=audit, params={"q": word, "limit": 100})
    ).json()["items"]
    assert target["customer_id"] in {c["customer_id"] for c in found}
    assert all(
        word.lower() in c["display_name"].lower()
        or c["customer_id"].lower().startswith(word.lower())
        for c in found
    )
    by_id = (
        await app_client.get(
            "/api/v1/customers", headers=audit, params={"q": target["customer_id"]}
        )
    ).json()["items"]
    assert [c["customer_id"] for c in by_id][:1] == [target["customer_id"]]
    assert (await app_client.get("/api/v1/customers", headers=audit, params={"q": "%"})).json()[
        "items"
    ] == []
    orgs = (
        await app_client.get(
            "/api/v1/customers", headers=audit, params={"kind": "organization", "limit": 100}
        )
    ).json()["items"]
    assert orgs and {c["kind"] for c in orgs} == {"organization"}
    assert (
        await app_client.get("/api/v1/customers", headers=audit, params={"limit": 101})
    ).status_code == 422

    # An RM sees exactly the customers assigned to their RM record today.
    rm_key, branch = rm_of(a, body[-1]["customer_id"])
    assigned = {
        k
        for (k,) in migrator.execute(
            "SELECT p.party_key FROM rm_assignment x JOIN relationship_manager r"
            " USING (institution_id, rm_id) JOIN party p USING (institution_id, party_id)"
            " WHERE x.institution_id = %s AND r.rm_key = %s AND x.system_to IS NULL"
            " AND x.valid_from <= CURRENT_DATE AND (x.valid_to IS NULL OR x.valid_to > CURRENT_DATE)"
            " AND p.status <> 'merged'",
            (a, rm_key),
        ).fetchall()
    }
    await _login(app_client, make_user(a, "rm", rm_key=rm_key))
    mine = {
        c["customer_id"]
        for c in (await app_client.get("/api/v1/customers", params={"limit": 100})).json()["items"]
    }
    assert mine == assigned and 0 < len(mine) < len(body)

    # A manager sees their branch: at least that RM's customers, never more than everyone.
    await _login(app_client, make_user(a, "manager", branch_code=branch))
    team = {
        c["customer_id"]
        for c in (await app_client.get("/api/v1/customers", params={"limit": 100})).json()["items"]
    }
    assert assigned <= team <= {c["customer_id"] for c in body}

    # An RM with no RM record, or another institution's RM, sees nothing.
    await _login(app_client, make_user(a, "rm"))
    assert (await app_client.get("/api/v1/customers")).json()["items"] == []
    await _login(app_client, make_user(empty, "rm", rm_key=rm_key))
    assert (await app_client.get("/api/v1/customers")).json()["items"] == []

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
        await _login(app_client, make_user(a, "compliance"))
        app_client.headers["X-Finwoven-Purpose"] = "audit_review"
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
