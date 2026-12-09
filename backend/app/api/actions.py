"""Action queue (Phase 4 S7, CORE-09, GOV-02, handbook §10 and §11).

A relationship manager takes on a follow-up from a next-best-action insight of the customer's
current decision snapshot. What the follow-up is, and whether it is service or sales, comes from
the insight (deterministic rules), never from the request. Service follow-ups enter the queue
open; sales follow-ups wait for a manager of the branch, who may not approve their own. "No
action" is recorded as a closed task, because doing nothing is a valid outcome.

Nothing here contacts a customer, moves money or changes a customer fact: a task records what a
person decided and did outside the system, with feedback on whether the insight helped.

Scope is today's (app.auth.scope) on every read and write, including the live-update stream.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.auth.scope import COMPLIANCE_PURPOSES, ScopedReader, resolve
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses

router = APIRouter(prefix="/api/v1/actions", tags=["actions"])
Proposer = Annotated[Principal, Depends(require("action:propose"))]
Approver = Annotated[Principal, Depends(require("action:approve"))]
ActionId = Annotated[int, Path(ge=1, le=2**62)]

Status = Literal["pending_approval", "open", "rejected", "done", "cancelled"]
Outcome = Literal[
    "completed", "customer_declined", "no_action_chosen", "not_reachable", "no_longer_relevant"
]
Channel = Literal["email", "phone", "sms", "app", "branch"]
STREAM_POLL_SECONDS = 2.0
STREAM_MAX_SECONDS = 55  # the browser reconnects, and the session is checked again


class ActionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    insight_id: int = Field(ge=1, le=2**62, description="A next-best-action insight")
    channel: Channel | None = Field(
        None, description="Sales follow-ups: one of the channels the customer consented to"
    )
    note: Annotated[str, Field(max_length=1000)] | None = None
    due_on: date | None = None


class ActionReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    note: Annotated[str, Field(max_length=500)] | None = None


class CloseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Outcome
    note: Annotated[str, Field(max_length=1000)] | None = None


class FeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    feedback: Literal["useful", "not_useful"]
    reason: (
        Literal["accurate", "already_known", "wrong_data", "not_relevant", "bad_timing", "other"]
        | None
    ) = None


class ActionOut(BaseModel):
    action_id: int
    customer_id: str
    customer_name: str
    insight_id: int
    action_kind: str
    purpose: Literal["service", "sales", "none"]
    title: str
    channel: str | None
    note: str | None
    due_on: date | None
    status: Status
    created_by: str
    created_by_name: str
    created_at: datetime
    assigned_to_name: str
    reviewed_by_name: str | None
    reviewed_at: datetime | None
    review_note: str | None
    outcome: str | None
    outcome_note: str | None
    closed_at: datetime | None
    feedback: str | None
    feedback_reason: str | None
    can_review: bool = Field(description="The caller may approve or reject it now")
    can_close: bool = Field(description="The caller may record its outcome now")


class ActionEvent(BaseModel):
    event_id: int
    event: str
    actor_name: str
    occurred_at: datetime
    details: dict[str, Any]


class ActionDetail(ActionOut):
    events: list[ActionEvent]


class ActionPage(BaseModel):
    items: list[ActionOut]
    total: int
    limit: int
    offset: int


_SELECT = """
    SELECT t.*, p.party_key, p.display_name AS customer_name,
           c.display_name AS created_by_name, a.display_name AS assigned_to_name,
           r.display_name AS reviewed_by_name
    FROM action_task t
    JOIN party p ON p.institution_id = t.institution_id AND p.party_id = t.party_id
    JOIN app_user c ON c.user_id = t.created_by
    JOIN app_user a ON a.user_id = t.assigned_to
    LEFT JOIN app_user r ON r.user_id = t.reviewed_by
"""


def _out(row: Any, principal: Principal) -> ActionOut:
    me = principal.subject
    pending = row.status == "pending_approval"
    can_review = pending and principal.can("action:approve") and str(row.created_by) != me
    is_manager = principal.can("action:approve")
    can_close = principal.can("action:propose") and (
        (row.status == "open" and (str(row.assigned_to) == me or is_manager))
        or (pending and (str(row.created_by) == me or is_manager))
    )
    return ActionOut(
        action_id=row.action_id,
        customer_id=row.party_key,
        customer_name=row.customer_name,
        insight_id=row.insight_id,
        action_kind=row.action_kind,
        purpose=row.purpose,
        title=row.title,
        channel=row.channel,
        note=row.note,
        due_on=row.due_on,
        status=row.status,
        created_by=str(row.created_by),
        created_by_name=row.created_by_name,
        created_at=row.created_at,
        assigned_to_name=row.assigned_to_name,
        reviewed_by_name=row.reviewed_by_name,
        reviewed_at=row.reviewed_at,
        review_note=row.review_note,
        outcome=row.outcome,
        outcome_note=row.outcome_note,
        closed_at=row.closed_at,
        feedback=row.feedback,
        feedback_reason=row.feedback_reason,
        can_review=can_review,
        can_close=can_close,
    )


async def _event(
    conn: Any, row: Any, principal: Principal, event: str, details: dict[str, Any]
) -> None:
    await conn.execute(
        text(
            "INSERT INTO action_event (institution_id, action_id, party_id, event, actor_id,"
            " details) VALUES (:inst, :action, :party, :event, :actor, CAST(:details AS jsonb))"
        ),
        {
            "inst": principal.institution_id,
            "action": row.action_id,
            "party": row.party_id,
            "event": event,
            "actor": principal.subject,
            "details": json.dumps(details),
        },
    )


async def _audit(conn: Any, principal: Principal, action: str, row: Any, **details: Any) -> None:
    await record(
        conn,
        institution_id=principal.institution_id,
        actor_type=principal.kind,
        actor_id=principal.subject,
        action=action,
        outcome="success",
        target_type="action",
        target_id=str(row.action_id),
        details={"customer": row.party_key, **details},
    )


async def _visible(
    conn: Any, principal: Principal, purpose: str | None, action_id: int, *, lock: bool = True
) -> Any:
    """The task if its customer is in today's scope, else 404 (no existence leak). Writers lock
    the task row so two reviewers cannot both act on it."""
    scope = await resolve(conn, principal, purpose)
    pred, params = scope.predicate("t.party_id")
    tail = " FOR UPDATE OF t" if lock else ""
    row = (
        await conn.execute(
            text(f"{_SELECT} WHERE t.action_id = :id AND {pred}{tail}"),
            {"id": action_id, **params},
        )
    ).first()
    if row is None:
        raise Problem(404, "Action not found.")
    return row


_INSIGHT_SQL = """
    SELECT i.insight_id, i.kind, i.code, i.payload, s.status AS snapshot_status, s.party_id,
           p.party_key
    FROM insight i
    JOIN decision_snapshot s ON s.institution_id = i.institution_id
                            AND s.snapshot_id = i.snapshot_id
    JOIN party p ON p.institution_id = s.institution_id AND p.party_id = s.party_id
    WHERE i.insight_id = :id AND {pred}
"""
_STREAM_SQL = """
    SELECT e.event_id, e.action_id, e.event, e.occurred_at, t.status, p.party_key
    FROM action_event e
    JOIN action_task t ON t.institution_id = e.institution_id AND t.action_id = e.action_id
    JOIN party p ON p.institution_id = e.institution_id AND p.party_id = e.party_id
    WHERE e.event_id > :cursor AND {pred}
    ORDER BY e.event_id LIMIT 100
"""


async def _action_insight(conn: Any, scope: Any, body: ActionIn) -> tuple[Any, dict[str, Any], str]:
    """The next-best-action insight behind a proposal, in scope and current; the purpose and
    permitted channels come from it (deterministic rules), never from the request."""
    pred, params = scope.predicate("s.party_id")
    ins = (
        await conn.execute(
            text(_INSIGHT_SQL.format(pred=pred)),
            {"id": body.insight_id, **params},
        )
    ).first()
    if ins is None:
        raise Problem(404, "Insight not found.")
    if ins.kind != "action":
        raise Problem(422, "Only a next-best-action insight can become a follow-up.")
    if ins.snapshot_status != "current":
        raise Problem(
            409, "This insight was superseded by a newer computation; reload the customer."
        )
    payload = dict(ins.payload)
    purpose = str(payload.get("purpose", "service"))
    channels = [str(c) for c in payload.get("channels") or []]
    if purpose == "sales" and (body.channel is None or body.channel not in channels):
        allowed = ", ".join(channels) or "none"
        raise Problem(
            422, f"A sales follow-up needs a channel the customer consented to ({allowed})."
        )
    return ins, payload, purpose


@router.get(
    "",
    response_model=ActionPage,
    operation_id="listActions",
    responses=problem_responses(401, 403, 422),
)
async def list_actions(
    request: Request,
    caller: ScopedReader,
    *,
    status: Annotated[list[Status] | None, Query()] = None,
    customer_id: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9._:-]{1,64}$")] = None,
    needs_my_review: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> ActionPage:
    principal = caller.principal
    if principal.kind != "user":
        raise Problem(403, "The action queue is for signed-in people only.")
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, caller.purpose)
        pred, scope_params = scope.predicate("t.party_id")
        params: dict[str, Any] = dict(scope_params)
        where = [pred]
        if status:
            where.append("t.status = ANY(:status)")
            params["status"] = list(status)
        if customer_id:
            where.append("p.party_key = :customer")
            params["customer"] = customer_id
        if needs_my_review:
            where.append("t.status = 'pending_approval' AND t.created_by <> CAST(:me AS uuid)")
            params["me"] = principal.subject
        sql = (
            f"SELECT q.*, count(*) OVER () AS total FROM ({_SELECT} WHERE {' AND '.join(where)}) q"  # noqa: S608 - fixed fragments
            " ORDER BY CASE q.status WHEN 'pending_approval' THEN 0 WHEN 'open' THEN 1 ELSE 2 END,"
            " q.due_on NULLS LAST, q.created_at DESC, q.action_id DESC"
            " LIMIT :limit OFFSET :offset"
        )
        rows = (await conn.execute(text(sql), {**params, "limit": limit, "offset": offset})).all()
        if scope.audited:
            await record(
                conn,
                institution_id=principal.institution_id,
                actor_type=principal.kind,
                actor_id=principal.subject,
                action="action.list",
                outcome="success",
                details={"purpose": scope.purpose, "customer": customer_id},
            )
    if needs_my_review and not principal.can("action:approve"):
        rows = []
    return ActionPage(
        items=[_out(r, principal) for r in rows],
        total=int(rows[0].total) if rows else 0,
        limit=limit,
        offset=offset,
    )


class TeamMember(BaseModel):
    user_name: str
    open: int
    overdue: int = Field(description="Open with a due date before today (UTC)")
    awaiting_approval: int = Field(description="Sales follow-ups they proposed, not yet reviewed")
    closed_in_window: int
    outcomes: dict[str, int] = Field(description="Closed in the window, by recorded outcome")
    useful: int = Field(description="Feedback on follow-ups created in the window")
    not_useful: int


class TeamSummary(BaseModel):
    window_days: int
    as_of: datetime
    members: list[TeamMember]
    outcomes: dict[str, int] = Field(description="Whole team, closed in the window")
    feedback_given: int
    useful: int
    note: str = Field(description="What these counts are and are not")


_TEAM_SQL = """
    SELECT a.user_id, a.display_name AS user_name,
           count(*) FILTER (WHERE t.status = 'open') AS open,
           count(*) FILTER (WHERE t.status = 'open' AND t.due_on < (now() AT TIME ZONE 'UTC')::date)
               AS overdue,
           count(*) FILTER (WHERE t.status = 'pending_approval') AS awaiting,
           count(*) FILTER (WHERE t.closed_at >= now() - make_interval(days => :days)
                            AND t.status IN ('done', 'cancelled')) AS closed,
           count(*) FILTER (WHERE t.feedback = 'useful'
                            AND t.created_at >= now() - make_interval(days => :days)) AS useful,
           count(*) FILTER (WHERE t.feedback = 'not_useful'
                            AND t.created_at >= now() - make_interval(days => :days)) AS not_useful
    FROM action_task t
    JOIN app_user a ON a.user_id = t.assigned_to
    WHERE {pred}
    GROUP BY a.user_id, a.display_name
    ORDER BY a.display_name, a.user_id
"""
_TEAM_OUTCOMES_SQL = """
    SELECT t.assigned_to AS user_id, t.outcome, count(*) AS n
    FROM action_task t
    JOIN app_user a ON a.user_id = t.assigned_to
    WHERE {pred} AND t.status IN ('done', 'cancelled')
      AND t.closed_at >= now() - make_interval(days => :days)
    GROUP BY t.assigned_to, t.outcome
"""


@router.get(
    "/team",
    response_model=TeamSummary,
    operation_id="getTeamSummary",
    responses=problem_responses(401, 403, 422),
)
async def team_summary(
    request: Request,
    principal: Approver,
    window_days: Annotated[int, Query(ge=1, le=365)] = 90,
) -> TeamSummary:
    """Branch workload and recorded outcomes for a manager, over today's branch scope. Counts
    of what people recorded; not a measure of performance or of customer benefit."""
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, None)
        pred, params = scope.predicate("t.party_id")
        q = {**params, "days": window_days}
        rows = (await conn.execute(text(_TEAM_SQL.format(pred=pred)), q)).all()
        outcome_rows = (await conn.execute(text(_TEAM_OUTCOMES_SQL.format(pred=pred)), q)).all()
        now = (await conn.execute(text("SELECT now()"))).scalar_one()
    by_user: dict[Any, dict[str, int]] = {}
    team: dict[str, int] = {}
    for r in outcome_rows:
        by_user.setdefault(r.user_id, {})[r.outcome] = int(r.n)
        team[r.outcome] = team.get(r.outcome, 0) + int(r.n)
    members = [
        TeamMember(
            user_name=r.user_name,
            open=int(r.open),
            overdue=int(r.overdue),
            awaiting_approval=int(r.awaiting),
            closed_in_window=int(r.closed),
            outcomes=by_user.get(r.user_id, {}),
            useful=int(r.useful),
            not_useful=int(r.not_useful),
        )
        for r in rows
    ]
    useful = sum(m.useful for m in members)
    return TeamSummary(
        window_days=window_days,
        as_of=now,
        members=members,
        outcomes=team,
        feedback_given=useful + sum(m.not_useful for m in members),
        useful=useful,
        note=(
            "Counts of follow-ups people recorded for customers of your branch today. They do"
            " not measure performance, customer benefit or whether an insight caused an outcome."
        ),
    )


@router.post(
    "",
    response_model=ActionOut,
    status_code=201,
    operation_id="proposeAction",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def propose_action(
    body: ActionIn,
    request: Request,
    principal: Proposer,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            pattern=r"^[A-Za-z0-9._:-]{8,100}$",
            description="Client-chosen key; repeating it with the same body returns the same task",
        ),
    ],
) -> ActionOut:
    digest = hashlib.sha256(
        json.dumps(body.model_dump(mode="json"), sort_keys=True).encode()
    ).hexdigest()
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await resolve(conn, principal, None)
        existing = (
            await conn.execute(
                text(
                    f"{_SELECT} WHERE t.created_by = CAST(:me AS uuid) AND t.idempotency_key = :k"
                ),
                {"me": principal.subject, "k": idempotency_key},
            )
        ).first()
        if existing is not None:
            if existing.request_hash != digest:
                raise Problem(409, "This idempotency key was already used for another request.")
            return _out(existing, principal)

        ins, payload, purpose = await _action_insight(conn, scope, body)
        dup = (
            await conn.execute(
                text(
                    "SELECT action_id FROM action_task WHERE party_id = :party"
                    " AND action_kind = :kind AND title = :title"
                    " AND status IN ('pending_approval', 'open')"
                ),
                {"party": ins.party_id, "kind": ins.code, "title": payload.get("title", ins.code)},
            )
        ).first()
        if dup is not None:
            raise Problem(409, f"This follow-up is already in the queue (action {dup.action_id}).")

        if ins.code == "no_action":
            status, outcome = "done", "no_action_chosen"
        elif purpose == "sales":
            status, outcome = "pending_approval", None
        else:
            status, outcome = "open", None
        created = (
            await conn.execute(
                text(
                    "INSERT INTO action_task (institution_id, party_id, insight_id, action_kind,"
                    " purpose, title, channel, note, due_on, status, created_by, assigned_to,"
                    " idempotency_key, request_hash, outcome, closed_at, closed_by)"
                    " VALUES (:inst, :party, :insight, :kind, :purpose, :title, :channel, :note,"
                    " :due, :status, :me, :me, :key, :hash, :outcome,"
                    " CASE WHEN :closed THEN now() END,"
                    " CASE WHEN :closed THEN CAST(:me AS uuid) END)"
                    " ON CONFLICT (institution_id, created_by, idempotency_key) DO NOTHING"
                    " RETURNING action_id"
                ),
                {
                    "inst": principal.institution_id,
                    "party": ins.party_id,
                    "insight": ins.insight_id,
                    "kind": ins.code,
                    "purpose": purpose,
                    "title": str(payload.get("title", ins.code))[:200],
                    "channel": body.channel,
                    "note": body.note,
                    "due": body.due_on,
                    "status": status,
                    "me": principal.subject,
                    "key": idempotency_key,
                    "hash": digest,
                    "outcome": outcome,
                    "closed": outcome is not None,
                },
            )
        ).first()
        if created is None:  # a concurrent request with the same key won
            raise Problem(409, "A request with this idempotency key is in progress; retry.")
        row = (
            await conn.execute(text(f"{_SELECT} WHERE t.action_id = :id"), {"id": created[0]})
        ).one()
        await _event(conn, row, principal, "created", {"status": status})
        if outcome is not None:
            await _event(conn, row, principal, "closed", {"outcome": outcome})
        await _audit(conn, principal, "action.propose", row, purpose=purpose, status=status)
    return _out(row, principal)


@router.get(
    "/stream",
    operation_id="streamActions",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}, **problem_responses(401, 403, 422)},
)
async def stream_actions(
    request: Request,
    caller: ScopedReader,
    *,
    after: Annotated[int | None, Query(ge=0, le=2**62)] = None,
    max_seconds: Annotated[int, Query(ge=1, le=STREAM_MAX_SECONDS)] = STREAM_MAX_SECONDS,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    purpose: Annotated[str | None, Query(description="Compliance purpose (EventSource)")] = None,
) -> StreamingResponse:
    """Server-sent events for the action queue: one event per task change the caller may see.
    Scope is resolved again on every poll, so a reassignment takes effect at once; the stream
    ends after `max_seconds` and the browser reconnects with its session checked again."""
    principal = caller.principal
    if principal.kind != "user":
        raise Problem(403, "The action queue and its live stream are for signed-in people only.")
    stated = caller.purpose or (purpose if purpose in COMPLIANCE_PURPOSES else None)
    engine = request.app.state.pg_engine
    async with tenant_transaction(engine, principal.institution_id) as conn:
        await resolve(conn, principal, stated)  # 403 now rather than inside the stream
        if after is None and last_event_id and last_event_id.isdigit():
            after = int(last_event_id)
        if after is None:
            after = int(
                (
                    await conn.execute(text("SELECT coalesce(max(event_id), 0) FROM action_event"))
                ).scalar_one()
            )

    async def events() -> AsyncIterator[str]:
        cursor = after or 0
        deadline = time.monotonic() + max_seconds
        yield "retry: 3000\n\n"
        while time.monotonic() < deadline:
            async with tenant_transaction(engine, principal.institution_id) as conn:
                scope = await resolve(conn, principal, stated)
                pred, params = scope.predicate("e.party_id")
                rows = (
                    await conn.execute(
                        text(_STREAM_SQL.format(pred=pred)),
                        {"cursor": cursor, **params},
                    )
                ).all()
                top = (
                    await conn.execute(text("SELECT coalesce(max(event_id), 0) FROM action_event"))
                ).scalar_one()
            for r in rows:
                data = {
                    "action_id": r.action_id,
                    "event": r.event,
                    "status": r.status,
                    "customer_id": r.party_key,
                    "occurred_at": r.occurred_at.isoformat(),
                }
                yield f"id: {r.event_id}\nevent: action\ndata: {json.dumps(data)}\n\n"
            # Skip past events outside scope too, so they are never re-read.
            cursor = max([cursor, *(r.event_id for r in rows)]) if len(rows) == 100 else top
            if await request.is_disconnected():
                return
            await asyncio.sleep(min(STREAM_POLL_SECONDS, max(0.0, deadline - time.monotonic())))
        yield ": stream window over; reconnect\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/{action_id}",
    response_model=ActionDetail,
    operation_id="getAction",
    responses=problem_responses(401, 403, 404, 422),
)
async def get_action(action_id: ActionId, request: Request, caller: ScopedReader) -> ActionDetail:
    principal = caller.principal
    if principal.kind != "user":
        raise Problem(403, "The action queue is for signed-in people only.")
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        row = await _visible(conn, principal, caller.purpose, action_id, lock=False)
        if (await resolve(conn, principal, caller.purpose)).audited:
            await _audit(conn, principal, "action.read", row, purpose=caller.purpose)
        events = (
            await conn.execute(
                text(
                    "SELECT e.event_id, e.event, u.display_name AS actor_name, e.occurred_at,"
                    " e.details FROM action_event e JOIN app_user u ON u.user_id = e.actor_id"
                    " WHERE e.action_id = :id ORDER BY e.event_id"
                ),
                {"id": action_id},
            )
        ).all()
    return ActionDetail(
        **_out(row, principal).model_dump(),
        events=[
            ActionEvent(
                event_id=e.event_id,
                event=e.event,
                actor_name=e.actor_name,
                occurred_at=e.occurred_at,
                details=dict(e.details),
            )
            for e in events
        ],
    )


@router.post(
    "/{action_id}/review",
    response_model=ActionOut,
    operation_id="reviewAction",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def review_action(
    action_id: ActionId, body: ActionReviewIn, request: Request, principal: Approver
) -> ActionOut:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        row = await _visible(conn, principal, None, action_id)
        if str(row.created_by) == principal.subject:
            raise Problem(403, "You cannot review a follow-up you proposed.")
        if row.status != "pending_approval":
            raise Problem(409, f"This follow-up is {row.status.replace('_', ' ')}, not pending.")
        status = "open" if body.decision == "approve" else "rejected"
        await conn.execute(
            text(
                "UPDATE action_task SET status = :status, reviewed_by = :me,"
                " reviewed_at = now(), review_note = :note, updated_at = now()"
                " WHERE action_id = :id AND status = 'pending_approval'"
            ),
            {"status": status, "me": principal.subject, "note": body.note, "id": action_id},
        )
        await _event(
            conn,
            row,
            principal,
            "approved" if status == "open" else "rejected",
            {"note": body.note},
        )
        await _audit(conn, principal, f"action.{body.decision}", row)
        row = await _visible(conn, principal, None, action_id)
    return _out(row, principal)


@router.post(
    "/{action_id}/close",
    response_model=ActionOut,
    operation_id="closeAction",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def close_action(
    action_id: ActionId, body: CloseIn, request: Request, principal: Proposer
) -> ActionOut:
    """Record what happened. A pending sales follow-up can only be withdrawn."""
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        row = await _visible(conn, principal, None, action_id)
        if not _out(row, principal).can_close:
            if row.status not in ("open", "pending_approval"):
                raise Problem(409, f"This follow-up is already {row.status.replace('_', ' ')}.")
            raise Problem(403, "Only the assigned RM or a branch manager can close this.")
        if row.status == "pending_approval" and body.outcome != "no_longer_relevant":
            raise Problem(409, "A follow-up awaiting approval can only be withdrawn.")
        status = "cancelled" if body.outcome == "no_longer_relevant" else "done"
        await conn.execute(
            text(
                "UPDATE action_task SET status = :status, outcome = :outcome,"
                " outcome_note = :note, closed_at = now(), closed_by = :me, updated_at = now()"
                " WHERE action_id = :id AND status IN ('open', 'pending_approval')"
            ),
            {
                "status": status,
                "outcome": body.outcome,
                "note": body.note,
                "me": principal.subject,
                "id": action_id,
            },
        )
        await _event(conn, row, principal, "closed", {"outcome": body.outcome})
        await _audit(conn, principal, "action.close", row, outcome=body.outcome)
        row = await _visible(conn, principal, None, action_id)
    return _out(row, principal)


@router.post(
    "/{action_id}/feedback",
    response_model=ActionOut,
    operation_id="actionFeedback",
    responses=problem_responses(400, 401, 403, 404, 422),
)
async def action_feedback(
    action_id: ActionId, body: FeedbackIn, request: Request, principal: Proposer
) -> ActionOut:
    """Was the insight behind this follow-up useful? Feeds rule review, not any model."""
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        row = await _visible(conn, principal, None, action_id)
        await conn.execute(
            text(
                "UPDATE action_task SET feedback = :f, feedback_reason = :r, updated_at = now()"
                " WHERE action_id = :id"
            ),
            {"f": body.feedback, "r": body.reason, "id": action_id},
        )
        await _event(
            conn, row, principal, "feedback", {"feedback": body.feedback, "reason": body.reason}
        )
        row = await _visible(conn, principal, None, action_id)
    return _out(row, principal)
