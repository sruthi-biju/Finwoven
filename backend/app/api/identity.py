"""Identity review (CORE-02, handbook §4 identity steps 3-4): list open cases, record a
reviewer's decision, list merges and request a split. The API records decisions and queues an
outbox event; the worker applies them (app.identity.review), so the API never writes identity
facts. Every decision is audited. Requires `identity:review` (compliance role)."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses

router = APIRouter(prefix="/api/v1/identity", tags=["identity"])
Reviewer = Annotated[Principal, Depends(require("identity:review"))]
CaseStatus = Literal["open", "approved", "rejected", "applied"]


class PartyRef(BaseModel):
    customer_id: str
    display_name: str
    status: str


class IdentityCase(BaseModel):
    case_id: int
    source_system: str
    source_customer_key: str
    reason: str
    status: CaseStatus
    candidate: PartyRef | None
    current: PartyRef | None
    rule: str | None
    matched_attributes: list[str]
    held_records: int = Field(description="Source records that waited on this case")
    opened_at: datetime
    decided_at: datetime | None
    decision_note: str | None


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    note: Annotated[str, Field(max_length=500)] | None = None


class Merge(BaseModel):
    merge_id: int
    survivor: PartyRef
    merged: PartyRef
    case_id: int
    merged_at: datetime
    split_at: datetime | None


_CASES = """
    SELECT c.case_id, c.id_source_system, c.source_party_key, c.reason, c.status, c.evidence,
           c.opened_at, c.decided_at, c.decision_note,
           cp.party_key AS cand_key, cp.display_name AS cand_name, cp.status AS cand_status,
           up.party_key AS cur_key, up.display_name AS cur_name, up.status AS cur_status,
           (SELECT count(*) FROM identity_case_record r WHERE r.case_id = c.case_id) AS held
    FROM identity_review_case c
    LEFT JOIN party cp ON cp.party_id = c.candidate_party_id
    LEFT JOIN party up ON up.party_id = c.current_party_id
"""


def _ref(key: str | None, name: str | None, status: str | None) -> PartyRef | None:
    if key is None or name is None or status is None:
        return None
    return PartyRef(customer_id=key, display_name=name, status=status)


def _case(r: Any) -> IdentityCase:
    evidence: dict[str, Any] = r.evidence or {}
    return IdentityCase(
        case_id=r.case_id,
        source_system=r.id_source_system,
        source_customer_key=r.source_party_key,
        reason=r.reason,
        status=r.status,
        candidate=_ref(r.cand_key, r.cand_name, r.cand_status),
        current=_ref(r.cur_key, r.cur_name, r.cur_status),
        rule=evidence.get("rule"),
        matched_attributes=list(evidence.get("matched", [])),
        held_records=r.held,
        opened_at=r.opened_at,
        decided_at=r.decided_at,
        decision_note=r.decision_note,
    )


async def _enqueue(
    conn: AsyncConnection, inst: uuid.UUID, event_type: str, aggregate: str, body: dict[str, Any]
) -> None:
    await conn.execute(
        text(
            "INSERT INTO outbox_event (event_id, institution_id, aggregate_type, aggregate_id,"
            " event_type, payload) VALUES (:eid, :inst, 'identity', :agg, :etype,"
            " CAST(:payload AS jsonb))"
        ),
        {
            "eid": uuid.uuid4(),
            "inst": inst,
            "agg": aggregate,
            "etype": event_type,
            "payload": json.dumps(body),
        },
    )


@router.get(
    "/cases",
    response_model=list[IdentityCase],
    operation_id="listIdentityCases",
    responses=problem_responses(401, 403, 422),
)
async def list_cases(
    request: Request,
    principal: Reviewer,
    status: Annotated[CaseStatus, Query()] = "open",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[IdentityCase]:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (
            await conn.execute(
                text(_CASES + " WHERE c.status = :status ORDER BY c.case_id LIMIT :limit"),
                {"status": status, "limit": limit},
            )
        ).all()
    return [_case(r) for r in rows]


@router.post(
    "/cases/{case_id}/decision",
    response_model=IdentityCase,
    operation_id="decideIdentityCase",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def decide_case(
    case_id: Annotated[int, Path(gt=0)],
    body: Decision,
    request: Request,
    principal: Reviewer,
) -> IdentityCase:
    status = "approved" if body.decision == "approve" else "rejected"
    inst = principal.institution_id
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        updated = (
            await conn.execute(
                text(
                    "UPDATE identity_review_case SET status = :status, decided_at = now(),"
                    " decided_by = :user, decision_note = :note"
                    " WHERE case_id = :case_id AND status = 'open' RETURNING case_id"
                ),
                {
                    "status": status,
                    "user": uuid.UUID(principal.subject),
                    "note": body.note,
                    "case_id": case_id,
                },
            )
        ).first()
        if updated is None:
            exists = (
                await conn.execute(
                    text("SELECT 1 FROM identity_review_case WHERE case_id = :id"),
                    {"id": case_id},
                )
            ).first()
            if exists is None:
                raise Problem(404, "Identity case not found.")
            raise Problem(409, "This identity case has already been decided.")
        await _enqueue(conn, inst, "identity.case_decided", str(case_id), {"case_id": case_id})
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action=f"identity.case.{status}",
            outcome="success",
            target_type="identity_review_case",
            target_id=str(case_id),
        )
        row = (await conn.execute(text(_CASES + " WHERE c.case_id = :id"), {"id": case_id})).one()
    return _case(row)


_MERGES = """
    SELECT m.merge_id, m.case_id, m.system_from, m.system_to,
           s.party_key AS s_key, s.display_name AS s_name, s.status AS s_status,
           d.party_key AS d_key, d.display_name AS d_name, d.status AS d_status
    FROM party_merge m
    JOIN party s ON s.party_id = m.survivor_party_id
    JOIN party d ON d.party_id = m.merged_party_id
"""


@router.get(
    "/merges",
    response_model=list[Merge],
    operation_id="listMerges",
    responses=problem_responses(401, 403),
)
async def list_merges(request: Request, principal: Reviewer) -> list[Merge]:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (await conn.execute(text(_MERGES + " ORDER BY m.merge_id LIMIT 200"))).all()
    return [
        Merge(
            merge_id=r.merge_id,
            survivor=PartyRef(customer_id=r.s_key, display_name=r.s_name, status=r.s_status),
            merged=PartyRef(customer_id=r.d_key, display_name=r.d_name, status=r.d_status),
            case_id=r.case_id,
            merged_at=r.system_from,
            split_at=r.system_to,
        )
        for r in rows
    ]


@router.post(
    "/merges/{merge_id}/split",
    status_code=202,
    operation_id="splitMerge",
    responses=problem_responses(401, 403, 404, 409),
)
async def split(
    merge_id: Annotated[int, Path(gt=0)], request: Request, principal: Reviewer
) -> dict[str, str]:
    inst = principal.institution_id
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        row = (
            await conn.execute(
                text("SELECT system_to FROM party_merge WHERE merge_id = :id"), {"id": merge_id}
            )
        ).first()
        if row is None:
            raise Problem(404, "Merge not found.")
        if row.system_to is not None:
            raise Problem(409, "This merge has already been split.")
        await _enqueue(
            conn,
            inst,
            "identity.merge_split_requested",
            str(merge_id),
            {"merge_id": merge_id, "requested_by": principal.subject},
        )
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action="identity.merge.split_requested",
            outcome="success",
            target_type="party_merge",
            target_id=str(merge_id),
        )
    return {"status": "queued"}
