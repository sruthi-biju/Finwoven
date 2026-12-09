"""Typed outbox event payloads the projector understands. Anything else is quarantined."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict


class PartyChanged(BaseModel):
    """Something about a party changed in the canonical model (written by ingestion in the same
    transaction). The projector rebuilds that party's current-state subgraph from PostgreSQL,
    so events carry only the identifier and replays are harmless."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    party_id: UUID


EVENT_TYPES: dict[str, type[BaseModel]] = {"party.changed": PartyChanged}
