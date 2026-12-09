"""Optional model gateway end to end (ADR-048) on PostgreSQL: the spend ledger never lets
concurrent calls pass the cap, the assistant rewords only verified statements and records the
model (never the key) in the audit log, and the status endpoint shows state and model only.
The gateway is a fake on 127.0.0.1; nothing calls the network."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant.llm_budget import CapReached, PgSpendLedger
from app.core.db import create_engine_for
from app.core.settings import Settings
from app.devtools.seed_users import ensure_default_rule_sets
from fake_gateway import MODELS, FakeGateway, fake_gateway
from worker import insights

pytestmark = pytest.mark.integration
KEY = "sk-test-integration-not-real"
URL = "/api/v1/assistant/query"


@pytest.fixture
def clean_ledger(migrator: psycopg.Connection) -> Iterator[None]:
    migrator.execute("DELETE FROM llm_usage")
    yield
    migrator.execute("DELETE FROM llm_usage")


@pytest.fixture
async def app_engine(settings: Settings, migrated_db: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine_for(settings, "app")
    yield engine
    await engine.dispose()


async def test_ledger_reservations_never_pass_cap(
    app_engine: AsyncEngine, clean_ledger: None, migrator: psycopg.Connection
) -> None:
    ledger = PgSpendLedger(app_engine)

    async def one() -> bool:
        try:
            await ledger.reserve("m", "assistant", 300, 1_000)
        except CapReached:
            return False
        return True

    results = await asyncio.gather(*(one() for _ in range(10)))
    assert results.count(True) == 3
    assert await ledger.spent_micro() == 900
    statuses = migrator.execute(
        "SELECT status, count(*) FROM llm_usage GROUP BY status ORDER BY status"
    ).fetchall()
    assert statuses == [("refused_cap", 7), ("reserved", 3)]
    uid = await ledger.reserve("m", "check", 50, 1_000)
    await ledger.settle(uid, status="settled", cost_micro=10, input_tokens=5, output_tokens=1)
    await ledger.settle(uid, status="failed", cost_micro=999)  # already settled: no change
    assert await ledger.spent_micro() == 910


async def test_app_role_cannot_rewrite_history(settings: Settings, clean_ledger: None) -> None:
    with psycopg.connect(settings.pg_conninfo("app"), autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM llm_usage")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE llm_usage SET model = 'x'")


@pytest.fixture
async def computed(
    settings: Settings,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
) -> uuid.UUID:
    inst = seed_institution("llm", seed=7)
    ensure_default_rule_sets(migrator, inst)
    engine = create_engine_for(settings, "worker")
    try:
        await insights.enqueue_daily(engine, institution_id=inst)
        while (await insights.process_refresh(engine, batch=50)).claimed:
            pass
    finally:
        await engine.dispose()
    return inst


async def _client(settings: Settings, gw: FakeGateway, cap: str) -> AsyncIterator[AsyncClient]:
    from app.main import create_app

    llm = settings.model_copy(
        update={
            "llm_enabled": True,
            "llm_base_url": gw.url,
            "llm_api_key": KEY,
            "llm_model": MODELS[0],
            "llm_spend_cap_usd": Decimal(cap),
            "llm_price_input_per_mtok_usd": Decimal("0.40"),
            "llm_price_output_per_mtok_usd": Decimal("1.60"),
        }
    )
    llm = Settings.model_validate(llm.model_dump())  # re-run validation
    app = create_app(llm)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="https://testserver",
            headers={"origin": "https://testserver"},
        ) as client:
            yield client


async def _login(client: AsyncClient, user: dict[str, object]) -> dict[str, str]:
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text
    return {"x-csrf-token": str(r.json()["csrf_token"])}


def _customer(migrator: psycopg.Connection, inst: uuid.UUID) -> str:
    row = migrator.execute(
        "SELECT p.party_key FROM party p"
        " JOIN rm_assignment a ON a.party_id = p.party_id AND a.system_to IS NULL"
        "   AND a.valid_to IS NULL"
        " JOIN account_holder h ON h.party_id = p.party_id AND h.system_to IS NULL"
        " WHERE p.institution_id = %s ORDER BY p.party_key LIMIT 1",
        (inst,),
    ).fetchone()
    assert row is not None
    return str(row[0])


async def test_assistant_uses_model_within_cap(
    settings: Settings,
    computed: uuid.UUID,
    clean_ledger: None,
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> None:
    inst = computed
    key = _customer(migrator, inst)
    rm_key, _ = rm_of(inst, key)
    rm = make_user(inst, "rm", rm_key=rm_key)
    admin = make_user(inst, "admin")
    question = "Brief me for a meeting about 12345 please"
    with fake_gateway() as gw:
        async for client in _client(settings, gw, cap="5"):
            h = await _login(client, rm)
            r = await client.get("/api/v1/assistant/status")
            assert r.json() == {
                "state": "ready",
                "model": MODELS[0],
                "spent_usd": None,
                "cap_usd": None,
            }
            r = await client.post(URL, json={"customer_id": key, "question": question}, headers=h)
            assert r.status_code == 200, r.text
            a = r.json()
            assert a["mode"] == "llm" and a["model"] == MODELS[0]
            assert a["summary"] == "Here is what the records show."
            assert all(c["text"].startswith("In short: ") for c in a["facts"] + a["inferences"])
            assert any(MODELS[0] in x for x in a["limitations"])
            # What left the machine: no question, no key in the body.
            (call,) = gw.chats()
            sent = json.dumps(call.body)
            assert "12345" not in sent and KEY not in sent
            assert call.headers["authorization"] == f"Bearer {KEY}"

            await _login(client, admin)
            r = await client.get("/api/v1/assistant/status")
            s = r.json()
            assert s["state"] == "ready" and s["cap_usd"] == "5.000000"
            assert s["spent_usd"] == "0.000720"
            assert KEY not in r.text and gw.url not in r.text
    details: Any = migrator.execute(
        "SELECT details FROM audit_event WHERE action = 'assistant.query' AND institution_id = %s"
        " ORDER BY audit_id DESC LIMIT 1",
        (inst,),
    ).fetchone()
    assert details is not None and details[0]["mode"] == "llm"
    assert details[0]["model"] == MODELS[0]
    assert KEY not in json.dumps(details[0])
    assert migrator.execute("SELECT status, purpose FROM llm_usage").fetchall() == [
        ("settled", "assistant")
    ]


async def test_assistant_falls_back_when_cap_reached(
    settings: Settings,
    computed: uuid.UUID,
    clean_ledger: None,
    migrator: psycopg.Connection,
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> None:
    inst = computed
    key = _customer(migrator, inst)
    rm_key, _ = rm_of(inst, key)
    rm = make_user(inst, "rm", rm_key=rm_key)
    with fake_gateway() as gw:
        async for client in _client(settings, gw, cap="0.000100"):
            h = await _login(client, rm)
            r = await client.post(URL, json={"customer_id": key, "question": "Brief me"}, headers=h)
            a = r.json()
            assert a["mode"] == "deterministic" and a["model"] is None and a["facts"]
            assert any("spend cap" in x for x in a["limitations"])
            r = await client.get("/api/v1/assistant/status")
            assert r.json()["state"] == "stopped_spend_cap"
        assert gw.chats() == []
    assert migrator.execute("SELECT status FROM llm_usage").fetchall() == [("refused_cap",)]
