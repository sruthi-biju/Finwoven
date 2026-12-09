"""Graph explorer API without Neo4j (Phase 4 S6, CORE-04, CORE-09): projection freshness per
customer from the outbox, the snapshot comparison, and today's scope on both.

The graph reader is replaced by an isolated test double that answers the allowlisted
`party.graph` query from fixed rows; the Neo4j-backed path is covered in
test_versioned_graph.py (CI). PostgreSQL, scope and audit are real."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

import psycopg
import pytest
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.integration

SPLIT = datetime(2026, 7, 1, tzinfo=UTC)


def _node(labels: list[str], **props: Any) -> dict[str, Any]:
    return {"labels": labels, "node": props}


class FakeGraphReader:
    """Before SPLIT the customer has one account; from SPLIT on, a loan is added and the
    account's relationship gains an end date."""

    def __init__(self, party_key: str) -> None:
        self.party_key = party_key
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def run(self, name: str, **params: Any) -> list[dict[str, Any]]:
        self.calls.append((name, params))
        assert name == "party.graph"
        late = params["known_at"] >= SPLIT
        account = {
            "rel": "HOLDS",
            "role": "primary",
            "valid_from": date(2020, 1, 1),
            "valid_to": date(2026, 12, 31) if late else None,
            "via": None,
            **_node(["Account"], key="SB1", type="savings", currency="INR", status="active"),
        }
        neighbours = [account]
        if late:
            neighbours.append(
                {
                    "rel": "BORROWS",
                    "role": None,
                    "valid_from": date(2026, 6, 1),
                    "valid_to": None,
                    "via": None,
                    **_node(["Loan"], key="LN1", type="home_loan", currency="INR"),
                }
            )
        party = {"party_key": self.party_key, "display_name": "Synthetic", "synthetic": True}
        return [{"party": party, "neighbours": neighbours, "total": len(neighbours)}]


async def _login(client: AsyncClient, user: dict[str, object]) -> str:
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["csrf_token"])


def _event(
    migrator: psycopg.Connection,
    inst: uuid.UUID,
    party_id: object,
    *,
    processed: str | None = None,
    quarantined: str | None = None,
) -> None:
    migrator.execute(
        "INSERT INTO outbox_event (event_id, institution_id, aggregate_type, aggregate_id,"
        " event_type, payload, created_at, processed_at, quarantined_at)"
        " VALUES (%s, %s, 'party', %s, 'party.changed', %s, now() - interval '1 hour',"
        " now() - %s::interval, now() - %s::interval)",
        (uuid.uuid4(), inst, str(party_id), json.dumps({}), processed, quarantined),
    )


async def test_graph_freshness_and_compare(
    app_client: AsyncClient,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> None:
    inst = seed_institution("graph-compare", seed=11)
    rows = migrator.execute(
        "SELECT p.party_id, p.party_key, a.rm_id FROM party p JOIN rm_assignment a"
        " ON a.party_id = p.party_id AND a.system_to IS NULL AND a.valid_to IS NULL"
        " WHERE p.institution_id = %s ORDER BY p.party_key",
        (inst,),
    ).fetchall()
    party_id, key, rm_id = rows[0]
    other_key = next(k for _, k, r in rows if r != rm_id)  # a customer of another RM
    rm_key, _ = rm_of(inst, key)
    transport = app_client._transport
    assert isinstance(transport, ASGITransport)
    app: Any = transport.app
    real_reader = app.state.graph_reader
    fake = FakeGraphReader(key)
    app.state.graph_reader = fake
    try:
        csrf = await _login(app_client, make_user(inst, "rm", rm_key=rm_key))
        url = f"/api/v1/customers/{key}/graph"

        # Every change the load queued for this customer has been applied.
        r = await app_client.get(url)
        assert r.status_code == 200, r.text
        fresh = r.json()["freshness"]
        assert fresh["status"] == "current" and fresh["pending_events"] == 0
        assert fresh["oldest_pending_seconds"] is None
        migrator.execute(  # start this customer's history afresh for the checks below
            "DELETE FROM outbox_event WHERE institution_id = %s AND aggregate_id = %s",
            (inst, str(party_id)),
        )
        assert (await app_client.get(url)).json()["freshness"]["last_applied_at"] is None
        # A quarantined change counts until a later change for the customer is applied.
        _event(migrator, inst, party_id, quarantined="30 minutes")
        assert (await app_client.get(url)).json()["freshness"]["status"] == "quarantined"
        _event(migrator, inst, party_id, processed="10 minutes")
        assert (await app_client.get(url)).json()["freshness"]["status"] == "current"
        _event(migrator, inst, party_id)
        f = (await app_client.get(url)).json()["freshness"]
        assert f["status"] == "pending" and f["pending_events"] == 1
        assert f["oldest_pending_seconds"] >= 3000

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
        assert [n["id"] for n in diff["added_nodes"]] == ["loan:LN1"]
        assert diff["removed_nodes"] == [] and diff["changed_nodes"] == []
        assert [e["target"] for e in diff["added_edges"]] == ["loan:LN1"]
        (changed,) = diff["changed_edges"]
        assert changed["id"] == f"holds:{key}:account:SB1"
        assert changed["changes"] == {"valid_to": [None, "2026-12-31"]}
        assert diff["before"]["known_at"].startswith("2026-06-20")
        assert all(name == "party.graph" for name, _ in fake.calls)

        # The same reads as typed tools: evidence ids name the source records.
        r = await app_client.post(
            "/api/v1/tools/get_graph_snapshot",
            json={"customer_id": key, "known_at": "2026-07-20T00:00:00Z"},
            headers={"x-csrf-token": csrf},
        )
        assert r.status_code == 200, r.text
        assert r.json()["evidence_ids"] == sorted(["account:SB1", "loan:LN1", f"party:{key}"])
        r = await app_client.post(
            "/api/v1/tools/compare_snapshots",
            json={"customer_id": key, "before": {"known_at": "2026-06-20T00:00:00Z"}},
            headers={"x-csrf-token": csrf},
        )
        assert r.status_code == 200, r.text
        assert [n["id"] for n in r.json()["data"]["added_nodes"]] == ["loan:LN1"]

        # Without CSRF the unsafe method is refused.
        r = await app_client.post(f"{url}/compare", json={"before": {}})
        assert r.status_code == 403
        # Another RM's customer: 404, whatever times are asked, and the graph is never read.
        calls = len(fake.calls)
        assert rm_of(inst, other_key)[0] != rm_key
        r = await app_client.post(
            f"/api/v1/customers/{other_key}/graph/compare",
            json={"before": {"known_at": "2999-01-01T00:00:00Z"}},
            headers={"x-csrf-token": csrf},
        )
        assert r.status_code == 404
        assert len(fake.calls) == calls
        # Admin sees no customer data.
        admin_csrf = await _login(app_client, make_user(inst, "admin"))
        r = await app_client.post(
            f"{url}/compare", json={"before": {}}, headers={"x-csrf-token": admin_csrf}
        )
        assert r.status_code in {403, 404}
        assert len(fake.calls) == calls

        audited = migrator.execute(
            "SELECT count(*) FROM audit_event WHERE institution_id = %s"
            " AND action = 'customer.read' AND details->>'view' = 'graph'",
            (inst,),
        ).fetchone()
        assert audited is not None and audited[0] >= 1
    finally:
        app.state.graph_reader = real_reader
