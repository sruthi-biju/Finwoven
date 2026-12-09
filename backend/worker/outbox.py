"""Outbox dispatcher: claim with FOR UPDATE SKIP LOCKED and a lease, apply, then acknowledge.

Delivery is at-least-once; the projector makes it effectively-once (idempotent by event_id).
Failures back off exponentially; after FINWOVEN_WORKER_MAX_ATTEMPTS, or for a poison event, the row
is quarantined (never retried automatically) and an audit event is written.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from neo4j import AsyncDriver
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.audit.recorder import record
from app.core.db import tenant_transaction
from app.core.logging import get_logger
from app.core.settings import Settings
from worker import identity_events, insights, projector
from worker.events import CANONICAL_EVENTS
from worker.projector import OutboxEvent, PoisonEventError

log = get_logger("finwoven.worker")
PROJECTION = "neo4j"
MAX_ERROR_LENGTH = 500

CLAIM_SQL = text(
    """
    UPDATE outbox_event o
       SET leased_until = now() + make_interval(secs => :lease_seconds),
           lease_owner = :owner,
           attempts = o.attempts + 1
     WHERE o.outbox_id IN (
           SELECT outbox_id FROM outbox_event
            WHERE processed_at IS NULL AND quarantined_at IS NULL
              AND available_at <= now()
              AND (leased_until IS NULL OR leased_until < now())
            ORDER BY outbox_id
            FOR UPDATE SKIP LOCKED
            LIMIT :batch)
    RETURNING o.outbox_id, o.event_id, o.institution_id, o.event_type, o.payload, o.attempts
    """
)


@dataclass
class BatchResult:
    claimed: int = 0
    applied: int = 0
    duplicates: int = 0
    retried: int = 0
    quarantined: int = 0


def _error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:MAX_ERROR_LENGTH]


async def claim(engine: AsyncEngine, settings: Settings, owner: str) -> list[OutboxEvent]:
    async with engine.begin() as conn:
        rows = (
            await conn.execute(
                CLAIM_SQL,
                {
                    "lease_seconds": settings.worker_lease_seconds,
                    "owner": owner,
                    "batch": settings.worker_batch_size,
                },
            )
        ).all()
    events = []
    for r in sorted(rows, key=lambda r: r.outbox_id):
        payload: Any = r.payload if isinstance(r.payload, dict) else json.loads(r.payload)
        events.append(
            OutboxEvent(
                outbox_id=r.outbox_id,
                event_id=r.event_id,
                institution_id=r.institution_id,
                event_type=r.event_type,
                payload=payload,
                attempts=r.attempts,
            )
        )
    return events


async def _ack(engine: AsyncEngine, event: OutboxEvent, owner: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE outbox_event SET processed_at = now(), leased_until = NULL, "
                "last_error = NULL WHERE outbox_id = :id AND lease_owner = :owner"
            ),
            {"id": event.outbox_id, "owner": owner},
        )
        await conn.execute(
            text(
                "INSERT INTO projection_checkpoint (projection, last_outbox_id, last_event_at, "
                "updated_at) SELECT :p, :id, created_at, now() FROM outbox_event "
                "WHERE outbox_id = :id "
                "ON CONFLICT (projection) DO UPDATE SET "
                "last_outbox_id = GREATEST(projection_checkpoint.last_outbox_id, "
                "EXCLUDED.last_outbox_id), last_event_at = GREATEST("
                "projection_checkpoint.last_event_at, EXCLUDED.last_event_at), updated_at = now()"
            ),
            {"p": PROJECTION, "id": event.outbox_id},
        )


async def _retry_later(engine: AsyncEngine, event: OutboxEvent, owner: str, error: str) -> None:
    backoff_seconds = min(2**event.attempts, 300)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE outbox_event SET leased_until = NULL, last_error = :err, "
                "available_at = now() + make_interval(secs => :backoff) "
                "WHERE outbox_id = :id AND lease_owner = :owner"
            ),
            {"id": event.outbox_id, "owner": owner, "err": error, "backoff": backoff_seconds},
        )


async def _quarantine(engine: AsyncEngine, event: OutboxEvent, owner: str, error: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE outbox_event SET quarantined_at = now(), leased_until = NULL, "
                "last_error = :err WHERE outbox_id = :id AND lease_owner = :owner"
            ),
            {"id": event.outbox_id, "owner": owner, "err": error},
        )
    async with tenant_transaction(engine, event.institution_id) as conn:
        await record(
            conn,
            institution_id=event.institution_id,
            actor_type="system",
            actor_id=owner,
            action="outbox.quarantine",
            outcome="failure",
            target_type="outbox_event",
            target_id=str(event.event_id),
            details={"event_type": event.event_type, "attempts": event.attempts},
        )


async def _queue_insights(engine: AsyncEngine, event: OutboxEvent) -> None:
    """Queue the party's insight refresh. A malformed or unknown party is a poison event (it
    can never succeed), not a transient error to retry."""
    try:
        party_id = uuid.UUID(str(event.payload["party_id"]))
    except KeyError, ValueError, TypeError:
        raise PoisonEventError("invalid payload: party_id") from None
    async with tenant_transaction(engine, event.institution_id) as conn:
        found = (
            await conn.execute(text("SELECT 1 FROM party WHERE party_id = :p"), {"p": party_id})
        ).first()
        if found is None:
            raise PoisonEventError("party not found in the canonical model")
        await insights.enqueue(conn, event.institution_id, party_id, "party_changed")


async def process_batch(
    engine: AsyncEngine, driver: AsyncDriver, settings: Settings, owner: str
) -> BatchResult:
    result = BatchResult()
    events = await claim(engine, settings, owner)
    result.claimed = len(events)
    for event in events:
        try:
            if event.event_type == "party.changed":
                # Queue the party's insights first: PostgreSQL only, so a Neo4j outage that
                # delays the projection does not delay insights. Idempotent upsert.
                await _queue_insights(engine, event)
            if event.event_type in CANONICAL_EVENTS:
                applied = await identity_events.apply(settings, event)
            else:
                applied = await projector.apply(driver, settings.neo4j_database, event, engine)
        except PoisonEventError as exc:
            await _quarantine(engine, event, owner, _error_text(exc))
            result.quarantined += 1
            log.warning("event_quarantined", event_id=str(event.event_id), reason="poison")
            continue
        except Exception as exc:  # transient (Neo4j down, timeouts): retry with backoff
            if event.attempts >= settings.worker_max_attempts:
                await _quarantine(engine, event, owner, _error_text(exc))
                result.quarantined += 1
                log.warning("event_quarantined", event_id=str(event.event_id), reason="attempts")
            else:
                await _retry_later(engine, event, owner, _error_text(exc))
                result.retried += 1
                log.warning(
                    "event_retry_scheduled",
                    event_id=str(event.event_id),
                    attempts=event.attempts,
                    error_type=type(exc).__name__,
                )
            continue
        await _ack(engine, event, owner)
        if applied:
            result.applied += 1
        else:
            result.duplicates += 1
    return result


async def heartbeat(engine: AsyncEngine, settings: Settings, owner: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO job_lease (name, owner, leased_until, heartbeat_at) "
                "VALUES ('outbox-projector', :owner, now() + make_interval(secs => :lease), now()) "
                "ON CONFLICT (name) DO UPDATE SET owner = EXCLUDED.owner, "
                "leased_until = EXCLUDED.leased_until, heartbeat_at = now()"
            ),
            {"owner": owner, "lease": settings.worker_lease_seconds},
        )
