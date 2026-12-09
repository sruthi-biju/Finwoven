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


EVENT_TYPES: dict[str, type[BaseModel]] = {
    "party.changed": PartyChanged,
    "identity.case_decided": IdentityCaseDecided,
    "identity.merge_split_requested": MergeSplitRequested,
}
# Events applied to PostgreSQL by the worker (identity decisions), not projected to Neo4j.
CANONICAL_EVENTS = frozenset({"identity.case_decided", "identity.merge_split_requested"})
