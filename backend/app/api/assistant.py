"""Assistant (Phase 4 S9, CORE-10, handbook §9): one question about one customer, answered from
the typed tools' evidence with citations, or declined. Deterministic while the LLM adapter is
disabled (decision D18 open). Audited with the intents and tools used, never the question
text (it may hold personal details)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from app.assistant.service import Answer, answer
from app.assistant.tools import CUSTOMER_KEY, LIMITER, ToolContext
from app.audit.recorder import record
from app.auth.scope import ScopedReader, require_party, resolve
from app.core.db import tenant_transaction
from app.core.problems import problem_responses

router = APIRouter(prefix="/api/v1/assistant", tags=["assistant"])


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: Annotated[str, Field(pattern=CUSTOMER_KEY)]
    question: Annotated[str, Field(min_length=2, max_length=500)]


@router.post(
    "/query",
    response_model=Answer,
    operation_id="askAssistant",
    responses=problem_responses(401, 403, 404, 422, 429, 503, 504),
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
                "purpose": scope.purpose,
            },
        )
    return result
