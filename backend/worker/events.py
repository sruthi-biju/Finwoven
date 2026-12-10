"""Typed outbox event payloads the projector understands. Anything else is quarantined."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PartyChanged(BaseModel):
    """Something about a party changed in the canonical model (written by ingestion in the same
    transaction). The projector rebuilds that party's current-state subgraph from PostgreSQL,
    so events carry only the identifier and replays are harmless."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    party_id: UUID


class IdentityCaseDecided(BaseModel):
    """A reviewer approved or rejected an identity case (recorded by the API); the worker
    applies the decision to the canonical model (app.identity.review)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    case_id: int = Field(gt=0)


class MergeSplitRequested(BaseModel):
    """A reviewer asked to undo a merge."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    merge_id: int = Field(gt=0)
    requested_by: UUID


class RecordCorrectionApproved(BaseModel):
    """A different user approved a correction request (ADR-073); the worker lands and loads
    the corrected source record (app.corrections.apply)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    correction_id: int = Field(gt=0)


EVENT_TYPES: dict[str, type[BaseModel]] = {
    "party.changed": PartyChanged,
    "identity.case_decided": IdentityCaseDecided,
    "identity.merge_split_requested": MergeSplitRequested,
    "record.correction_approved": RecordCorrectionApproved,
}
# Events applied to PostgreSQL by the worker (identity decisions, approved record corrections),
# not projected to Neo4j. Their changes queue party.changed events of their own.
CANONICAL_EVENTS = frozenset(
    {"identity.case_decided", "identity.merge_split_requested", "record.correction_approved"}
)
