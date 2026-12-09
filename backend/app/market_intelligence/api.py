"""Sector research API (Phase 5B, WEALTH-02, handbook §18.10). Behind FINWOVEN_FEATURE_WEALTH.

Research is about sectors, not customers: any signed-in RM, manager or compliance user may read
it, and no customer data is joined. Machine clients get 403 until the 5E tools. Dossiers are
computed at the requested (valid_at, known_at), so a replay shows what was known then. Material
events are reviewed by compliance (`research:review`); each decision is insert-only and audited.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.api.customers import resolve_point
from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses
from app.market_intelligence import store
from app.market_intelligence.dossier import Point
from app.wealth.api import wealth_enabled

router = APIRouter(prefix="/api/v1", tags=["research"], dependencies=[Depends(wealth_enabled)])
Reader = Annotated[Principal, Depends(require("customer:read"))]
Reviewer = Annotated[Principal, Depends(require("research:review"))]
SectorKey = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")]
SectionStatus = Literal["ok", "stale", "blocked", "empty", "suppressed", "none"]


def _users_only(p: Principal) -> None:
    if p.kind != "user":
        raise Problem(403, "Research is not available to machine clients yet.")


class SectorSummary(BaseModel):
    sector_key: str
    parent_key: str | None
    name: str
    description: str | None
    synthetic: bool
    issuers: int
    refreshed_at: datetime | None
    flags: list[str]


class Growth(BaseModel):
    value_bps: int | None
    reason: str | None
    label: str
    years: str | None = None
    from_period_end: str | None = None
    to_period_end: str | None = None


class MetricPoint(BaseModel):
    version_id: int
    period_start: date
    period_end: date
    value: str
    released_on: date
    source: str
    synthetic: bool
    usable: bool


class Series(BaseModel):
    metric_name: str
    geography: str
    unit: str
    currency: str | None
    definition: str
    stale: bool
    points: list[MetricPoint]
    growth: Growth


class HistoricalSection(BaseModel):
    status: SectionStatus
    series: list[Series]


class Realized(BaseModel):
    actual: str | None
    error: str | None


class Projection(BaseModel):
    version_id: int
    kind: Literal["forecast", "assumption"]
    metric_name: str
    geography: str
    unit: str
    currency: str | None
    value: str
    value_low: str | None
    value_high: str | None
    target_start: date
    target_end: date
    issued_at: datetime
    assumptions: str | None
    method: str | None
    source: str
    synthetic: bool
    stale: bool
    usable: bool
    realized: Realized | None


class ProjectionSection(BaseModel):
    status: SectionStatus
    items: list[Projection]


class Impact(BaseModel):
    direction: str
    mechanism: str | None
    horizon: str
    confidence: str
    counterevidence: str | None
    label: str


class StageStep(BaseModel):
    stage: str
    published_at: datetime


class EventOut(BaseModel):
    version_id: int
    event_key: str
    title: str
    event_type: str
    stage: str
    in_force: bool
    published_at: datetime
    effective_on: date | None
    ingested_at: datetime
    issuer_key: str | None
    impact: Impact
    material: bool
    review: Literal["approved", "rejected", "awaiting_review", "not_required"]
    source: str
    synthetic: bool
    usable: bool
    stages: list[StageStep]


class EventSection(BaseModel):
    status: SectionStatus
    awaiting_review: int
    items: list[EventOut]


class SentimentSection(BaseModel):
    status: SectionStatus
    label: str
    window_start: date | None = None
    window_end: date | None = None
    classified: int | None = None
    minimum_sample: int | None = None
    positive: int | None = None
    neutral: int | None = None
    negative: int | None = None
    unclassified: int | None = None
    distinct_sources: int | None = None
    spam_removed: int | None = None
    languages: list[str] = []
    language_coverage_bps: int | None = None
    index_bps: int | None = None
    source: str | None = None
    synthetic: bool | None = None


class Dossier(BaseModel):
    sector_key: str
    name: str
    valid_at: date
    known_at: datetime
    synthetic: bool
    historical: HistoricalSection
    forecasts: ProjectionSection
    assumptions: ProjectionSection
    events: EventSection
    sentiment: SentimentSection
    flags: list[str]
    policy: dict[str, Any]
    inputs: dict[str, Any]
    disclaimer: str


DISCLAIMER = (
    "Synthetic research fixtures for demonstration, not market data or advice. Historical"
    " values, forecasts, assumptions and sentiment are kept apart; sector growth is not an"
    " investor return."
)


class ReviewItem(BaseModel):
    version_id: int
    event_key: str
    sector_key: str
    title: str
    event_type: str
    stage: str
    published_at: datetime
    source: str


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    note: Annotated[str, Field(max_length=500)] | None = None


class ReviewOut(BaseModel):
    review_id: int
    version_id: int
    decision: str
    reviewed_at: datetime


class SourceOut(BaseModel):
    source_key: str
    name: str
    kind: str
    rights_note: str
    excerpts_allowed: bool
    synthetic: bool
    verified_at: datetime | None
    accepted: int
    duplicates: int
    rejected: int


@router.get(
    "/sectors",
    response_model=list[SectorSummary],
    operation_id="listSectors",
    responses=problem_responses(401, 403, 404),
)
async def list_sectors(request: Request, principal: Reader) -> list[SectorSummary]:
    _users_only(principal)
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = await store.sectors(conn)
    return [
        SectorSummary(
            sector_key=r["sector_key"],
            parent_key=r["parent_key"],
            name=r["name"],
            description=r["description"],
            synthetic=r["synthetic"],
            issuers=r["issuers"],
            refreshed_at=r["computed_at"],
            flags=list(r["flags"] or []),
        )
        for r in rows
    ]


@router.get(
    "/sectors/{sector_key}/dossier",
    response_model=Dossier,
    operation_id="getSectorDossier",
    responses=problem_responses(401, 403, 404, 422),
)
async def get_dossier(
    sector_key: SectorKey,
    request: Request,
    principal: Reader,
    valid_at: Annotated[date | None, Query()] = None,
    known_at: Annotated[datetime | None, Query()] = None,
) -> Dossier:
    _users_only(principal)
    p = resolve_point(valid_at, known_at)
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        content = await store.dossier(conn, sector_key, Point(p.valid_at, p.known_at))
    if content is None:
        raise Problem(404, "Sector not found.")
    return Dossier.model_validate({**content, "disclaimer": DISCLAIMER})


@router.get(
    "/research/review",
    response_model=list[ReviewItem],
    operation_id="listResearchReview",
    responses=problem_responses(401, 403, 404),
)
async def review_queue(request: Request, principal: Reviewer) -> list[ReviewItem]:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT e.version_id, e.event_key, e.sector_key, e.title, e.event_type,"
                    " e.stage, e.published_at, rs.name AS source FROM market_event_version e"
                    " JOIN research_record rr ON rr.institution_id = e.institution_id"
                    "  AND rr.record_id = e.record_id"
                    " JOIN research_source rs ON rs.institution_id = rr.institution_id"
                    "  AND rs.source_id = rr.source_id"
                    " WHERE e.material AND e.system_to IS NULL AND NOT EXISTS ("
                    "   SELECT 1 FROM market_event_review v"
                    "   WHERE v.institution_id = e.institution_id"
                    "     AND v.event_version_id = e.version_id)"
                    # Only the latest stage of each event is reviewed; earlier stages are history.
                    " AND NOT EXISTS (SELECT 1 FROM market_event_version n"
                    "   WHERE n.institution_id = e.institution_id"
                    "   AND n.event_key = e.event_key AND n.system_to IS NULL"
                    "   AND (n.published_at, n.version_id) > (e.published_at, e.version_id))"
                    " ORDER BY e.published_at DESC LIMIT 200"
                )
            )
        ).all()
    return [ReviewItem.model_validate(dict(r._mapping)) for r in rows]


@router.post(
    "/research/events/{version_id}/review",
    response_model=ReviewOut,
    status_code=201,
    operation_id="reviewMarketEvent",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def review_event(
    version_id: Annotated[int, Path(gt=0, le=2**62)],
    body: ReviewIn,
    request: Request,
    principal: Reviewer,
) -> ReviewOut:
    inst = principal.institution_id
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        ev = (
            await conn.execute(
                text(
                    "SELECT event_key, material, system_to FROM market_event_version"
                    " WHERE version_id = :id"
                ),
                {"id": version_id},
            )
        ).first()
        if ev is None:
            raise Problem(404, "Event version not found.")
        if not ev.material:
            raise Problem(400, "Only material events are reviewed.")
        if ev.system_to is not None:
            raise Problem(409, "This version has been replaced; review the current one.")
        later = (
            await conn.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM market_event_version n"
                    "   WHERE n.institution_id = e.institution_id"
                    "   AND n.event_key = e.event_key AND n.system_to IS NULL"
                    "   AND (n.published_at, n.version_id) > (e.published_at, e.version_id))"
                    " FROM market_event_version e WHERE e.version_id = :id"
                ),
                {"id": version_id},
            )
        ).scalar_one()
        if later:
            raise Problem(409, "A later stage of this event exists; review that one.")
        try:
            async with conn.begin_nested():
                row = (
                    await conn.execute(
                        text(
                            "INSERT INTO market_event_review (institution_id, event_version_id,"
                            " decision, note, reviewed_by) VALUES (:inst, :id, :d, :note,"
                            " :me) RETURNING review_id, reviewed_at"
                        ),
                        {
                            "inst": inst,
                            "id": version_id,
                            "d": body.decision,
                            "note": body.note,
                            "me": uuid.UUID(principal.subject),
                        },
                    )
                ).one()
        except IntegrityError:
            raise Problem(409, "This event version has already been reviewed.") from None
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action="research.event.reviewed",
            outcome="success",
            target_type="market_event_version",
            target_id=str(version_id),
            details={"event_key": ev.event_key, "decision": body.decision},
        )
    return ReviewOut(
        review_id=row.review_id,
        version_id=version_id,
        decision=body.decision,
        reviewed_at=row.reviewed_at,
    )


@router.get(
    "/research/sources",
    response_model=list[SourceOut],
    operation_id="listResearchSources",
    responses=problem_responses(401, 403, 404),
)
async def list_sources(request: Request, principal: Reviewer) -> list[SourceOut]:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT s.source_key, s.name, s.kind, s.rights_note, s.excerpts_allowed,"
                    " s.synthetic, s.verified_at,"
                    " count(r.*) FILTER (WHERE r.outcome = 'accepted') AS accepted,"
                    " count(r.*) FILTER (WHERE r.outcome = 'duplicate') AS duplicates,"
                    " count(r.*) FILTER (WHERE r.outcome = 'rejected') AS rejected"
                    " FROM research_source s LEFT JOIN research_record r"
                    "   ON r.institution_id = s.institution_id AND r.source_key = s.source_key"
                    " GROUP BY s.source_id ORDER BY s.source_key"
                )
            )
        ).all()
    return [SourceOut.model_validate(dict(r._mapping)) for r in rows]
