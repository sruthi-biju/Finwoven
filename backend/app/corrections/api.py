"""Correction requests for bank source records (owner decision 2026-12-10, ADR-073).

Bank systems stay authoritative for their records; this is the governed way to fix one from
the platform. Fields that can be corrected (fixed list, nothing else):

- customer master (core_banking or registry `party`): display_name, segment, status;
- financial profile facts (core_banking `profile_fact`): amount_minor, verification_status.

Asking: a user with `records:correct` (RM and manager in scope, compliance with a purpose).
Deciding: a user with `records:approve` (compliance) who did not ask (four eyes, also checked by
the database). Approval queues `record.correction_approved`; the worker lands the corrected
record as a new version of the same source record and loads it through ingestion, so the
change is validated, versioned in system time and projected like any source correction. If the
record changed after the request was made, the worker marks it failed instead of overwriting.

Every step is audited with ids and the field name, never the values (they are personal data).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.audit.recorder import record
from app.auth.deps import require
from app.auth.principal import Principal
from app.auth.scope import CustomerScope, ScopedReader, require_party, resolve
from app.core.db import tenant_transaction
from app.core.problems import Problem, problem_responses

router = APIRouter(prefix="/api/v1", tags=["corrections"])
Approver = Annotated[Principal, Depends(require("records:approve"))]
CustomerId = Annotated[str, Path(pattern=r"^[A-Za-z0-9._:-]{1,64}$")]

Field_ = Literal["display_name", "segment", "status", "amount_minor", "verification_status"]
Status = Literal["requested", "rejected", "approved", "applied", "failed"]

SEGMENTS = ("mass", "affluent", "private", "sme", "corporate")
PARTY_STATUSES = ("active", "dormant", "closed")
VERIFICATION = ("declared", "verified", "disputed")
# What each record type allows, with the choices for enumerated fields (None = free value).
CORRECTABLE: dict[str, dict[str, tuple[str, ...] | None]] = {
    "party": {"display_name": None, "segment": SEGMENTS, "status": PARTY_STATUSES},
    "profile_fact": {"amount_minor": None, "verification_status": VERIFICATION},
}
LABELS = {
    "display_name": "Name",
    "segment": "Segment",
    "status": "Status",
    "amount_minor": "Amount",
    "verification_status": "Verification",
}


class CorrectableField(BaseModel):
    field: Field_
    label: str
    value: str | None = Field(description="Current value; amounts in minor units")
    choices: list[str] | None = None
    currency: str | None = None
    minor_unit: int | None = None


class CorrectableRecord(BaseModel):
    source_system: Literal["core_banking", "registry"]
    entity_type: Literal["party", "profile_fact"]
    source_record_id: str
    source_version: int
    title: str
    fields: list[CorrectableField]


class CorrectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_system: Literal["core_banking", "registry"]
    source_record_id: Annotated[str, Field(min_length=1, max_length=64)]
    field: Field_
    proposed_value: Annotated[
        str,
        Field(
            min_length=1,
            max_length=200,
            description="New value. Amounts in major units as a decimal string, e.g. 125000.50",
        ),
    ]
    reason: Annotated[str, Field(min_length=3, max_length=500)]


class CorrectionDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    note: Annotated[str, Field(max_length=500)] | None = None


class CorrectionOut(BaseModel):
    correction_id: int
    customer_id: str
    source_system: str
    entity_type: str
    source_record_id: str
    base_version: int
    field: Field_
    current_value: str | None
    proposed_value: str
    currency: str | None = Field(
        description="For amounts: the fact's currency (values in minor units)"
    )
    reason: str
    status: Status
    requested_by: str
    requested_at: datetime
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    applied_at: datetime | None
    applied_version: int | None
    failure: str | None


_SELECT = """
    SELECT c.correction_id, p.party_key AS customer_id, c.source_system, c.entity_type,
           c.source_record_id, c.base_version, c.field, c.current_value, c.proposed_value,
           (SELECT f.currency FROM financial_profile_fact f
              WHERE c.entity_type = 'profile_fact' AND f.source_system = c.source_system
                AND f.source_record_id = c.source_record_id
              ORDER BY f.system_from DESC LIMIT 1) AS currency,
           c.reason, c.status, r.username AS requested_by, c.requested_at,
           d.username AS decided_by, c.decided_at, c.decision_note, c.applied_at,
           c.applied_version, c.failure
    FROM record_correction c
    JOIN party p ON p.institution_id = c.institution_id AND p.party_id = c.party_id
    JOIN app_user r ON r.user_id = c.requested_by
    LEFT JOIN app_user d ON d.user_id = c.decided_by
"""


def _out(row: Any) -> CorrectionOut:
    return CorrectionOut.model_validate(dict(row._mapping))


def _users_only(principal: Principal) -> None:
    if principal.kind != "user":
        raise Problem(403, "Correction requests are for signed-in users only.")


async def _scope(conn: AsyncConnection, principal: Principal, purpose: str | None) -> CustomerScope:
    _users_only(principal)
    return await resolve(conn, principal, purpose)


async def _records(conn: AsyncConnection, party_id: str) -> list[CorrectableRecord]:
    out: list[CorrectableRecord] = []
    p = (
        await conn.execute(
            text(
                "SELECT source_system, source_record_id, source_version, display_name, segment,"
                " status FROM party WHERE party_id = :p"
            ),
            {"p": party_id},
        )
    ).one()
    if p.source_system in ("core_banking", "registry"):
        allowed = CORRECTABLE["party"]
        out.append(
            CorrectableRecord(
                source_system=p.source_system,
                entity_type="party",
                source_record_id=p.source_record_id,
                source_version=p.source_version,
                title="Customer master record",
                fields=[
                    CorrectableField(
                        field=f,
                        label=LABELS[f],
                        value=getattr(p, f),
                        choices=list(choices) if choices else None,
                    )
                    for f, choices in allowed.items()
                ],
            )
        )
    facts = (
        await conn.execute(
            text(
                "SELECT f.source_system, f.source_record_id, f.source_version, f.fact_type,"
                " f.amount_minor, f.currency, f.verification_status, f.valid_from, c.minor_unit"
                " FROM financial_profile_fact f JOIN currency c ON c.code = f.currency"
                " WHERE f.party_id = :p AND f.system_to IS NULL"
                " AND f.source_system = 'core_banking'"
                " ORDER BY f.fact_type, f.valid_from DESC"
            ),
            {"p": party_id},
        )
    ).all()
    for f in facts:
        kind = f.fact_type.replace("_", " ").capitalize()
        out.append(
            CorrectableRecord(
                source_system=f.source_system,
                entity_type="profile_fact",
                source_record_id=f.source_record_id,
                source_version=f.source_version,
                title=f"{kind} from {f.valid_from.isoformat()}",
                fields=[
                    CorrectableField(
                        field="amount_minor",
                        label=LABELS["amount_minor"],
                        value=str(f.amount_minor),
                        currency=f.currency,
                        minor_unit=f.minor_unit,
                    ),
                    CorrectableField(
                        field="verification_status",
                        label=LABELS["verification_status"],
                        value=f.verification_status,
                        choices=list(VERIFICATION),
                    ),
                ],
            )
        )
    return out


def _normalise(target: CorrectableRecord, fld: CorrectableField, raw: str) -> str:
    """Check the proposed value the way the source contract would, and store it canonically."""
    value = raw.strip()
    if fld.choices is not None:
        if value not in fld.choices:
            raise Problem(400, f"{fld.label} must be one of: {', '.join(fld.choices)}.")
        return value
    if fld.field == "display_name":
        if not value.endswith("(synthetic)"):
            raise Problem(400, "Names must end with '(synthetic)': synthetic data only.")
        return value
    if fld.field == "amount_minor":
        try:
            amount = Decimal(value)
        except InvalidOperation:
            raise Problem(400, "Amount must be a number such as 125000.50.") from None
        digits = fld.minor_unit or 0
        minor = amount.scaleb(digits)
        if amount < 0 or minor != minor.to_integral_value() or not amount.is_finite():
            raise Problem(400, f"Amount must be zero or more with at most {digits} decimal places.")
        if minor > 2**63 - 1:
            raise Problem(400, "Amount is too large.")
        return str(int(minor))
    raise Problem(400, f"{target.title}: this field cannot be corrected.")


async def _visible_correction(
    conn: AsyncConnection, scope: CustomerScope, correction_id: int
) -> Any:
    pred, params = scope.predicate("c.party_id")
    row = (
        await conn.execute(
            text(_SELECT + f" WHERE c.correction_id = :id AND {pred}"),
            {"id": correction_id, **params},
        )
    ).first()
    if row is None:
        raise Problem(404, "Correction request not found.")
    return row


@router.get(
    "/customers/{customer_id}/correctable-records",
    response_model=list[CorrectableRecord],
    operation_id="listCorrectableRecords",
    responses=problem_responses(401, 403, 404, 422),
)
async def correctable_records(
    customer_id: CustomerId, request: Request, caller: ScopedReader
) -> list[CorrectableRecord]:
    """The customer's bank records with the fields a permitted user may ask to correct."""
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        return await _records(conn, party)


@router.get(
    "/customers/{customer_id}/corrections",
    response_model=list[CorrectionOut],
    operation_id="listCustomerCorrections",
    responses=problem_responses(401, 403, 404, 422),
)
async def customer_corrections(
    customer_id: CustomerId, request: Request, caller: ScopedReader
) -> list[CorrectionOut]:
    principal = caller.principal
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        rows = (
            await conn.execute(
                text(_SELECT + " WHERE c.party_id = :party ORDER BY c.requested_at DESC LIMIT 100"),
                {"party": party},
            )
        ).all()
    return [_out(r) for r in rows]


@router.post(
    "/customers/{customer_id}/corrections",
    response_model=CorrectionOut,
    status_code=201,
    operation_id="requestRecordCorrection",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def request_correction(
    customer_id: CustomerId, body: CorrectionIn, request: Request, caller: ScopedReader
) -> CorrectionOut:
    """Propose a fix to one field of the customer's bank record. Nothing changes until a
    different user with approval rights approves."""
    principal = caller.principal
    _users_only(principal)
    if not principal.can("records:correct"):
        raise Problem(403, "Your role cannot ask for record corrections.")
    inst = principal.institution_id
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        scope = await _scope(conn, principal, caller.purpose)
        party = await require_party(conn, scope, customer_id)
        target = next(
            (
                r
                for r in await _records(conn, party)
                if r.source_system == body.source_system
                and r.source_record_id == body.source_record_id
            ),
            None,
        )
        if target is None:
            raise Problem(404, "That record is not one of this customer's correctable records.")
        fld = next((f for f in target.fields if f.field == body.field), None)
        if fld is None:
            raise Problem(400, f"{LABELS[body.field]} cannot be corrected on this record.")
        proposed = _normalise(target, fld, body.proposed_value)
        if proposed == (fld.value or ""):
            raise Problem(400, "The proposed value is the same as the current one.")
        try:
            async with conn.begin_nested():
                row = (
                    await conn.execute(
                        text(
                            "INSERT INTO record_correction (institution_id, party_id,"
                            " source_system, entity_type, source_record_id, base_version, field,"
                            " current_value, proposed_value, reason, requested_by) VALUES"
                            " (:inst, :party, :sys, :etype, :rid, :ver, :field, :cur, :new,"
                            " :reason, :user) RETURNING correction_id"
                        ),
                        {
                            "inst": inst,
                            "party": party,
                            "sys": target.source_system,
                            "etype": target.entity_type,
                            "rid": target.source_record_id,
                            "ver": target.source_version,
                            "field": body.field,
                            "cur": fld.value,
                            "new": proposed,
                            "reason": body.reason.strip(),
                            "user": uuid.UUID(principal.subject),
                        },
                    )
                ).one()
        except IntegrityError as exc:
            raise Problem(409, "This field already has an open correction request.") from exc
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action="record.correction.requested",
            outcome="success",
            target_type="customer",
            target_id=customer_id,
            details={
                "correction_id": row.correction_id,
                "field": body.field,
                "purpose": scope.purpose,
            },
        )
        out = (
            await conn.execute(
                text(_SELECT + " WHERE c.correction_id = :id"), {"id": row.correction_id}
            )
        ).one()
    return _out(out)


@router.get(
    "/corrections",
    response_model=list[CorrectionOut],
    operation_id="listCorrectionQueue",
    responses=problem_responses(401, 403, 422),
)
async def correction_queue(
    request: Request,
    principal: Approver,
    status: Annotated[Status, Query()] = "requested",
) -> list[CorrectionOut]:
    """Approvers' queue: open requests oldest first, or others newest first."""
    _users_only(principal)
    order = "c.requested_at ASC" if status == "requested" else "c.decided_at DESC NULLS LAST"
    async with tenant_transaction(request.app.state.pg_engine, principal.institution_id) as conn:
        rows = (
            await conn.execute(
                text(_SELECT + f" WHERE c.status = :status ORDER BY {order} LIMIT 200"),
                {"status": status},
            )
        ).all()
        await record(
            conn,
            institution_id=principal.institution_id,
            actor_type="user",
            actor_id=principal.subject,
            action="record.correction.queue_read",
            outcome="success",
            target_type="record_correction",
            target_id=status,
            details={"rows": len(rows)},
        )
    return [_out(r) for r in rows]


@router.post(
    "/corrections/{correction_id}/decision",
    response_model=CorrectionOut,
    operation_id="decideRecordCorrection",
    responses=problem_responses(400, 401, 403, 404, 409, 422),
)
async def decide_correction(
    correction_id: Annotated[int, Path(ge=1)],
    body: CorrectionDecisionIn,
    request: Request,
    principal: Approver,
) -> CorrectionOut:
    """Approve (the worker then applies it) or reject (a note is required). Never your own."""
    _users_only(principal)
    if body.decision == "reject" and not (body.note and body.note.strip()):
        raise Problem(400, "Say why the correction is rejected.")
    inst = principal.institution_id
    async with tenant_transaction(request.app.state.pg_engine, inst) as conn:
        current = (
            await conn.execute(
                text(
                    "SELECT status, requested_by FROM record_correction"
                    " WHERE correction_id = :id FOR UPDATE"
                ),
                {"id": correction_id},
            )
        ).first()
        if current is None:
            raise Problem(404, "Correction request not found.")
        if current.status != "requested":
            raise Problem(409, "This request has already been decided.")
        if str(current.requested_by) == principal.subject:
            raise Problem(403, "You cannot decide a correction you asked for.")
        status = "approved" if body.decision == "approve" else "rejected"
        await conn.execute(
            text(
                "UPDATE record_correction SET status = :status, decided_by = :user,"
                " decided_at = clock_timestamp(), decision_note = :note"
                " WHERE correction_id = :id"
            ),
            {
                "status": status,
                "user": uuid.UUID(principal.subject),
                "note": body.note.strip() if body.note else None,
                "id": correction_id,
            },
        )
        if status == "approved":
            await conn.execute(
                text(
                    "INSERT INTO outbox_event (event_id, institution_id, aggregate_type,"
                    " aggregate_id, event_type, payload) VALUES (:eid, :inst, 'record_correction',"
                    " :agg, 'record.correction_approved', CAST(:payload AS jsonb))"
                ),
                {
                    "eid": uuid.uuid4(),
                    "inst": inst,
                    "agg": str(correction_id),
                    "payload": json.dumps({"correction_id": correction_id}),
                },
            )
        await record(
            conn,
            institution_id=inst,
            actor_type="user",
            actor_id=principal.subject,
            action=f"record.correction.{status}",
            outcome="success",
            target_type="record_correction",
            target_id=str(correction_id),
            details={"decision": body.decision},
        )
        out = (
            await conn.execute(
                text(_SELECT + " WHERE c.correction_id = :id"), {"id": correction_id}
            )
        ).one()
    return _out(out)
