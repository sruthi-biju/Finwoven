"""Assistant (Phase 4 S9, CORE-10, handbook §9): one question about one customer, answered from
the typed tools' evidence with citations, or declined. Deterministic while the LLM adapter is
disabled (decision D18 open). Audited with the intents and tools used, never the question
text (it may hold personal details)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.assistant.gaps import record_gap
from app.assistant.service import Answer, answer, is_unsupported
from app.assistant.tools import CUSTOMER_KEY, LIMITER, ToolContext
from app.audit.recorder import record
from app.auth.deps import CurrentPrincipal, require
from app.auth.principal import Principal
from app.auth.scope import ScopedReader, require_party, resolve
from app.core.db import tenant_transaction
from app.core.problems import problem_responses

router = APIRouter(prefix="/api/v1/assistant", tags=["assistant"])
GapReader = Annotated[Principal, Depends(require("audit:read"))]


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: Annotated[str, Field(pattern=CUSTOMER_KEY)]
    question: Annotated[str, Field(min_length=2, max_length=500)]


@router.post(
    "/query",
    response_model=Answer,
    operation_id="askAssistant",
    responses=problem_responses(400, 401, 403, 404, 422, 429, 503, 504),
)
async def ask(body: Question, request: Request, caller: ScopedReader) -> Answer:
    principal = caller.principal
    LIMITER.check(f"{principal.institution_id}:{principal.subject}")
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, caller.purpose)
        await require_party(conn, scope, body.customer_id)  # 404 before any routing
        ctx = ToolContext(conn, scope, principal, request.app.state.graph_reader)
        result, tools = await answer(
            ctx, request.app.state.llm_adapter, body.customer_id, body.question
        )
        gap = is_unsupported(body.question)
        if gap:
            await record_gap(conn, principal, body.question, body.customer_id)
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type=principal.kind,
            actor_id=principal.subject,
            action="assistant.query",
            outcome="success",
            target_type="customer",
            target_id=body.customer_id,
            details={
                "intents": result.question_intents,
                "tools": tools,
                "abstained": result.abstained,
                "evidence_count": len(result.evidence_ids),
                "dropped_claims": result.dropped_claims,
                "question_length": len(body.question),
                "mode": result.mode,
                "model": result.model,
                "purpose": scope.purpose,
                "gap_logged": gap and principal.kind == "user",
            },
        )
    return result


class AssistantStatus(BaseModel):
    state: Literal["disabled", "ready", "stopped_spend_cap"] = Field(
        description="disabled: no model (default); ready: a model rewords answers;"
        " stopped_spend_cap: the spend cap was reached, answers use the rule text"
    )
    model: str | None = Field(description="Model id from configuration; never the key")
    spent_usd: str | None = Field(
        None, description="Spend counted against the cap (admin and compliance only)"
    )
    cap_usd: str | None = Field(None, description="Configured cap (admin and compliance only)")


@router.get(
    "/status",
    response_model=AssistantStatus,
    operation_id="assistantStatus",
    responses=problem_responses(401),
)
async def status(request: Request, principal: CurrentPrincipal) -> AssistantStatus:
    """Whether answers are worded by a model, and which one. Never returns the key or URL."""
    info = await request.app.state.llm_adapter.status()
    show_spend = principal.can("pipeline:read")
    return AssistantStatus(
        state=info["state"],
        model=info["model"],
        spent_usd=info.get("spent_usd") if show_spend else None,
        cap_usd=info.get("cap_usd") if show_spend else None,
    )


class GapGroup(BaseModel):
    question: str = Field(description="Most recent wording, with personal details removed")
    asked: int
    people: int = Field(description="Distinct people who asked it")
    roles: list[str]
    first_asked: datetime
    last_asked: datetime
    nearest_tools: list[str] = Field(description="Approved tools sharing the most words")


class GapReport(BaseModel):
    window_days: int
    total: int
    groups: list[GapGroup]
    note: str


_GAPS_SQL = """
    SELECT question_key, count(*) AS asked, count(DISTINCT user_id) AS people,
           array_agg(DISTINCT role ORDER BY role) AS roles,
           min(occurred_at) AS first_asked, max(occurred_at) AS last_asked,
           (array_agg(question ORDER BY occurred_at DESC))[1] AS question,
           (array_agg(array_to_string(nearest_tools, ',') ORDER BY occurred_at DESC))[1] AS nearest
    FROM assistant_gap
    WHERE occurred_at >= now() - make_interval(days => :days)
    GROUP BY question_key
    ORDER BY count(*) DESC, max(occurred_at) DESC
    LIMIT :limit
"""


@router.get(
    "/gaps",
    response_model=GapReport,
    operation_id="listAssistantGaps",
    responses=problem_responses(401, 403, 422),
)
async def list_gaps(
    request: Request,
    principal: GapReader,
    window_days: Annotated[int, Query(ge=1, le=365)] = 90,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> GapReport:
    """Questions the assistant could not answer because no approved tool fits, grouped by
    wording, most asked first. For deciding which approved tool to build; nothing is built
    from it automatically. Admin and compliance (`audit:read`); no customer data."""
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (await conn.execute(text(_GAPS_SQL), {"days": window_days, "limit": limit})).all()
        total = int(
            (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM assistant_gap"
                        " WHERE occurred_at >= now() - make_interval(days => :days)"
                    ),
                    {"days": window_days},
                )
            ).scalar_one()
        )
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type=principal.kind,
            actor_id=principal.subject,
            action="assistant.gaps.read",
            outcome="success",
            details={"window_days": window_days, "groups": len(rows)},
        )
    return GapReport(
        window_days=window_days,
        total=total,
        groups=[
            GapGroup(
                question=r.question,
                asked=int(r.asked),
                people=int(r.people),
                roles=list(r.roles),
                first_asked=r.first_asked,
                last_asked=r.last_asked,
                nearest_tools=[t for t in (r.nearest or "").split(",") if t],
            )
            for r in rows
        ],
        note=(
            "Questions with no approved tool, personal details removed. A new tool is built"
            " through code, tests and review; nothing here runs a query."
        ),
    )
