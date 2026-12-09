"""Typed tools over HTTP (Phase 4 S8, CORE-10, GOV-01, handbook §9 "agent consumer: governed
tool interface"). For scoped machine clients and for testing; the assistant calls the same
functions in process. Every call is authorized with the caller's scope today, bounded, rate
limited and audited (success, refusal or failure). There is no free-form query parameter."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import IntegrityError

from app.assistant.tools import LIMITER, TOOLS, Tool, ToolContext, ToolResult, run_tool
from app.audit.recorder import record
from app.auth.scope import ScopedReader, resolve
from app.core.db import tenant_transaction
from app.core.logging import get_logger
from app.core.problems import Problem, problem_responses

router = APIRouter(prefix="/api/v1/tools", tags=["tools"])
log = get_logger(__name__)


class ToolInfo(BaseModel):
    name: str
    description: str
    args_schema: dict[str, Any]


@router.get(
    "",
    response_model=list[ToolInfo],
    operation_id="listTools",
    responses=problem_responses(401, 403, 422),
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


def _inline(schema: dict[str, Any]) -> dict[str, Any]:
    """The tool's argument schema with local $defs references inlined, for the OpenAPI body."""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                return walk(defs[ref.removeprefix("#/$defs/")])
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return dict(walk(schema))


async def _body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        raise Problem(400, "The request body must be a JSON object.") from None
    if not isinstance(body, dict):
        raise Problem(422, "Tool arguments must be a JSON object.")
    return body


def register(target: APIRouter, tools: dict[str, Tool], name: str) -> None:
    """One route per approved tool, so each documents its own argument schema. The handler
    validates the arguments itself so that refusals are audited too. Optional modules (wealth)
    register their own registry on their own router."""
    tool = tools[name]

    async def endpoint(request: Request, caller: ScopedReader) -> ToolResult:
        return await call_tool(name, request, caller, await _body(request), tools=tools)

    endpoint.__name__ = f"tool_{name}"
    target.add_api_route(
        f"/{name}",
        endpoint,
        methods=["POST"],
        response_model=ToolResult,
        operation_id=f"tool_{name}",
        summary=tool.description,
        responses=problem_responses(400, 401, 403, 404, 409, 422, 429, 503, 504),
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/json": {"schema": _inline(tool.args.model_json_schema())}},
            }
        },
    )


async def call_tool(
    name: str,
    request: Request,
    caller: Any,
    args: dict[str, Any],
    *,
    tools: dict[str, Tool] | None = None,
) -> ToolResult:
    principal = caller.principal
    engine = request.app.state.pg_engine
    try:
        LIMITER.check(f"{principal.institution_id}:{principal.subject}")
        async with tenant_transaction(engine, principal.institution_id) as conn:
            scope = await resolve(conn, principal, caller.purpose)
            ctx = ToolContext(conn, scope, principal, request.app.state.graph_reader)
            result = await run_tool(ctx, name, args, tools)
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
    """The tool's transaction rolled back; record the refusal in its own transaction. A token
    for an institution that does not exist cannot be audited against it (foreign key)."""
    principal = caller.principal
    try:
        await _record_refusal(engine, caller, name, args, why)
    except IntegrityError:
        log.warning("tool_refusal_unaudited", reason=why, actor_type=principal.kind)


async def _record_refusal(
    engine: Any, caller: Any, name: str, args: dict[str, Any], why: str
) -> None:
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


for _name in TOOLS:
    register(router, TOOLS, _name)
