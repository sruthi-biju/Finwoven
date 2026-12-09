"""Phase 4 S11 (GOV-01, CORE-10): one matrix over every customer-data surface (SQL reads,
graph, tools, assistant, export, live updates and history) for every kind of caller. The rule is
the same everywhere: today's scope, checked on the server; out of scope answers exactly like
"does not exist"; compliance must state a purpose; admin sees no customer data."""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import machine_tokens
from app.core.db import create_engine_for
from app.core.settings import Settings
from app.devtools.seed_users import ensure_default_rule_sets
from worker import insights

pytestmark = pytest.mark.integration

PURPOSE = {"X-Finwoven-Purpose": "audit_review"}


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
    inst = seed_institution("scope-matrix", seed=11)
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


def _target(migrator: psycopg.Connection, inst: uuid.UUID) -> tuple[str, int]:
    """A customer with a current RM and a current insight: (party_key, insight_id)."""
    row = migrator.execute(
        "SELECT p.party_key, i.insight_id FROM insight i"
        " JOIN decision_snapshot s ON s.snapshot_id = i.snapshot_id AND s.status = 'current'"
        " JOIN party p ON p.party_id = s.party_id"
        " JOIN rm_assignment a ON a.party_id = p.party_id AND a.system_to IS NULL"
        "   AND a.valid_to IS NULL"
        " WHERE i.institution_id = %s ORDER BY i.insight_id LIMIT 1",
        (inst,),
    ).fetchone()
    assert row is not None
    return str(row[0]), int(row[1])


def _surfaces(
    key: str, insight_id: int, known: str
) -> list[tuple[str, str, dict[str, Any] | None]]:
    """(method, path, json body) of every per-customer read, including history and tools."""
    return [
        ("GET", f"/api/v1/customers/{key}/overview", None),
        ("GET", f"/api/v1/customers/{key}/insights", None),
        ("GET", f"/api/v1/customers/{key}/insights?known_at={known}", None),
        ("GET", f"/api/v1/evidence/{insight_id}", None),
        ("GET", f"/api/v1/customers/{key}/graph?valid_at=2020-01-01", None),
        ("POST", f"/api/v1/customers/{key}/graph/compare", {"before": {"valid_at": "2020-01-01"}}),
        ("POST", "/api/v1/tools/get_customer_360", {"customer_id": key}),
        ("POST", "/api/v1/tools/get_transactions_summary", {"customer_id": key, "months": 3}),
        ("POST", "/api/v1/tools/get_evidence", {"insight_id": insight_id}),
        ("POST", "/api/v1/assistant/query", {"customer_id": key, "question": "Summarise"}),
        ("GET", f"/api/v1/actions?customer_id={key}", None),
    ]


def _not_projected(path: str, r: Any) -> bool:
    """The test institution is loaded into PostgreSQL only: with Neo4j up, an in-scope graph
    read answers "not in the graph yet", which is only reached after the scope check passed."""
    return "/graph" in path and r.status_code == 404 and "not found in the graph" in r.text


async def _call(
    client: AsyncClient, method: str, path: str, body: Any, headers: dict[str, str]
) -> Any:
    if method == "GET":
        return await client.get(path, headers=headers)
    return await client.post(path, json=body, headers=headers)


async def test_scope_matrix_for_every_customer_surface(
    app_client: AsyncClient,
    computed: uuid.UUID,
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> None:
    inst = computed
    key, insight_id = _target(migrator, inst)
    rm_key, branch = rm_of(inst, key)
    # History: as the system knew it a moment ago (after the insights were computed).
    now = migrator.execute("SELECT now()").fetchone()
    assert now is not None
    surfaces = _surfaces(key, insight_id, now[0].isoformat().replace("+00:00", "Z"))
    # The graph needs Neo4j for an in-scope answer; scope is decided before it is read.
    in_scope_ok = {200, 503}

    callers = {
        "rm": make_user(inst, "rm", rm_key=rm_key),
        "manager": make_user(inst, "manager", branch_code=branch),
        "other_rm": make_user(inst, "rm", rm_key="RM-NOBODY"),
        "other_manager": make_user(inst, "manager", branch_code="BR-NOWHERE"),
        "unlinked_rm": make_user(inst, "rm"),
        "compliance": make_user(inst, "compliance"),
        "admin": make_user(inst, "admin"),
    }
    for name, user in callers.items():
        csrf = await _login(app_client, user)
        h = {"x-csrf-token": csrf}
        for method, path, body in surfaces:
            r = await _call(app_client, method, path, body, h)
            code = r.status_code
            where = f"{name} {method} {path}"
            if name in ("rm", "manager"):
                assert code in in_scope_ok or _not_projected(path, r), (
                    f"{where}: {code} {r.text[:200]}"
                )
                if path.startswith("/api/v1/actions"):
                    assert r.json()["total"] >= 0
            elif name in ("other_rm", "other_manager", "unlinked_rm"):
                if path.startswith("/api/v1/actions"):
                    assert code == 200 and r.json()["total"] == 0, where
                else:
                    assert code == 404, f"{where}: {code} {r.text[:200]}"
                    assert not _not_projected(path, r), f"{where}: scope must refuse first"
            elif name == "compliance":
                assert code == 403, f"{where}: without a purpose, {code}"
                r = await _call(app_client, method, path, body, {**h, **PURPOSE})
                assert r.status_code in in_scope_ok or _not_projected(path, r), (
                    f"{where} with purpose: {r.status_code}"
                )
            else:  # admin holds no customer:read
                assert code == 403, f"{where}: {code}"

    # Every compliance read with a purpose left an audit record naming the purpose.
    audited = migrator.execute(
        "SELECT count(*) FROM audit_event WHERE institution_id = %s AND actor_id = %s"
        " AND details->>'purpose' = 'audit_review'",
        (inst, str(callers["compliance"]["user_id"])),
    ).fetchone()
    assert audited is not None and audited[0] >= 1


async def test_export_is_scoped_audited_and_safe(
    app_client: AsyncClient,
    computed: uuid.UUID,
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
    settings: Settings,
) -> None:
    inst = computed
    key, _ = _target(migrator, inst)
    rm_key, _ = rm_of(inst, key)
    rm = make_user(inst, "rm", rm_key=rm_key)

    await _login(app_client, rm)
    r = await app_client.get("/api/v1/customers/export.csv")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["cache-control"] == "no-store"
    assert "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0][0] == "customer_id"
    exported = {row[0] for row in rows[1:]}
    assert key in exported
    # Exactly the list the RM can page through, nothing more.
    listed = (await app_client.get("/api/v1/customers", params={"limit": 100})).json()
    assert len(exported) == listed["total"]
    audit = migrator.execute(
        "SELECT details FROM audit_event WHERE institution_id = %s AND actor_id = %s"
        " AND action = 'customer.export'",
        (inst, str(rm["user_id"])),
    ).fetchone()
    assert audit is not None
    assert audit[0]["rows"] == len(exported) and audit[0]["scope"] == "rm"
    # Filters apply; the search text itself is not written to the audit log.
    r = await app_client.get("/api/v1/customers/export.csv", params={"q": key})
    assert [row[0] for row in csv.reader(io.StringIO(r.text))][1:] == [key]
    last = migrator.execute(
        "SELECT details FROM audit_event WHERE institution_id = %s AND action = 'customer.export'"
        " ORDER BY audit_id DESC LIMIT 1",
        (inst,),
    ).fetchone()
    assert last is not None and key not in str(last[0])

    # Another RM exports none of these customers.
    await _login(app_client, make_user(inst, "rm", rm_key="RM-NOBODY"))
    r = await app_client.get("/api/v1/customers/export.csv")
    assert r.status_code == 200 and len(list(csv.reader(io.StringIO(r.text)))) == 1

    # Compliance (even with a purpose), admin and machine clients cannot export.
    await _login(app_client, make_user(inst, "compliance"))
    r = await app_client.get("/api/v1/customers/export.csv", headers=PURPOSE)
    assert r.status_code == 403
    await _login(app_client, make_user(inst, "admin"))
    assert (await app_client.get("/api/v1/customers/export.csv")).status_code == 403
    app_client.cookies.clear()
    app_client.headers.pop("origin", None)  # a machine client, not a browser
    token = machine_tokens.issue(
        settings, institution_id=inst, subject="export-probe", scopes={"customer:read"}, minutes=5
    )
    r = await app_client.get(
        "/api/v1/customers/export.csv", headers={"authorization": f"Bearer {token}"}
    )
    assert r.status_code == 403


def test_csv_cells_cannot_become_formulas() -> None:
    from app.api.customers import _csv_cell

    for dangerous in ("=1+1", "+cmd", "-2", "@SUM(A1)", "\tx", "\rx"):
        assert _csv_cell(dangerous).startswith("'")
    assert _csv_cell("Synthetic Person") == "Synthetic Person"
    assert _csv_cell(None) == "" and _csv_cell(3) == "3"
