"""Liveness and readiness (no authentication; reveals no data)."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text

from app.core.logging import get_logger
from app.core.problems import problem_response

router = APIRouter(prefix="/api/v1/health", tags=["health"])
log = get_logger(__name__)
CHECK_TIMEOUT_SECONDS = 3.0


class Live(BaseModel):
    status: Literal["ok"]


class DependencyStatus(BaseModel):
    name: str
    ok: bool


class Ready(BaseModel):
    status: Literal["ready"]
    data_mode: Literal["synthetic"]
    checks: list[DependencyStatus]


@router.get("/live", response_model=Live, operation_id="healthLive")
async def live() -> Live:
    return Live(status="ok")


async def _check_postgres(request: Request) -> bool:
    engine = request.app.state.pg_engine
    async with engine.connect() as conn:
        mode = (
            await conn.execute(text("SELECT value FROM schema_info WHERE key = 'data_mode'"))
        ).scalar_one_or_none()
    return bool(mode == "synthetic")


async def _check_neo4j(request: Request) -> bool:
    rows = await request.app.state.graph_reader.run("health.ping")
    return bool(rows and rows[0].get("ok") == 1)


async def _safe(name: str, coro: Coroutine[Any, Any, bool]) -> DependencyStatus:
    try:
        ok = await asyncio.wait_for(coro, timeout=CHECK_TIMEOUT_SECONDS)
    except Exception as exc:  # any failure means not ready; details go to the log only
        log.warning("readiness_check_failed", dependency=name, error_type=type(exc).__name__)
        ok = False
    return DependencyStatus(name=name, ok=bool(ok))


@router.get(
    "/ready",
    response_model=Ready,
    operation_id="healthReady",
    responses={
        503: {
            "description": "A dependency is unavailable",
            "content": {"application/problem+json": {}},
        }
    },
)
async def ready(request: Request) -> Ready | JSONResponse:
    checks = list(
        await asyncio.gather(
            _safe("postgresql", _check_postgres(request)), _safe("neo4j", _check_neo4j(request))
        )
    )
    if all(c.ok for c in checks):
        return Ready(status="ready", data_mode="synthetic", checks=checks)
    return problem_response(
        request,
        503,
        title="Not ready",
        detail="One or more dependencies are unavailable.",
        extra={"checks": [c.model_dump() for c in checks]},
    )
