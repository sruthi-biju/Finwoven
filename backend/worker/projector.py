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

from app.graph.queries import write_query
from worker.events import EVENT_TYPES, CustomerUpserted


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


async def _apply_customer(
    tx: AsyncManagedTransaction, event: OutboxEvent, body: CustomerUpserted
) -> None:
    common = {"institution_id": str(event.institution_id), "event_id": str(event.event_id)}
    await tx.run(
        write_query("customer.upsert"),
        {
            **common,
            "customer_id": body.customer_id,
            "display_name": body.display_name,
            "segment": body.segment,
        },
    )
    for product in body.products:
        await tx.run(
            write_query("product.upsert"),
            {
                **common,
                "customer_id": body.customer_id,
                "product_id": product.product_id,
                "product_type": product.product_type,
                "currency": product.currency,
                "opened_on": product.opened_on,
                "status": product.status,
            },
        )


async def apply(driver: AsyncDriver, database: str, event: OutboxEvent) -> bool:
    """Returns True if applied now, False if it had already been applied (duplicate delivery)."""
    body = parse(event)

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
        if isinstance(body, CustomerUpserted):
            await _apply_customer(tx, event, body)
        return True

    async with driver.session(database=database, default_access_mode=WRITE_ACCESS) as session:
        return await session.execute_write(work)
