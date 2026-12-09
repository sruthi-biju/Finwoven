"""Wealth tools over HTTP (Phase 5E): the 5E typed tools, registered on their own router so
they exist only with FINWOVEN_FEATURE_WEALTH on. Calls go through the core tool runner (scope,
limits, rate limit, audit of success and refusal)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.tools import ToolInfo, register
from app.auth.scope import ScopedReader
from app.core.problems import Problem, problem_responses
from app.wealth.api import wealth_enabled
from app.wealth.tools import WEALTH_TOOLS

router = APIRouter(
    prefix="/api/v1/tools/wealth", tags=["tools"], dependencies=[Depends(wealth_enabled)]
)


@router.get(
    "",
    response_model=list[ToolInfo],
    operation_id="listWealthTools",
    responses=problem_responses(401, 403, 404, 422),
)
async def list_wealth_tools(caller: ScopedReader) -> list[ToolInfo]:
    if caller.principal.kind != "user":
        raise Problem(403, "Wealth tools are not available to machine clients.")
    return [
        ToolInfo(name=t.name, description=t.description, args_schema=t.args.model_json_schema())
        for t in WEALTH_TOOLS.values()
    ]


for _name in WEALTH_TOOLS:
    register(router, WEALTH_TOOLS, _name)
