"""Applies one outbox event to Neo4j idempotently (ADR-018: only the worker writes).

`event.claim` MERGEs an AppliedEvent node keyed by event_id inside the same write transaction
as the projection writes. If the event was already applied, nothing else runs. If any write
fails, the whole transaction (including the claim) rolls back, so a retry starts clean.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from neo4j import WRITE_ACCESS, AsyncDriver, AsyncManagedTransaction
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.graph.queries import write_query
from worker.events import EVENT_TYPES, PartyChanged
from worker.party_state import read_party


class PoisonEventError(Exception):
    """The event can never be applied (unknown type or invalid payload): quarantine it."""


@dataclass(frozen=True)
class OutboxEvent:
    outbox_id: int
    event_id: UUID
    institution_id: UUID
    event_type: str
    payload: dict[str, Any]
    attempts: int


def parse(event: OutboxEvent) -> BaseModel:
    model = EVENT_TYPES.get(event.event_type)
    if model is None:
        raise PoisonEventError(f"unknown event type {event.event_type!r}")
    try:
        return model.model_validate(event.payload)
    except ValidationError as exc:
        raise PoisonEventError(f"invalid payload: {exc.error_count()} error(s)") from None


# Holding kinds and the write query that attaches each to its party.
HOLDINGS = {
    "accounts": "party.attach_accounts",
    "loans": "party.attach_loans",
    "cards": "party.attach_cards",
    "policies": "party.attach_policies",
    "holdings": "party.attach_wealth",
}


async def _apply_party(
    tx: AsyncManagedTransaction, event: OutboxEvent, state: dict[str, Any]
) -> None:
    party = state["party"]
    common = {
        "institution_id": str(event.institution_id),
        "event_id": str(event.event_id),
        "party_id": party["id"],
    }
    await tx.run(
        write_query("party.upsert"),
        {
            **common,
            "party_key": party["key"],
            "kind": party["kind"],
            "display_name": party["display_name"],
            "segment": party["segment"],
            "status": party["status"],
        },
    )
    result = await tx.run(write_query("party.private_nodes"), common)
    private = (await result.single(strict=True))["ids"]
    # Rebuild this party's outgoing relationships (every version) from the canonical model.
    await tx.run(write_query("party.clear_links"), common)
    for name, query in HOLDINGS.items():
        if state[name]:
            await tx.run(write_query(query), {**common, "items": state[name]})
    if state["complaints"]:
        await tx.run(
            write_query("party.attach_complaints"), {**common, "items": state["complaints"]}
        )
    if state["managers"]:
        await tx.run(write_query("party.attach_managers"), {**common, "items": state["managers"]})
    if state["relations"]:
        await tx.run(write_query("party.attach_relations"), {**common, "items": state["relations"]})
    if state["merged_into"]:
        await tx.run(
            write_query("party.attach_merged_into"), {**common, "items": state["merged_into"]}
        )
    if state["profile_facts"]:
        await tx.run(
            write_query("party.attach_profile_facts"),
            {**common, "items": state["profile_facts"]},
        )
    if state["interests"]:
        await tx.run(write_query("party.attach_interests"), {**common, "items": state["interests"]})
    if state["goals"]:
        await tx.run(write_query("party.attach_goals"), {**common, "items": state["goals"]})
    if state["plans"]:
        await tx.run(write_query("party.attach_plans"), {**common, "items": state["plans"]})
    if private:
        await tx.run(write_query("party.drop_unlinked"), {**common, "ids": private})


async def apply(
    driver: AsyncDriver, database: str, event: OutboxEvent, engine: AsyncEngine
) -> bool:
    """Returns True if applied now, False if it had already been applied (duplicate delivery)."""
    body = parse(event)
    assert isinstance(body, PartyChanged)
    state = await read_party(engine, event.institution_id, body.party_id)
    if state is None:
        raise PoisonEventError("party not found in the canonical model")

    async def work(tx: AsyncManagedTransaction) -> bool:
        result = await tx.run(
            write_query("event.claim"),
            {
                "event_id": str(event.event_id),
                "institution_id": str(event.institution_id),
                "event_type": event.event_type,
            },
        )
        record = await result.single(strict=True)
        if not record["created"]:
            return False
        await _apply_party(tx, event, state)
        return True

    async with driver.session(database=database, default_access_mode=WRITE_ACCESS) as session:
        return await session.execute_write(work)
