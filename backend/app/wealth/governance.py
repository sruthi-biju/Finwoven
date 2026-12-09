"""Wealth 5A governance routes: the current questionnaire and suitability policy versions.

Policies follow the rule-set model (Phase 3): admin or compliance drafts (`rules:write`), only
compliance approves (`rules:approve`), never their own draft (four eyes, checked in the database
too). Approving retires the previous approved version in the same transaction; readiness replays
use the version that was approved at their knowledge time. Every write is audited.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text

from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses
from app.suitability import policy as policy_rules
from app.wealth.api import wealth_enabled

router = APIRouter(prefix="/api/v1/wealth", tags=["wealth"], dependencies=[Depends(wealth_enabled)])
AnyUser = Annotated[Principal, Depends(require("customer:read"))]
Reader = Annotated[Principal, Depends(require("rules:read"))]
Writer = Annotated[Principal, Depends(require("rules:write"))]
Approver = Annotated[Principal, Depends(require("rules:approve"))]


class QuestionOption(BaseModel):
    label: str
    score: int


class Question(BaseModel):
    text: str
    options: dict[str, QuestionOption]


class QuestionnaireOut(BaseModel):
    questionnaire_id: int
    version: int
    status: Literal["illustrative", "approved", "retired"]
    title: str
    questions: dict[str, Question]
    validated: bool = Field(description="False until an approved, tested version exists")


class PolicyOut(BaseModel):
    policy_id: int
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


class PolicyDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Annotated[str, Field(min_length=1, max_length=200)]
    thresholds: dict[str, Any]


class ApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[str, Field(max_length=500)] | None = None


_SELECT = """
    SELECT policy_id, version, label, status, thresholds, approval_basis, created_at,
           approved_at, approval_note, retired_at
    FROM suitability_policy
"""


def _out(r: Any) -> PolicyOut:
    return PolicyOut.model_validate(dict(r._mapping))


@router.get(
    "/questionnaire",
    response_model=QuestionnaireOut,
    operation_id="getCurrentQuestionnaire",
    responses=problem_responses(401, 403, 404),
)
async def current_questionnaire(request: Request, principal: AnyUser) -> QuestionnaireOut:
    """The version to use for new answers: the latest approved, else the latest illustrative."""
    if principal.kind != "user":
        raise Problem(403, "Wealth data is not available to machine clients.")
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT questionnaire_id, version, status, definition FROM"
                    " questionnaire_version WHERE status <> 'retired'"
                    " ORDER BY (status = 'approved') DESC, version DESC LIMIT 1"
                )
            )
        ).first()
    if row is None:
        raise Problem(404, "No questionnaire is set up.")
    d = row.definition
    return QuestionnaireOut(
        questionnaire_id=row.questionnaire_id,
        version=row.version,
        status=row.status,
        title=d.get("title", ""),
        questions=d.get("questions", {}),
        validated=row.status == "approved",
    )


@router.get(
    "/policies",
    response_model=list[PolicyOut],
    operation_id="listSuitabilityPolicies",
    responses=problem_responses(401, 403, 404),
)
async def list_policies(request: Request, principal: Reader) -> list[PolicyOut]:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (await conn.execute(text(_SELECT + " ORDER BY version DESC LIMIT 200"))).all()
    return [_out(r) for r in rows]


@router.post(
    "/policies",
    response_model=PolicyOut,
    status_code=201,
    operation_id="createSuitabilityPolicyDraft",
    responses=problem_responses(400, 401, 403, 404, 422),
)
async def create_policy_draft(
    body: PolicyDraftIn, request: Request, principal: Writer
) -> PolicyOut:
    try:
        parsed = policy_rules.validate_thresholds(body.thresholds)
    except (ValidationError, ValueError) as exc:
        raise Problem(400, f"Thresholds are not valid: {str(exc)[:400]}") from exc
    inst = principal.institution_id
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        # Serialise drafts so two cannot take the same version number.
        await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('suitability_policy'))"))
        row = (
            await conn.execute(
                text(
                    "INSERT INTO suitability_policy (institution_id, version, thresholds, label,"
                    " created_by) SELECT :inst,"
                    " COALESCE((SELECT max(version) FROM suitability_policy), 0) + 1,"
                    " CAST(:thresholds AS jsonb), :label, :user RETURNING policy_id"
                ),
                {
                    "inst": inst,
                    "thresholds": json.dumps(parsed),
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
            action="wealth.policy.draft_created",
            outcome="success",
            target_type="suitability_policy",
            target_id=str(row.policy_id),
        )
        out = (
            await conn.execute(text(_SELECT + " WHERE policy_id = :id"), {"id": row.policy_id})
        ).one()
    return _out(out)


@router.post(
    "/policies/{policy_id}/approve",
    response_model=PolicyOut,
    operation_id="approveSuitabilityPolicy",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def approve_policy(
    policy_id: Annotated[int, Path(gt=0, le=2**62)],
    body: ApprovalIn,
    request: Request,
    principal: Approver,
) -> PolicyOut:
    inst = principal.institution_id
    user = uuid.UUID(principal.subject)
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        draft = (
            await conn.execute(
                text(
                    "SELECT status, created_by FROM suitability_policy"
                    " WHERE policy_id = :id FOR UPDATE"
                ),
                {"id": policy_id},
            )
        ).first()
        if draft is None:
            raise Problem(404, "Policy not found.")
        if draft.status != "draft":
            raise Problem(409, "Only a draft can be approved.")
        if draft.created_by == user:
            raise Problem(403, "A policy must be approved by someone other than its author.")
        await conn.execute(
            text(
                "UPDATE suitability_policy SET status = 'retired', retired_at = now()"
                " WHERE status = 'approved'"
            )
        )
        await conn.execute(
            text(
                "UPDATE suitability_policy SET status = 'approved', approval_basis = 'reviewer',"
                " approved_at = now(), approved_by = :user, approval_note = :note"
                " WHERE policy_id = :id"
            ),
            {"user": user, "note": body.note, "id": policy_id},
        )
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action="wealth.policy.approved",
            outcome="success",
            target_type="suitability_policy",
            target_id=str(policy_id),
        )
        out = (
            await conn.execute(text(_SELECT + " WHERE policy_id = :id"), {"id": policy_id})
        ).one()
    return _out(out)
