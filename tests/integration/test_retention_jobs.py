"""Worker retention jobs (Phase 6 S5, GOV-02): expired login sessions are purged, live ones stay.
Before Phase 6 an expired session row was only removed at logout."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable

import psycopg
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import create_engine_for
from app.core.settings import Settings
from worker import retention

pytestmark = pytest.mark.integration


@pytest.fixture
async def worker_engine(settings: Settings, migrated_db: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine_for(settings, "worker")
    yield engine
    await engine.dispose()


async def test_expired_sessions_are_purged(
    app_client: AsyncClient,
    make_institution: Callable[[str], uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    migrator: psycopg.Connection,
    worker_engine: AsyncEngine,
) -> None:
    inst = make_institution("retention")
    for _ in range(2):
        user = make_user(inst, "rm", rm_key=f"RM-RET-{uuid.uuid4().hex[:6]}")
        app_client.cookies.clear()  # a login with a live cookie replaces that session
        r = await app_client.post(
            "/api/v1/auth/login",
            json={"username": user["username"], "password": user["password"]},
        )
        assert r.status_code == 200, r.text
    rows = migrator.execute(
        "SELECT session_hash FROM user_session WHERE institution_id = %s ORDER BY created_at",
        (inst,),
    ).fetchall()
    assert len(rows) == 2
    migrator.execute(
        "UPDATE user_session SET idle_expires_at = now() - interval '1 minute',"
        " absolute_expires_at = now() - interval '1 minute' WHERE session_hash = %s",
        (rows[0][0],),
    )
    assert await retention.purge_expired_sessions(worker_engine) >= 1
    left = migrator.execute(
        "SELECT session_hash FROM user_session WHERE institution_id = %s", (inst,)
    ).fetchall()
    assert [r[0] for r in left] == [rows[1][0]]
