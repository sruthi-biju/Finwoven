"""Versioned intelligence rules (Phase 3 S1, handbook §8): list versions, write a draft, approve
a draft. Admin or compliance may draft (`rules:write`); only compliance approves
(`rules:approve`), never a draft they wrote themselves (four eyes; the database checks it too).
Approving retires the engine's previous approved version in the same transaction. Every write
is audited. Thresholds are validated against app.intelligence.rules before they are stored."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text

from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses
from app.intelligence import rules

router = APIRouter(prefix="/api/v1/rule-sets", tags=["rules"])
Reader = Annotated[Principal, Depends(require("rules:read"))]
Writer = Annotated[Principal, Depends(require("rules:write"))]
Approver = Annotated[Principal, Depends(require("rules:approve"))]
EngineName = Literal["opportunity", "churn", "needs", "next_best_action"]


class RuleSet(BaseModel):
    rule_set_id: int
    engine: EngineName
    version: int
    label: str
    status: Literal["draft", "approved", "retired"]
    thresholds: dict[str, Any]
    approval_basis: Literal["reviewer", "seed_illustrative"] | None = Field(
        description="seed_illustrative = the demo seed's uncalibrated v1; nobody approved it"
    )
    created_at: datetime
    approved_at: datetime | None
    approval_note: str | None
    retired_at: datetime | None


class DraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    engine: EngineName
    label: Annotated[str, Field(min_length=1, max_length=200)]
    thresholds: dict[str, Any]


class ApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[str, Field(max_length=500)] | None = None


_SELECT = """
    SELECT rule_set_id, engine, version, label, status, thresholds, approval_basis, created_at,
           approved_at, approval_note, retired_at
    FROM rule_set
"""


def _out(r: Any) -> RuleSet:
    return RuleSet.model_validate(dict(r._mapping))


@router.get(
    "",
    response_model=list[RuleSet],
    operation_id="listRuleSets",
    responses=problem_responses(401, 403, 422),
)
async def list_rule_sets(
    request: Request,
    principal: Reader,
    engine: Annotated[EngineName | None, Query()] = None,
) -> list[RuleSet]:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (
            await conn.execute(
                text(
                    _SELECT + " WHERE (CAST(:engine AS text) IS NULL OR engine = :engine)"
                    " ORDER BY engine, version DESC LIMIT 200"
                ),
                {"engine": engine},
            )
        ).all()
    return [_out(r) for r in rows]


@router.post(
    "",
    response_model=RuleSet,
    status_code=201,
    operation_id="createRuleSetDraft",
    responses=problem_responses(400, 401, 403, 422),
)
async def create_draft(body: DraftIn, request: Request, principal: Writer) -> RuleSet:
    try:
        parsed = rules.validate_thresholds(body.engine, body.thresholds)
    except (ValidationError, ValueError) as exc:
        raise Problem(400, f"Thresholds are not valid for {body.engine}: {str(exc)[:400]}") from exc
    inst = principal.institution_id
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        # Lock the engine's rows so two drafts cannot take the same version number.
        await conn.execute(
            text("SELECT 1 FROM rule_set WHERE engine = :engine FOR UPDATE"),
            {"engine": body.engine},
        )
        row = (
            await conn.execute(
                text(
                    "INSERT INTO rule_set (institution_id, engine, version, thresholds, label,"
                    " created_by) SELECT :inst, :engine,"
                    " COALESCE((SELECT max(version) FROM rule_set WHERE engine = :engine), 0) + 1,"
                    " CAST(:thresholds AS jsonb), :label, :user RETURNING rule_set_id"
                ),
                {
                    "inst": inst,
                    "engine": body.engine,
                    "thresholds": json.dumps(parsed.model_dump(mode="json")),
                    "label": body.label,
                    "user": uuid.UUID(principal.subject),
                },
            )
        ).one()
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action="rules.draft.created",
            outcome="success",
            target_type="rule_set",
            target_id=str(row.rule_set_id),
            details={"engine": body.engine},
        )
        out = (
            await conn.execute(text(_SELECT + " WHERE rule_set_id = :id"), {"id": row.rule_set_id})
        ).one()
    return _out(out)


@router.post(
    "/{rule_set_id}/approve",
    response_model=RuleSet,
    operation_id="approveRuleSet",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def approve(
    rule_set_id: Annotated[int, Path(gt=0)],
    body: ApprovalIn,
    request: Request,
    principal: Approver,
) -> RuleSet:
    inst = principal.institution_id
    user = uuid.UUID(principal.subject)
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        draft = (
            await conn.execute(
                text(
                    "SELECT engine, status, created_by FROM rule_set"
                    " WHERE rule_set_id = :id FOR UPDATE"
                ),
                {"id": rule_set_id},
            )
        ).first()
        if draft is None:
            raise Problem(404, "Rule set not found.")
        if draft.status != "draft":
            raise Problem(409, "Only a draft can be approved.")
        if draft.created_by == user:
            raise Problem(403, "A rule set must be approved by someone other than its author.")
        await conn.execute(
            text(
                "UPDATE rule_set SET status = 'retired', retired_at = now()"
                " WHERE engine = :engine AND status = 'approved'"
            ),
            {"engine": draft.engine},
        )
        await conn.execute(
            text(
                "UPDATE rule_set SET status = 'approved', approval_basis = 'reviewer',"
                " approved_at = now(), approved_by = :user, approval_note = :note"
                " WHERE rule_set_id = :id"
            ),
            {"user": user, "note": body.note, "id": rule_set_id},
        )
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action="rules.approved",
            outcome="success",
            target_type="rule_set",
            target_id=str(rule_set_id),
            details={"engine": draft.engine},
        )
        out = (
            await conn.execute(text(_SELECT + " WHERE rule_set_id = :id"), {"id": rule_set_id})
        ).one()
    return _out(out)
