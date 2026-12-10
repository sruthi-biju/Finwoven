"""Applies decisions queued by the API to the canonical model: identity decisions (the worker is
the only writer of identity facts, ADR-030) and approved record corrections (ADR-073). Runs the
synchronous canonical-model code in a thread with its own connection."""

from __future__ import annotations

import asyncio

import psycopg

from app.core.settings import Settings
from app.corrections.apply import apply_correction
from app.identity.review import Applied, apply_case, split_merge
from worker.events import IdentityCaseDecided, MergeSplitRequested, RecordCorrectionApproved
from worker.projector import OutboxEvent, PoisonEventError, parse


def _apply_sync(settings: Settings, event: OutboxEvent) -> Applied:
    body = parse(event)
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        try:
            if isinstance(body, RecordCorrectionApproved):
                outcome = apply_correction(conn, event.institution_id, body.correction_id)
                return Applied(noop=outcome.status == "noop")
            if isinstance(body, IdentityCaseDecided):
                return apply_case(conn, event.institution_id, body.case_id)
            if isinstance(body, MergeSplitRequested):
                return split_merge(conn, event.institution_id, body.merge_id, body.requested_by)
        except (LookupError, ValueError) as exc:
            raise PoisonEventError(str(exc)) from None
    raise PoisonEventError(f"not an identity event: {event.event_type!r}")


async def apply(settings: Settings, event: OutboxEvent) -> bool:
    """Returns True if something changed, False for an idempotent repeat."""
    result = await asyncio.to_thread(_apply_sync, settings, event)
    return not result.noop
