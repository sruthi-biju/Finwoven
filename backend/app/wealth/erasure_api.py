"""Erasure of a customer's optional wealth data on request (Phase 6 S5, GOV-02, plan choice H3).

- Asking: the customer's RM or manager (`wealth:write`, in scope) or compliance (with a stated
  purpose). One open request per customer. Advisers, admins and machine clients cannot ask.
- Deciding: a compliance user (`privacy:erase`) who did not ask (four eyes, also checked by the
  database). Approval runs `erase_wealth_data` in the same transaction: it deletes the fact-find,
  goals, questionnaire answers, readiness results, interests, scenarios, education records,
  choices, plans, reviews and outcomes, then a party.changed event re-projects the customer so
  goal and plan nodes leave the graph. Rejection needs a note.
- Kept: core banking records, decision snapshots, audit events and the request with its counts.
  Backups taken before the erasure still hold the data until they age out (runbook s17).
- Every step is audited; the audit records ids and counts, never the erased values.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.auth.scope import ScopedReader, require_party
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses
from app.wealth import store
from app.wealth.api import CustomerId, _scope, wealth_enabled

router = APIRouter(prefix="/api/v1", tags=["wealth"], dependencies=[Depends(wealth_enabled)])
Eraser = Annotated[Principal, Depends(require("privacy:erase"))]


class ErasureRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class ErasureDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    note: Annotated[str, Field(max_length=500)] | None = None


class ErasureRequestOut(BaseModel):
    request_id: int
    customer_id: str
    scope: Literal["wealth"]
    reason: str
    status: Literal["requested", "rejected", "executed"]
    requested_by: str
    requested_at: datetime
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    erased: dict[str, int] | None = Field(description="Rows deleted per table, once executed")


_SELECT = """
    SELECT e.request_id, p.party_key AS customer_id, e.scope, e.reason, e.status,
           r.display_name AS requested_by, e.requested_at, d.display_name AS decided_by,
           e.decided_at, e.decision_note, e.erased
    FROM erasure_request e
    JOIN party p ON p.institution_id = e.institution_id AND p.party_id = e.party_id
    JOIN app_user r ON r.user_id = e.requested_by
    LEFT JOIN app_user d ON d.user_id = e.decided_by
"""


def _out(row: Any) -> ErasureRequestOut:
    return ErasureRequestOut.model_validate(dict(row._mapping))


def _may_ask(principal: Principal) -> None:
    if not (principal.can("wealth:write") or principal.can("privacy:erase")):
        raise Problem(403, "Only the customer's RM or manager, or compliance, can ask for this.")


@router.post(
    "/customers/{customer_id}/wealth/erasure-requests",
    response_model=ErasureRequestOut,
    status_code=201,
    operation_id="requestWealthErasure",
    responses=problem_responses(401, 403, 404, 409, 422),
)
async def request_erasure(
    customer_id: CustomerId, body: ErasureRequestIn, request: Request, caller: ScopedReader
) -> ErasureRequestOut:
    """Ask for the customer's optional wealth data to be erased. Nothing is deleted until a
    compliance user who did not ask approves."""
    principal = caller.principal
    _may_ask(principal)
    inst = principal.institution_id
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        try:
            async with conn.begin_nested():
                row = (
                    await conn.execute(
                        text(
                            "INSERT INTO erasure_request (institution_id, party_id, reason,"
                            " requested_by) VALUES (:inst, :party, :reason, :user)"
                            " RETURNING request_id"
                        ),
                        {
                            "inst": inst,
                            "party": party,
                            "reason": body.reason,
                            "user": uuid.UUID(principal.subject),
                        },
                    )
                ).one()
        except IntegrityError as exc:
            raise Problem(409, "This customer already has an open erasure request.") from exc
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action="wealth.erasure.requested",
            outcome="success",
            target_type="customer",
            target_id=customer_id,
            details={"request_id": row.request_id, "purpose": scope.purpose},
        )
        out = (
            await conn.execute(text(_SELECT + " WHERE e.request_id = :id"), {"id": row.request_id})
        ).one()
    return _out(out)


@router.get(
    "/customers/{customer_id}/wealth/erasure-requests",
    response_model=list[ErasureRequestOut],
    operation_id="listCustomerWealthErasures",
    responses=problem_responses(401, 403, 404, 422),
)
async def list_customer_erasures(
    customer_id: CustomerId, request: Request, caller: ScopedReader
) -> list[ErasureRequestOut]:
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        rows = (
            await conn.execute(
                text(_SELECT + " WHERE e.party_id = :party ORDER BY e.requested_at DESC"),
                {"party": party},
            )
        ).all()
    return [_out(r) for r in rows]


@router.get(
    "/wealth/erasure-requests",
    response_model=list[ErasureRequestOut],
    operation_id="listWealthErasureQueue",
    responses=problem_responses(401, 403, 404, 422),
)
async def erasure_queue(
    request: Request,
    principal: Eraser,
    status: Annotated[Literal["requested", "rejected", "executed"], Query()] = "requested",
) -> list[ErasureRequestOut]:
    """Compliance's queue: open requests oldest first, or decided ones newest first."""
    order = "e.requested_at ASC" if status == "requested" else "e.decided_at DESC"
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (
            await conn.execute(
                text(_SELECT + f" WHERE e.status = :status ORDER BY {order} LIMIT 200"),
                {"status": status},
            )
        ).all()
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type="user",
            actor_id=principal.subject,
            action="wealth.erasure.queue_read",
            outcome="success",
            target_type="erasure_request",
            target_id=status,
            details={"rows": len(rows)},
        )
    return [_out(r) for r in rows]


@router.post(
    "/wealth/erasure-requests/{request_id}/decision",
    response_model=ErasureRequestOut,
    operation_id="decideWealthErasure",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def decide_erasure(
    request_id: Annotated[int, Path(gt=0, le=2**62)],
    body: ErasureDecisionIn,
    request: Request,
    principal: Eraser,
) -> ErasureRequestOut:
    """Approve (erase now) or reject (with a note). Never the person who asked."""
    if body.decision == "reject" and not (body.note and body.note.strip()):
        raise Problem(400, "A rejection needs a note.")
    inst = principal.institution_id
    user = uuid.UUID(principal.subject)
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT e.party_id, e.requested_by, e.status, p.party_key"
                    " FROM erasure_request e JOIN party p ON p.institution_id = e.institution_id"
                    " AND p.party_id = e.party_id WHERE e.request_id = :id FOR UPDATE OF e"
                ),
                {"id": request_id},
            )
        ).first()
        if row is None:
            raise Problem(404, "Erasure request not found.")
        if row.status != "requested":
            raise Problem(409, "This request has already been decided.")
        if row.requested_by == user:
            raise Problem(403, "Another compliance user must decide on your own request.")
        counts: dict[str, int] | None = None
        if body.decision == "approve":
            try:
                result = (
                    await conn.execute(
                        text("SELECT erase_wealth_data(:id, :user, :note) AS counts"),
                        {"id": request_id, "user": user, "note": body.note},
                    )
                ).one()
            except DBAPIError as exc:  # the database refused (four eyes or role)
                raise Problem(403, "The database refused this erasure.") from exc
            counts = dict(result.counts)
            await store.reproject(conn, inst, str(row.party_id))
        else:
            await conn.execute(
                text(
                    "UPDATE erasure_request SET status = 'rejected', decided_by = :user,"
                    " decided_at = clock_timestamp(), decision_note = :note"
                    " WHERE request_id = :id"
                ),
                {"id": request_id, "user": user, "note": body.note},
            )
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action="wealth.erasure.executed" if counts is not None else "wealth.erasure.rejected",
            outcome="success",
            target_type="customer",
            target_id=row.party_key,
            details={"request_id": request_id, **({"erased": counts} if counts else {})},
        )
        out = (
            await conn.execute(text(_SELECT + " WHERE e.request_id = :id"), {"id": request_id})
        ).one()
    return _out(out)
