"""Wealth 5D API (WEALTH-05, handbook §18.7-18.8): neutral education, pre/post knowledge
checks, documented choices, opt-out and awareness metrics. Behind FINWOVEN_FEATURE_WEALTH.

- RMs record what happened in a conversation (`wealth:write`, idempotent, audited). Sessions
  and checks need wealth consent and are refused while the customer has opted out of
  education; a choice (including no action) can always be recorded once consent exists, and
  the opt-out itself never needs consent.
- Checks are scored by the server; the answer key is never returned.
- The awareness report aggregates over the caller's own customer scope with small-cell
  suppression and says plainly that it shows associations, not effects.
"""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.customers import resolve_point
from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.auth.scope import ScopedReader, require_party
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses
from app.core.temporal import as_of
from app.education import content as ed
from app.education import metrics as m
from app.wealth import store
from app.wealth.api import (
    WRITE_RESPONSES,
    CustomerId,
    IdemKey,
    WriteOut,
    Writer,
    _audit_read,
    _no_machines,
    _scope,
    _write,
    wealth_enabled,
)

router = APIRouter(prefix="/api/v1", tags=["wealth"], dependencies=[Depends(wealth_enabled)])
ContentReader = Annotated[Principal, Depends(require("rules:read"))]
ContentWriter = Annotated[Principal, Depends(require("rules:write"))]
ContentApprover = Annotated[Principal, Depends(require("rules:approve"))]
Topic = Literal[
    "inflation", "compounding", "diversification", "volatility", "liquidity", "fees", "loss"
]
Short = Annotated[str, Field(max_length=300)] | None
MIN_CELL = 5
NOTE = (
    "Neutral education recorded by the RM. Knowledge checks are illustrative and not validated;"
    " a skipped question is unanswered, not wrong. No action is a valid choice."
)

# ---------------------------------------------------------------- models


class ContentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    what: Annotated[str, Field(min_length=1, max_length=600)]
    why: Annotated[str, Field(min_length=1, max_length=600)]
    upside: Annotated[str, Field(min_length=1, max_length=600)]
    downside: Annotated[str, Field(min_length=1, max_length=600)]
    uncertainty: Annotated[str, Field(min_length=1, max_length=600)]


class ContentOut(BaseModel):
    content_id: int
    topic: str
    version: int
    language: str
    title: str
    body: ContentBody
    label: str
    status: str
    approval_basis: str | None
    approved_at: Any | None
    created_at: Any


class ContentDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: Topic
    title: Annotated[str, Field(min_length=1, max_length=120)]
    body: ContentBody
    label: Annotated[str, Field(min_length=1, max_length=200)]


class ApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[str, Field(max_length=500)] | None = None


class QuestionOut(BaseModel):
    text: str
    options: dict[str, str]


class FormOut(BaseModel):
    form_id: int
    version: int
    variant: str
    status: str
    label: str
    questions: dict[str, QuestionOut]


class SessionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content_ids: Annotated[
        list[Annotated[int, Field(gt=0, le=2**62)]], Field(min_length=1, max_length=7)
    ]
    note: Short = None


class AttemptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    form_id: Annotated[int, Field(gt=0, le=2**62)]
    phase: Literal["pre", "post"]
    answers: dict[
        Annotated[str, Field(max_length=32)], Annotated[str, Field(max_length=32)] | None
    ] = Field(max_length=20)


class ChoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Literal["no_action", "keep_saving", "defer", "decline", "discuss_with_adviser"]
    goal_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")] | None = None
    voluntary_confirmed: bool
    note: Short = None


class PreferenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["opted_out", "opted_in"]


class SessionOut(BaseModel):
    session_id: int
    topics: list[str]
    note: str | None
    source: str
    recorded_at: Any


class AttemptOut(BaseModel):
    attempt_id: int
    form_id: int
    variant: str
    phase: str
    total: int
    answered: int
    correct: int
    score_bps: int | None = Field(description="100 x correct / answered in bps; null if none")
    complete: bool
    source: str
    recorded_at: Any


class ChoiceOut(BaseModel):
    choice_id: int
    choice: str
    goal_key: str | None
    voluntary_confirmed: bool
    note: str | None
    source: str
    recorded_at: Any


class EducationOut(BaseModel):
    customer_id: str
    consent_granted: bool
    opted_out: bool
    offered: list[ContentOut]
    forms: list[FormOut]
    sessions: list[SessionOut]
    attempts: list[AttemptOut]
    choices: list[ChoiceOut]
    gain_points: str | None = Field(
        description="Latest post minus the latest earlier pre, in points of 100; null if unpaired"
    )
    note: str


class KnowledgeOut(BaseModel):
    """Null means suppressed (fewer customers than min_cell) or not computable, never zero."""

    paired_n: int | None
    paired_unscored: int | None
    paired_incomplete: int | None
    pre_only: int | None
    post_only: int | None
    mean_pre_points: str | None
    mean_post_points: str | None
    mean_gain_points: str | None


class InformedOut(BaseModel):
    denominator: int | None
    numerator: int | None
    rate_bps: int | None
    choice_mix: dict[str, int | None]


class PlanOutcomesOut(BaseModel):
    plans: int | None
    draft: int | None
    submitted: int | None
    approved: int | None
    rejected: int | None
    withdrawn: int | None
    approval_rate_bps: int | None = Field(description="Approved among plans an adviser decided")
    with_outcome: int | None
    accepted: int | None
    declined: int | None
    no_action: int | None
    cancelled: int | None
    complaint: int | None
    approved_uptake_bps: int | None = Field(
        description="Approved plans the customer accepted (not proof of suitability)"
    )
    complaint_rate_bps: int | None


class AwarenessOut(BaseModel):
    scope: str
    customers: int
    participants: int
    opted_out: int | None
    min_cell: int
    knowledge: KnowledgeOut
    interest_transitions: dict[str, int | None]
    informed_choice: InformedOut
    plans: PlanOutcomesOut
    disclaimer: str


# ---------------------------------------------------------------- helpers

_CONTENT = """
    SELECT content_id, topic, version, language, title, body, label, status, approval_basis,
           approved_at, created_at
    FROM education_content
"""


def _content(r: Any) -> ContentOut:
    return ContentOut.model_validate(dict(r._mapping))


async def _approved_content(conn: AsyncConnection) -> list[ContentOut]:
    rows = (await conn.execute(text(_CONTENT + " WHERE status = 'approved' ORDER BY topic"))).all()
    return [_content(r) for r in rows]


async def _forms(conn: AsyncConnection) -> list[FormOut]:
    rows = (
        await conn.execute(
            text(
                "SELECT form_id, version, variant, status, definition FROM knowledge_form"
                " WHERE status <> 'retired' ORDER BY version DESC, variant"
            )
        )
    ).all()
    out = []
    for r in rows:
        pub = ed.public_form(r.definition)
        out.append(
            FormOut(
                form_id=r.form_id,
                version=r.version,
                variant=r.variant,
                status=r.status,
                label=pub["label"],
                questions={k: QuestionOut.model_validate(q) for k, q in pub["questions"].items()},
            )
        )
    return out


async def _opted_out(conn: AsyncConnection, party: str) -> bool:
    row = (
        await conn.execute(
            text(
                "SELECT status FROM education_preference WHERE party_id = :p"
                " ORDER BY recorded_at DESC, preference_id DESC LIMIT 1"
            ),
            {"p": party},
        )
    ).first()
    return row is not None and row.status == "opted_out"


async def _consented(conn: AsyncConnection, party: str) -> bool:
    now = resolve_point(None, None)
    consent = await store.load_consent(conn, party, now)
    return (
        consent is not None
        and consent["status"] == "granted"
        and (consent["expires_on"] is None or consent["expires_on"] > now.valid_at)
    )


async def _require_consent(conn: AsyncConnection, party: str, what: str) -> None:
    if not await _consented(conn, party):
        raise Problem(409, f"Record the customer's wealth consent before {what}.")


async def _require_not_opted_out(conn: AsyncConnection, party: str) -> None:
    if await _opted_out(conn, party):
        raise Problem(409, "The customer has opted out of education; record an opt-in first.")


def _attempt(r: Any) -> AttemptOut:
    return AttemptOut(
        attempt_id=r.attempt_id,
        form_id=r.form_id,
        variant=r.variant,
        phase=r.phase,
        total=r.total,
        answered=r.answered,
        correct=r.correct,
        score_bps=m.score_bps(r.correct, r.answered),
        complete=r.answered == r.total,
        source=r.source,
        recorded_at=r.recorded_at,
    )


# ---------------------------------------------------------------- customer education


@router.get(
    "/customers/{customer_id}/wealth/education",
    response_model=EducationOut,
    operation_id="getEducation",
    responses=problem_responses(401, 403, 404, 422),
)
async def get_education(
    customer_id: CustomerId, request: Request, caller: ScopedReader
) -> EducationOut:
    principal = caller.principal
    _no_machines(principal)
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        consent = await _consented(conn, party)
        opted_out = await _opted_out(conn, party)
        approved = await _approved_content(conn)
        topic_of = {
            r.content_id: r.topic
            for r in (
                await conn.execute(text("SELECT content_id, topic FROM education_content"))
            ).all()
        }
        sessions = (
            await conn.execute(
                text(
                    "SELECT session_id, content_ids, note, source, recorded_at"
                    " FROM education_session WHERE party_id = :p ORDER BY recorded_at DESC"
                    " LIMIT 100"
                ),
                {"p": party},
            )
        ).all()
        attempts = (
            await conn.execute(
                text(
                    "SELECT a.attempt_id, a.form_id, f.variant, a.phase, a.total, a.answered,"
                    " a.correct, a.source, a.recorded_at FROM knowledge_attempt a"
                    " JOIN knowledge_form f USING (institution_id, form_id)"
                    " WHERE a.party_id = :p ORDER BY a.recorded_at DESC LIMIT 100"
                ),
                {"p": party},
            )
        ).all()
        choices = (
            await conn.execute(
                text(
                    "SELECT choice_id, choice, goal_key, voluntary_confirmed, note, source,"
                    " recorded_at FROM wealth_choice WHERE party_id = :p"
                    " ORDER BY recorded_at DESC LIMIT 100"
                ),
                {"p": party},
            )
        ).all()
        forms = await _forms(conn)
        await _audit_read(conn, scope, customer_id, "wealth_education", resolve_point(None, None))
    paired, _, _ = m.pairs(
        [m.Attempt(party, a.phase, a.total, a.answered, a.correct, a.recorded_at) for a in attempts]
    )
    gain = None
    if party in paired:
        pre, post = paired[party]
        a, b = m.score_bps(pre.correct, pre.answered), m.score_bps(post.correct, post.answered)
        if a is not None and b is not None:
            gain = m.points(b - a)
    return EducationOut(
        customer_id=customer_id,
        consent_granted=consent,
        opted_out=opted_out,
        offered=[] if opted_out or not consent else approved,
        forms=forms,
        sessions=[
            SessionOut(
                session_id=s.session_id,
                topics=[topic_of.get(c, "unknown") for c in s.content_ids],
                note=s.note,
                source=s.source,
                recorded_at=s.recorded_at,
            )
            for s in sessions
        ],
        attempts=[_attempt(a) for a in attempts],
        choices=[ChoiceOut.model_validate(dict(c._mapping)) for c in choices],
        gain_points=gain,
        note=NOTE,
    )


@router.post(
    "/customers/{customer_id}/wealth/education/sessions",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordEducationSession",
    responses=WRITE_RESPONSES,
)
async def record_session(
    customer_id: CustomerId, body: SessionIn, request: Request, principal: Writer, key: IdemKey
) -> WriteOut:
    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        await _require_consent(conn, party, "education")
        await _require_not_opted_out(conn, party)
        ids = sorted(set(body.content_ids))
        found = (
            await conn.execute(
                text(
                    "SELECT count(*) AS n FROM education_content"
                    " WHERE content_id = ANY(:ids) AND status = 'approved'"
                ),
                {"ids": ids},
            )
        ).one()
        if found.n != len(ids):
            raise Problem(400, "Only approved content can be covered in a session.")
        row = (
            await conn.execute(
                text(
                    "INSERT INTO education_session (institution_id, party_id, content_ids, note,"
                    " source, recorded_by) VALUES (:inst, :p, :ids, :note, 'rm_entry',"
                    " CAST(:me AS uuid)) RETURNING session_id"
                ),
                {
                    "inst": principal.institution_id,
                    "p": party,
                    "ids": ids,
                    "note": body.note,
                    "me": principal.subject,
                },
            )
        ).one()
        return WriteOut(
            kind="education_session",
            version_id=row.session_id,
            replaced=[],
            trimmed=0,
            replayed=False,
        )

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="education_session",
        body=body,
        action=action,
    )


@router.post(
    "/customers/{customer_id}/wealth/education/attempts",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordKnowledgeAttempt",
    responses=WRITE_RESPONSES,
)
async def record_attempt(
    customer_id: CustomerId, body: AttemptIn, request: Request, principal: Writer, key: IdemKey
) -> WriteOut:
    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        await _require_consent(conn, party, "a knowledge check")
        await _require_not_opted_out(conn, party)
        form = (
            await conn.execute(
                text(
                    "SELECT definition FROM knowledge_form WHERE form_id = :id"
                    " AND status <> 'retired'"
                ),
                {"id": body.form_id},
            )
        ).first()
        if form is None:
            raise Problem(400, "Unknown knowledge form.")
        answers = {k: v for k, v in body.answers.items() if v is not None}
        problems = ed.validate_answers(form.definition, answers)
        if problems:
            raise Problem(400, "Answers do not match the form: " + "; ".join(problems[:5]))
        total, answered, correct = ed.score(form.definition, answers)
        row = (
            await conn.execute(
                text(
                    "INSERT INTO knowledge_attempt (institution_id, party_id, form_id, phase,"
                    " answers, total, answered, correct, source, recorded_by) VALUES (:inst, :p,"
                    " :form, :phase, CAST(:answers AS jsonb), :total, :answered, :correct,"
                    " 'rm_entry', CAST(:me AS uuid)) RETURNING attempt_id"
                ),
                {
                    "inst": principal.institution_id,
                    "p": party,
                    "form": body.form_id,
                    "phase": body.phase,
                    "answers": json.dumps(answers, sort_keys=True),
                    "total": total,
                    "answered": answered,
                    "correct": correct,
                    "me": principal.subject,
                },
            )
        ).one()
        return WriteOut(
            kind="knowledge_attempt",
            version_id=row.attempt_id,
            replaced=[],
            trimmed=0,
            replayed=False,
        )

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="knowledge_attempt",
        body=body,
        action=action,
    )


@router.post(
    "/customers/{customer_id}/wealth/choices",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordWealthChoice",
    responses=WRITE_RESPONSES,
)
async def record_choice(
    customer_id: CustomerId, body: ChoiceIn, request: Request, principal: Writer, key: IdemKey
) -> WriteOut:
    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        await _require_consent(conn, party, "their choice")
        if not body.voluntary_confirmed:
            raise Problem(
                400, "Record a choice only when the customer confirms it is their own decision."
            )
        if body.goal_key is not None:
            goals = await store.load_goals(conn, party, resolve_point(None, None))
            if body.goal_key not in {g["goal_key"] for g in goals}:
                raise Problem(400, "Unknown goal.")
        row = (
            await conn.execute(
                text(
                    "INSERT INTO wealth_choice (institution_id, party_id, goal_key, choice,"
                    " voluntary_confirmed, note, source, recorded_by) VALUES (:inst, :p, :goal,"
                    " :choice, :vol, :note, 'rm_entry', CAST(:me AS uuid)) RETURNING choice_id"
                ),
                {
                    "inst": principal.institution_id,
                    "p": party,
                    "goal": body.goal_key,
                    "choice": body.choice,
                    "vol": body.voluntary_confirmed,
                    "note": body.note,
                    "me": principal.subject,
                },
            )
        ).one()
        return WriteOut(
            kind="choice", version_id=row.choice_id, replaced=[], trimmed=0, replayed=False
        )

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="choice",
        body=body,
        action=action,
    )


@router.post(
    "/customers/{customer_id}/wealth/education/preference",
    response_model=WriteOut,
    status_code=201,
    operation_id="recordEducationPreference",
    responses=WRITE_RESPONSES,
)
async def record_preference(
    customer_id: CustomerId, body: PreferenceIn, request: Request, principal: Writer, key: IdemKey
) -> WriteOut:
    async def action(conn: AsyncConnection, party: str) -> WriteOut:
        # Opting out never needs consent: a withdrawal must always be recordable.
        if body.status == "opted_in":
            await _require_consent(conn, party, "opting back in to education")
        row = (
            await conn.execute(
                text(
                    "INSERT INTO education_preference (institution_id, party_id, status, source,"
                    " recorded_by) VALUES (:inst, :p, :status, 'rm_entry', CAST(:me AS uuid))"
                    " RETURNING preference_id"
                ),
                {
                    "inst": principal.institution_id,
                    "p": party,
                    "status": body.status,
                    "me": principal.subject,
                },
            )
        ).one()
        return WriteOut(
            kind="education_preference",
            version_id=row.preference_id,
            replaced=[],
            trimmed=0,
            replayed=False,
        )

    return await _write(
        request,
        principal,
        customer_id=customer_id,
        key=key,
        kind="education_preference",
        body=body,
        action=action,
    )


# ---------------------------------------------------------------- awareness report


@router.get(
    "/wealth/awareness",
    response_model=AwarenessOut,
    operation_id="getAwareness",
    responses=problem_responses(401, 403, 404, 422),
)
async def get_awareness(request: Request, caller: ScopedReader) -> AwarenessOut:
    """Aggregates over the caller's own customers only; no customer ids are returned."""
    principal = caller.principal
    _no_machines(principal)
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        pred, params = scope.predicate("p.party_id")
        visible = f"SELECT p.party_id FROM party p WHERE {pred} AND p.merged_into_party_id IS NULL"  # noqa: S608 - fixed predicate

        async def q(sql: str) -> list[Any]:
            return list((await conn.execute(text(sql), params)).all())

        now = resolve_point(None, None)
        consented = list(
            (
                await conn.execute(
                    text(
                        "SELECT DISTINCT c.party_id FROM wealth_consent c"  # noqa: S608 - fixed predicate
                        f" WHERE c.party_id IN ({visible}) AND {as_of('c')}"
                        " AND c.purpose = 'wealth_fact_find' AND c.status = 'granted'"
                        " AND (c.expires_on IS NULL OR c.expires_on > :valid_at)"
                    ),
                    {**params, **now.params()},
                )
            ).all()
        )
        attempts = await q(
            "SELECT party_id, phase, total, answered, correct, recorded_at"  # noqa: S608 - fixed predicate
            f" FROM knowledge_attempt WHERE party_id IN ({visible})"
        )
        choices = await q(
            "SELECT party_id, choice, voluntary_confirmed, recorded_at"  # noqa: S608 - fixed predicate
            f" FROM wealth_choice WHERE party_id IN ({visible})"
        )
        sessions = await q(
            f"SELECT DISTINCT party_id FROM education_session WHERE party_id IN ({visible})"  # noqa: S608 - fixed predicate
        )
        interests = await q(
            "SELECT party_id, sector_key, response, recorded_at"  # noqa: S608 - fixed predicate
            f" FROM interest_feedback WHERE party_id IN ({visible})"
        )
        prefs = await q(
            "SELECT DISTINCT ON (party_id) party_id, status FROM education_preference"  # noqa: S608 - fixed predicate
            f" WHERE party_id IN ({visible}) ORDER BY party_id, recorded_at DESC,"
            " preference_id DESC"
        )
        plan_rows = await q(
            f"SELECT plan_id, status FROM wealth_plan WHERE party_id IN ({visible})"  # noqa: S608 - fixed predicate
        )
        outcome_rows = await q(
            "SELECT o.plan_id, o.outcome, o.recorded_at FROM plan_outcome o"  # noqa: S608 - fixed predicate
            " JOIN wealth_plan w ON w.institution_id = o.institution_id AND w.plan_id = o.plan_id"
            f" WHERE w.party_id IN ({visible})"
        )
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type=principal.kind,
            actor_id=principal.subject,
            action="wealth.awareness.read",
            outcome="success",
            target_type="institution",
            target_id=str(principal.institution_id),
            details={"scope": scope.kind, "purpose": scope.purpose},
        )
    att = [
        m.Attempt(str(r.party_id), r.phase, r.total, r.answered, r.correct, r.recorded_at)
        for r in attempts
    ]
    ch = [
        m.Choice(str(r.party_id), r.choice, r.voluntary_confirmed, r.recorded_at) for r in choices
    ]
    educated = {str(r.party_id) for r in sessions}
    knowledge = m.awareness(att)
    informed = m.informed_choice(att, ch, educated)
    transitions = m.interest_transitions(
        [(str(r.party_id), r.sector_key, r.response, r.recorded_at) for r in interests]
    )
    opted_out = sum(1 for r in prefs if r.status == "opted_out")
    planned = m.plan_outcomes(
        [(r.plan_id, r.status) for r in plan_rows],
        [(r.plan_id, r.outcome, r.recorded_at) for r in outcome_rows],
    )
    return AwarenessOut(
        scope=scope.kind,
        customers=len(consented),
        participants=len(educated),
        opted_out=opted_out if opted_out == 0 or opted_out >= MIN_CELL else None,
        min_cell=MIN_CELL,
        knowledge=KnowledgeOut.model_validate(
            m.suppress(knowledge, n=knowledge["paired_n"], min_cell=MIN_CELL)
        ),
        interest_transitions={k: (v if v >= MIN_CELL else None) for k, v in transitions.items()},
        informed_choice=InformedOut.model_validate(
            m.suppress(informed, n=informed["denominator"], min_cell=MIN_CELL)
        ),
        plans=PlanOutcomesOut.model_validate(
            m.suppress(planned, n=planned["plans"], min_cell=MIN_CELL)
        ),
        disclaimer=m.DISCLAIMER,
    )


# ---------------------------------------------------------------- content governance


@router.get(
    "/wealth/education/content",
    response_model=list[ContentOut],
    operation_id="listEducationContent",
    responses=problem_responses(401, 403, 404),
)
async def list_content(request: Request, principal: ContentReader) -> list[ContentOut]:
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (
            await conn.execute(text(_CONTENT + " ORDER BY topic, version DESC LIMIT 500"))
        ).all()
    return [_content(r) for r in rows]


@router.post(
    "/wealth/education/content",
    response_model=ContentOut,
    status_code=201,
    operation_id="createEducationContentDraft",
    responses=problem_responses(400, 401, 403, 404, 422),
)
async def create_content_draft(
    body: ContentDraftIn, request: Request, principal: ContentWriter
) -> ContentOut:
    inst = principal.institution_id
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('education_content'))"))
        row = (
            await conn.execute(
                text(
                    "INSERT INTO education_content (institution_id, topic, version, title, body,"
                    " label, created_by) SELECT :inst, :topic, COALESCE((SELECT max(version)"
                    " FROM education_content WHERE topic = :topic AND language = 'en'), 0) + 1,"
                    " :title, CAST(:body AS jsonb), :label, :user RETURNING content_id"
                ),
                {
                    "inst": inst,
                    "topic": body.topic,
                    "title": body.title,
                    "body": body.body.model_dump_json(),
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
            action="wealth.education_content.draft_created",
            outcome="success",
            target_type="education_content",
            target_id=str(row.content_id),
        )
        out = (
            await conn.execute(text(_CONTENT + " WHERE content_id = :id"), {"id": row.content_id})
        ).one()
    return _content(out)


@router.post(
    "/wealth/education/content/{content_id}/approve",
    response_model=ContentOut,
    operation_id="approveEducationContent",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def approve_content(
    content_id: Annotated[int, Path(gt=0, le=2**62)],
    body: ApprovalIn,
    request: Request,
    principal: ContentApprover,
) -> ContentOut:
    inst = principal.institution_id
    user = uuid.UUID(principal.subject)
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        draft = (
            await conn.execute(
                text(
                    "SELECT status, created_by, topic, language FROM education_content"
                    " WHERE content_id = :id FOR UPDATE"
                ),
                {"id": content_id},
            )
        ).first()
        if draft is None:
            raise Problem(404, "Content not found.")
        if draft.status != "draft":
            raise Problem(409, "Only a draft can be approved.")
        if draft.created_by == user:
            raise Problem(403, "Content must be approved by someone other than its author.")
        await conn.execute(
            text(
                "UPDATE education_content SET status = 'retired', retired_at = now()"
                " WHERE status = 'approved' AND topic = :t AND language = :l"
            ),
            {"t": draft.topic, "l": draft.language},
        )
        await conn.execute(
            text(
                "UPDATE education_content SET status = 'approved', approval_basis = 'reviewer',"
                " approved_at = now(), approved_by = :user, approval_note = :note"
                " WHERE content_id = :id"
            ),
            {"user": user, "note": body.note, "id": content_id},
        )
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action="wealth.education_content.approved",
            outcome="success",
            target_type="education_content",
            target_id=str(content_id),
        )
        out = (
            await conn.execute(text(_CONTENT + " WHERE content_id = :id"), {"id": content_id})
        ).one()
    return _content(out)
