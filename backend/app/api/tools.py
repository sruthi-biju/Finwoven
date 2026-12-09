"""Typed tools over HTTP (Phase 4 S8, CORE-10, GOV-01, handbook §9 "agent consumer: governed
tool interface"). For scoped machine clients and for testing; the assistant calls the same
functions in process. Every call is authorized with the caller's scope today, bounded, rate
limited and audited (success, refusal or failure). There is no free-form query parameter."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Path, Request
from pydantic import BaseModel, ValidationError

from app.assistant.tools import LIMITER, TOOLS, ToolContext, ToolName, ToolResult, run_tool
from app.audit.recorder import record
from app.auth.scope import ScopedReader, resolve
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses

router = APIRouter(prefix="/api/v1/tools", tags=["tools"])


class ToolInfo(BaseModel):
    name: str
    description: str
    args_schema: dict[str, Any]


@router.get(
    "",
    response_model=list[ToolInfo],
    operation_id="listTools",
    responses=problem_responses(401, 403),
)
async def list_tools(caller: ScopedReader) -> list[ToolInfo]:
    del caller  # authentication and customer:read are required to see the catalogue
    return [
        ToolInfo(name=t.name, description=t.description, args_schema=t.args.model_json_schema())
        for t in TOOLS.values()
    ]


def _summary(args: dict[str, Any]) -> dict[str, Any]:
    """What the audit log keeps of the arguments: ids and dates, never free text."""
    keep = {"customer_id", "insight_id", "valid_at", "known_at", "months", "limit"}
    out = {k: v for k, v in args.items() if k in keep and isinstance(v, (str, int))}
    if "query" in args:
        out["query_length"] = len(str(args["query"]))
    return out


@router.post(
    "/{name}",
    response_model=ToolResult,
    operation_id="callTool",
    responses=problem_responses(401, 403, 404, 409, 422, 429, 503, 504),
)
async def call_tool(
    name: Annotated[ToolName, Path()],
    request: Request,
    caller: ScopedReader,
    args: Annotated[dict[str, Any], Body(description="Arguments for the tool, as listTools shows")],
) -> ToolResult:
    principal = caller.principal
    engine = request.app.state.pg_engine
    try:
        LIMITER.check(f"{principal.institution_id}:{principal.subject}")
        async with tenant_transaction(engine, principal.institution_id) as conn:
            scope = await resolve(conn, principal, caller.purpose)
            ctx = ToolContext(conn, scope, principal, request.app.state.graph_reader)
            result = await run_tool(ctx, name, args)
            await record(
                conn,
                institution_id=principal.institution_id,
                actor_type=principal.kind,
                actor_id=principal.subject,
                action="tool.call",
                outcome="success",
                target_type="customer" if result.customer_id else None,
                target_id=result.customer_id,
                details={
                    "tool": name,
                    "args": _summary(args),
                    "purpose": scope.purpose,
                    "evidence_count": len(result.evidence_ids),
                },
            )
            return result
    except ValidationError as exc:
        await _refused(engine, caller, name, args, "invalid_arguments")
        raise Problem(
            422,
            "Invalid tool arguments: "
            + "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:5]
            ),
        ) from None
    except Problem as exc:
        await _refused(engine, caller, name, args, f"http_{exc.status}")
        raise


async def _refused(engine: Any, caller: Any, name: str, args: dict[str, Any], why: str) -> None:
    """The tool's transaction rolled back; record the refusal in its own transaction."""
    principal = caller.principal
    async with tenant_transaction(engine, principal.institution_id) as conn:
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type=principal.kind,
            actor_id=principal.subject,
            action="tool.call",
            outcome="denied" if why in {"http_403", "http_404", "http_429"} else "failure",
            details={
                "tool": name,
                "args": _summary(args),
                "reason": why,
                "purpose": caller.purpose,
            },
        )
