"""Pipeline health (CORE-04, handbook §5 "expose projection lag"): how far the Neo4j projection
is behind PostgreSQL for the caller's institution, measured from the outbox itself.

Everything is read in the caller's RLS scope, except the worker heartbeat (one row for the whole
installation; it says only whether a worker is alive). Requires `pipeline:read` (admin,
compliance). Numbers are measurements of this installation, not service-level promises.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.auth.deps import require
from app.auth.principal import Principal
from app.core.db import tenant_transaction
from app.core.problems import problem_responses

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
Operator = Annotated[Principal, Depends(require("pipeline:read"))]

LAG_WINDOW_EVENTS = 1_000  # lag percentiles over the most recent applied events
LAGGING_AFTER_SECONDS = 60  # oldest pending event older than this -> "lagging"

_OUTBOX_SQL = text(
    """
    SELECT count(*) FILTER (WHERE processed_at IS NULL AND quarantined_at IS NULL) AS pending,
           count(*) FILTER (WHERE quarantined_at IS NOT NULL) AS quarantined,
           extract(epoch FROM now() - min(created_at)
               FILTER (WHERE processed_at IS NULL AND quarantined_at IS NULL)) AS oldest_pending,
           max(processed_at) AS last_applied_at
    FROM outbox_event
    """
)
_LAG_SQL = text(
    """
    SELECT count(*) AS n,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY lag) AS p50,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY lag) AS p95,
           max(lag) AS max
    FROM (SELECT extract(epoch FROM processed_at - created_at) AS lag FROM outbox_event
          WHERE processed_at IS NOT NULL ORDER BY processed_at DESC LIMIT :window) recent
    """
)
_WORKER_SQL = text(
    "SELECT heartbeat_at, leased_until > now() AS alive FROM job_lease"
    " WHERE name = 'outbox-projector'"
)
_CASES_SQL = text("SELECT count(*) FROM identity_review_case WHERE status IN ('open', 'approved')")


class ProjectionLag(BaseModel):
    window_events: int = Field(description="Applied events measured (most recent first)")
    p50_seconds: float | None
    p95_seconds: float | None
    max_seconds: float | None


class PipelineHealth(BaseModel):
    status: Literal["ok", "lagging", "stalled"]
    pending_events: int
    quarantined_events: int
    oldest_pending_seconds: float | None
    last_applied_at: datetime | None
    projection_lag: ProjectionLag
    worker_alive: bool
    worker_heartbeat_at: datetime | None
    identity_cases_waiting: int = Field(description="Open, or approved and not yet applied")


@router.get(
    "/pipeline-health",
    response_model=PipelineHealth,
    operation_id="getPipelineHealth",
    responses=problem_responses(401, 403),
)
async def pipeline_health(request: Request, principal: Operator) -> PipelineHealth:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        out = (await conn.execute(_OUTBOX_SQL)).one()
        lag = (await conn.execute(_LAG_SQL, {"window": LAG_WINDOW_EVENTS})).one()
        worker = (await conn.execute(_WORKER_SQL)).first()
        cases = int((await conn.execute(_CASES_SQL)).scalar_one())
    alive = bool(worker and worker.alive)
    oldest = float(out.oldest_pending) if out.oldest_pending is not None else None
    if out.pending and not alive:
        status: Literal["ok", "lagging", "stalled"] = "stalled"
    elif oldest is not None and oldest > LAGGING_AFTER_SECONDS:
        status = "lagging"
    else:
        status = "ok"

    def num(v: object) -> float | None:
        return None if v is None else round(float(v), 3)  # type: ignore[arg-type]

    return PipelineHealth(
        status=status,
        pending_events=int(out.pending),
        quarantined_events=int(out.quarantined),
        oldest_pending_seconds=num(oldest),
        last_applied_at=out.last_applied_at,
        projection_lag=ProjectionLag(
            window_events=int(lag.n),
            p50_seconds=num(lag.p50),
            p95_seconds=num(lag.p95),
            max_seconds=num(lag.max),
        ),
        worker_alive=alive,
        worker_heartbeat_at=worker.heartbeat_at if worker else None,
        identity_cases_waiting=cases,
    )
