"""Versioned graph projection and the historical graph API (CORE-04, CORE-05, handbook §5).

Relationships and profile facts carry valid and system intervals in Neo4j; reads select the
versions visible at (valid_at, known_at); merges expand only while they were in force; the
caller's current authorization applies to historical reads."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, date, datetime
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient
from neo4j import WRITE_ACCESS, AsyncDriver, GraphDatabase
from psycopg import sql

from app.core import temporal
from app.core.db import create_engine_for
from app.core.settings import Settings
from app.graph.driver import GraphReader, create_driver
from app.graph.queries import write_query
from app.identity.review import apply_case, split_merge
from app.ingestion.landing import set_scope
from worker.outbox import process_batch

pytestmark = [pytest.mark.integration, pytest.mark.neo4j]

LAKH = 100_000 * 100
JAN = datetime(2026, 1, 2, 9, tzinfo=UTC)
JUL15 = datetime(2026, 7, 15, 9, tzinfo=UTC)


@pytest.fixture
async def driver(settings: Settings, neo4j_available: None) -> AsyncIterator[AsyncDriver]:
    d = create_driver(settings)
    yield d
    await d.close()


@pytest.fixture
def inst(settings: Settings, seed_institution: Callable[..., uuid.UUID]) -> Iterator[uuid.UUID]:
    institution = seed_institution("vg")
    yield institution
    auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
    with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as d:
        with d.session(database=settings.neo4j_database, default_access_mode=WRITE_ACCESS) as s:
            s.run(
                write_query("test.cleanup_institution"), {"institution_id": str(institution)}
            ).consume()


def _parties(migrator: psycopg.Connection, inst: uuid.UUID, n: int) -> list[tuple[Any, str]]:
    """Person parties holding accounts now, most accounts first."""
    rows = migrator.execute(
        "SELECT p.party_id, p.party_key FROM party p JOIN account_holder h"
        " ON h.party_id = p.party_id AND h.system_to IS NULL AND h.valid_to IS NULL"
        " WHERE p.institution_id = %s AND p.party_kind = 'person'"
        " GROUP BY 1, 2 ORDER BY count(*) DESC, 2 LIMIT %s",
        (inst, n),
    ).fetchall()
    assert len(rows) == n
    return [(r[0], r[1]) for r in rows]


def _enqueue(migrator: psycopg.Connection, inst: uuid.UUID, *party_ids: Any) -> None:
    for pid in party_ids:
        migrator.execute(
            "INSERT INTO outbox_event (event_id, institution_id, aggregate_type, aggregate_id,"
            " event_type, payload) VALUES (%s, %s, 'party', %s, 'party.changed', %s)",
            (uuid.uuid4(), inst, str(pid), json.dumps({"party_id": str(pid)})),
        )


async def _drain(settings: Settings, driver: AsyncDriver) -> None:
    engine = create_engine_for(settings, "worker")
    try:
        for _ in range(20):
            if (await process_batch(engine, driver, settings, "test-vg")).claimed == 0:
                return
    finally:
        await engine.dispose()


async def _graph(
    settings: Settings,
    driver: AsyncDriver,
    inst: uuid.UUID,
    key: str,
    valid_at: date,
    known_at: datetime,
) -> dict[str, Any]:
    rows = await GraphReader(driver, settings.neo4j_database).run(
        "party.graph",
        institution_id=str(inst),
        party_key=key,
        valid_at=valid_at,
        known_at=known_at,
        limit=1000,
    )
    assert len(rows) == 1
    return rows[0]


def _salary(rows: dict[str, Any]) -> list[int]:
    return [
        n["node"]["amount_minor"] // LAKH
        for n in rows["neighbours"]
        if n["rel"] == "HAS_PROFILE_FACT" and n["node"]["type"] == "monthly_salary_credit"
    ]


def _write_salary_history(settings: Settings, inst: uuid.UUID, party_id: Any) -> None:
    """Handbook §5 example on a seeded party, with explicit system timestamps (test only)."""
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:  # type: ignore[arg-type]
        set_scope(conn, inst)

        def insert(table: str, values: dict[str, Any]) -> None:
            cols = ("institution_id", *values)
            conn.execute(
                sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    sql.Identifier(table),
                    sql.SQL(", ").join(map(sql.Identifier, cols)),
                    sql.SQL(", ").join(sql.Placeholder() * len(cols)),
                ),
                (inst, *values.values()),
            )

        for record, lakh, start, status, ts in (
            ("cb.fact.SAL1", 12, date(2026, 1, 1), "declared", JAN),
            ("cb.fact.SAL2", 18, date(2026, 6, 1), "verified", JUL15),
        ):
            temporal.supersede(
                conn,
                inst,
                "financial_profile_fact",
                {
                    "fact_key": record.rsplit(".", 1)[-1],
                    "party_id": party_id,
                    "fact_type": "monthly_salary_credit",
                    "amount_minor": lakh * LAKH,
                    "currency": "INR",
                    "verification_status": status,
                    "valid_from": start,
                    "valid_to": None,
                    "source_system": "core_banking",
                    "source_record_id": record,
                    "source_version": 1,
                },
                record={"source_system": "core_banking", "source_record_id": record},
                insert=insert,
                ts=ts,
            )
        conn.commit()


async def test_profile_fact_history_in_the_graph(
    settings: Settings, driver: AsyncDriver, migrator: psycopg.Connection, inst: uuid.UUID
) -> None:
    ((party_id, key),) = _parties(migrator, inst, 1)
    _write_salary_history(settings, inst, party_id)
    _enqueue(migrator, inst, party_id)
    await _drain(settings, driver)

    jun20, jul20 = date(2026, 6, 20), datetime(2026, 7, 20, tzinfo=UTC)
    assert _salary(await _graph(settings, driver, inst, key, jun20, JUL15.replace(month=6))) == [12]
    assert _salary(await _graph(settings, driver, inst, key, jun20, jul20)) == [18]
    assert _salary(await _graph(settings, driver, inst, key, date(2026, 3, 1), jul20)) == [12]
    # Before anything was known, the party has no projected relationships at all.
    early = await _graph(settings, driver, inst, key, jun20, datetime(2020, 1, 1, tzinfo=UTC))
    assert early["neighbours"] == [] and early["total"] == 0
    # Today's view still shows the current holdings.
    now = await _graph(settings, driver, inst, key, datetime.now(UTC).date(), datetime.now(UTC))
    assert any(n["rel"] == "HOLDS" for n in now["neighbours"])
    assert all(
        n["valid_to"] is None or n["valid_to"].to_native() > datetime.now(UTC).date()
        for n in now["neighbours"]
    )


async def test_historical_graph_api(
    app_client: AsyncClient,
    settings: Settings,
    driver: AsyncDriver,
    migrator: psycopg.Connection,
    inst: uuid.UUID,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
) -> None:
    ((party_id, key),) = _parties(migrator, inst, 1)
    _write_salary_history(settings, inst, party_id)
    _enqueue(migrator, inst, party_id)
    await _drain(settings, driver)
    reader = make_user(inst, "compliance")  # sees every customer, with a stated purpose
    r = await app_client.post(
        "/api/v1/auth/login",
        json={"username": reader["username"], "password": reader["password"]},
    )
    assert r.status_code == 200
    csrf = str(r.json()["csrf_token"])
    app_client.headers["X-Finwoven-Purpose"] = "audit_review"

    url = f"/api/v1/customers/{key}/graph"
    r = await app_client.get(
        url, params={"valid_at": "2026-06-20", "known_at": "2026-07-20T00:00:00Z"}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid_at"] == "2026-06-20" and body["known_at"].startswith("2026-07-20T00:00:00")
    assert body["truncated"] is False
    # Every queued change for this customer has been drained into the graph.
    assert body["freshness"]["status"] == "current"
    assert body["freshness"]["pending_events"] == 0
    assert body["freshness"]["last_applied_at"] is not None
    assert len(body["nodes"]) <= 301 and len(body["edges"]) <= 300  # documented caps
    facts = [
        n
        for n in body["nodes"]
        if n["kind"] == "profile_fact" and n["label"] == "monthly salary credit"
    ]
    assert [(f["amount_minor"], f["currency"]) for f in facts] == [(18 * LAKH, "INR")]
    edge = next(e for e in body["edges"] if e["target"] == facts[0]["id"])
    assert edge["valid_from"] == "2026-06-01" and edge["valid_to"] is None

    r = await app_client.get(
        url, params={"valid_at": "2026-06-20", "known_at": "2026-06-20T00:00:00Z"}
    )
    facts = [n for n in r.json()["nodes"] if n["label"] == "monthly salary credit"]
    assert [f["amount_minor"] for f in facts] == [12 * LAKH]

    # Compare the two knowledge instants: the salary correction shows up as a change.
    r = await app_client.post(
        f"{url}/compare",
        json={
            "before": {"valid_at": "2026-06-20", "known_at": "2026-06-20T00:00:00Z"},
            "after": {"valid_at": "2026-06-20", "known_at": "2026-07-20T00:00:00Z"},
        },
        headers={"x-csrf-token": csrf},
    )
    assert r.status_code == 200, r.text
    diff = r.json()
    before_amounts = {n["amount_minor"] for n in diff["removed_nodes"]} | {
        c["changes"]["amount_minor"][0]
        for c in diff["changed_nodes"]
        if "amount_minor" in c["changes"]
    }
    after_amounts = {n["amount_minor"] for n in diff["added_nodes"]} | {
        c["changes"]["amount_minor"][1]
        for c in diff["changed_nodes"]
        if "amount_minor" in c["changes"]
    }
    assert 12 * LAKH in before_amounts and 18 * LAKH in after_amounts
    r = await app_client.post(  # the same point twice: nothing changed
        f"{url}/compare",
        json={
            "before": {"valid_at": "2026-06-20", "known_at": "2026-07-20T00:00:00Z"},
            "after": {"valid_at": "2026-06-20", "known_at": "2026-07-20T00:00:00Z"},
        },
        headers={"x-csrf-token": csrf},
    )
    same = r.json()
    assert not any(
        same[k]
        for k in (
            "added_nodes",
            "removed_nodes",
            "changed_nodes",
            "added_edges",
            "removed_edges",
            "changed_edges",
        )
    )
    r = await app_client.post(
        f"{url}/compare",
        json={"before": {"known_at": "2999-01-01T00:00:00Z"}},
        headers={"x-csrf-token": csrf},
    )
    assert r.status_code == 422
    r = await app_client.post(
        f"{url}/compare",
        json={"before": {}, "cypher": "MATCH (n) RETURN n"},
        headers={"x-csrf-token": csrf},
    )
    assert r.status_code == 422  # unknown fields are refused; no query text is accepted

    for bad in ("2026-06-20T00:00:00", "2999-01-01T00:00:00Z"):  # no offset; future
        r = await app_client.get(url, params={"known_at": bad})
        assert r.status_code == 422, bad
        assert r.headers["content-type"].startswith("application/problem+json")

    # Today's authorization applies: another institution's user cannot read the history.
    other = make_user(make_institution("vg-other"), "compliance")
    lo = await app_client.post(
        "/api/v1/auth/login", json={"username": other["username"], "password": other["password"]}
    )
    r = await app_client.get(
        url, params={"valid_at": "2026-06-20", "known_at": "2026-07-20T00:00:00Z"}
    )
    assert r.status_code == 404
    r = await app_client.post(
        f"{url}/compare",
        json={"before": {"known_at": "2026-06-20T00:00:00Z"}},
        headers={"x-csrf-token": str(lo.json()["csrf_token"])},
    )
    assert r.status_code == 404  # today's scope applies to comparisons too


async def test_merge_expands_only_while_in_force(
    settings: Settings,
    driver: AsyncDriver,
    migrator: psycopg.Connection,
    inst: uuid.UUID,
    make_user: Callable[..., dict[str, object]],
) -> None:
    (survivor_id, survivor), (merged_id, merged) = _parties(migrator, inst, 2)
    reviewer = make_user(inst, "compliance")
    case_id = migrator.execute(
        "INSERT INTO identity_review_case (institution_id, id_source_system, source_party_key,"
        " reason, candidate_party_id, current_party_id, status, decided_at, decided_by)"
        " VALUES (%s, 'core_banking', %s, 'possible_duplicate', %s, %s, 'approved', now(), %s)"
        " RETURNING case_id",
        (inst, merged, survivor_id, merged_id, reviewer["user_id"]),
    ).fetchone()[0]  # type: ignore[index]
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        apply_case(conn, inst, case_id)
    await _drain(settings, driver)
    during = datetime.now(UTC)
    today = during.date()

    g = await _graph(settings, driver, inst, survivor, today, during)
    via = {n["via"] for n in g["neighbours"] if n["via"] is not None}
    assert via == {merged}
    m = await _graph(settings, driver, inst, merged, today, during)
    assert [n["node"]["party_key"] for n in m["neighbours"] if n["rel"] == "MERGED_INTO"] == [
        survivor
    ]

    merge_id = migrator.execute(
        "SELECT merge_id FROM party_merge WHERE merged_party_id = %s AND system_to IS NULL",
        (merged_id,),
    ).fetchone()[0]  # type: ignore[index]
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        split_merge(conn, inst, merge_id, uuid.UUID(str(reviewer["user_id"])))
    await _drain(settings, driver)
    after = datetime.now(UTC)

    g = await _graph(settings, driver, inst, survivor, today, after)
    assert all(n["via"] is None for n in g["neighbours"])
    m = await _graph(settings, driver, inst, merged, today, after)
    assert not any(n["rel"] == "MERGED_INTO" for n in m["neighbours"])
    # History is kept: as known during the merge, the survivor still shows the merged holdings.
    g = await _graph(settings, driver, inst, survivor, today, during)
    assert {n["via"] for n in g["neighbours"] if n["via"]} == {merged}
