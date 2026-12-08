from __future__ import annotations

import socket

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.settings import Settings
from app.main import create_app

pytestmark = pytest.mark.integration


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def _get(settings: Settings, path: str) -> tuple[int, dict[str, object], str]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://t") as c:
            r = await c.get(path)
            return r.status_code, r.json(), r.headers["content-type"]


async def test_live_always_200(settings: Settings) -> None:
    status, body, _ = await _get(settings, "/api/v1/health/live")
    assert status == 200
    assert body == {"status": "ok"}


@pytest.mark.neo4j
async def test_ready_200_with_both_services(
    settings: Settings, migrated_db: str, neo4j_available: None
) -> None:
    status, body, _ = await _get(settings, "/api/v1/health/ready")
    assert status == 200, body
    assert body["status"] == "ready"
    assert body["data_mode"] == "synthetic"


async def test_ready_503_when_neo4j_unreachable(settings: Settings, migrated_db: str) -> None:
    broken = settings.model_copy(update={"neo4j_uri": f"bolt://127.0.0.1:{_free_port()}"})
    status, body, ctype = await _get(broken, "/api/v1/health/ready")
    assert status == 503
    assert ctype == "application/problem+json"
    checks = {c["name"]: c["ok"] for c in body["checks"]}  # type: ignore[union-attr,index]
    assert checks["neo4j"] is False


async def test_ready_503_when_postgres_unreachable(settings: Settings) -> None:
    broken = settings.model_copy(update={"pg_port": _free_port()})
    status, body, _ = await _get(broken, "/api/v1/health/ready")
    assert status == 503
    checks = {c["name"]: c["ok"] for c in body["checks"]}  # type: ignore[union-attr,index]
    assert checks["postgresql"] is False
