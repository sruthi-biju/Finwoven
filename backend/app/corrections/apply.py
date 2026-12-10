"""Worker side of an approved correction request (ADR-073).

The worker, not the API, writes source records (ADR-030 pattern): it lands the corrected record
as the next version of the same source record, with event type `correction`, and loads it
through normal ingestion. So the change passes the source contract, is versioned in system time
(the old version stays as history) and reaches the graph like any source correction.

Idempotent: a decided-and-finished request is a no-op, and a retry after a crash finds the
version it already landed by its correlation id instead of landing another.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import psycopg

from app.ingestion.landing import land, set_scope
from app.ingestion.load import load


@dataclass(frozen=True)
class CorrectionOutcome:
    status: str  # applied | failed | noop
    version: int | None = None
    failure: str | None = None


def correlation_id(correction_id: int) -> str:
    return f"correction:{correction_id}"


def _finish(
    conn: psycopg.Connection,
    inst: uuid.UUID,
    correction_id: int,
    *,
    version: int | None = None,
    failure: str | None = None,
) -> CorrectionOutcome:
    with conn.transaction():
        set_scope(conn, inst)
        if failure is None:
            conn.execute(
                "UPDATE record_correction SET status = 'applied', applied_at = clock_timestamp(),"
                " applied_version = %s WHERE correction_id = %s AND status = 'approved'",
                (version, correction_id),
            )
            return CorrectionOutcome("applied", version)
        conn.execute(
            "UPDATE record_correction SET status = 'failed', applied_at = clock_timestamp(),"
            " failure = %s WHERE correction_id = %s AND status = 'approved'",
            (failure[:500], correction_id),
        )
        return CorrectionOutcome("failed", failure=failure)


def _corrected_payload(payload: dict[str, Any], field: str, value: str) -> dict[str, Any]:
    out = dict(payload)
    out[field] = int(value) if field == "amount_minor" else value
    return out


def apply_correction(
    conn: psycopg.Connection, inst: uuid.UUID, correction_id: int
) -> CorrectionOutcome:
    """Apply one approved correction. `conn` is a worker connection outside a transaction."""
    corr_key = correlation_id(correction_id)
    with conn.transaction():
        set_scope(conn, inst)
        c = conn.execute(
            "SELECT status, source_system, entity_type, source_record_id, base_version, field,"
            " proposed_value FROM record_correction WHERE correction_id = %s",
            (correction_id,),
        ).fetchone()
        if c is None:
            raise LookupError(f"correction {correction_id} not found")
        status, system, entity_type, record_id, base_version, field, proposed = c
        if status != "approved":
            return CorrectionOutcome("noop")
        landed = conn.execute(
            "SELECT source_version FROM source_record WHERE institution_id = %s"
            " AND source_system = %s AND source_record_id = %s AND correlation_id = %s",
            (inst, system, record_id, corr_key),
        ).fetchone()
        if landed is None:
            latest = conn.execute(
                "SELECT source_version, entity_key, payload FROM source_record"
                " WHERE institution_id = %s AND source_system = %s AND source_record_id = %s"
                " ORDER BY source_version DESC LIMIT 1",
                (inst, system, record_id),
            ).fetchone()
            stale = latest is None or int(latest[0]) != base_version
    if landed is None and stale:
        return _finish(
            conn,
            inst,
            correction_id,
            failure="The record changed after the request was made; ask again on the new version.",
        )
    if landed is None:
        assert latest is not None
        version = base_version + 1
        now = datetime.now(UTC)
        with conn.transaction():
            result = land(
                conn,
                inst,
                [
                    {
                        "source_system": system,
                        "source_record_id": record_id,
                        "source_version": version,
                        "entity_type": entity_type,
                        "entity_key": latest[1],
                        "event_type": "correction",
                        "effective_at": now,
                        "source_emitted_at": now,
                        "correlation_id": corr_key,
                        "payload": _corrected_payload(latest[2], field, proposed),
                    }
                ],
            )
        if result.rejected:
            return _finish(conn, inst, correction_id, failure="; ".join(result.rejected_reasons))
    else:
        version = int(landed[0])
    load(conn, inst)
    with conn.transaction():
        set_scope(conn, inst)
        row = conn.execute(
            "SELECT s.ingest_status, (SELECT string_agg(DISTINCT d.rule_code, ', ')"
            " FROM data_quality_issue d WHERE d.institution_id = s.institution_id"
            " AND d.source_record_pk = s.source_record_pk AND d.severity <> 'info')"
            " FROM source_record s WHERE s.institution_id = %s AND s.source_system = %s"
            " AND s.source_record_id = %s AND s.source_version = %s",
            (inst, system, record_id, version),
        ).fetchone()
    assert row is not None
    if row[0] == "loaded":
        return _finish(conn, inst, correction_id, version=version)
    reason = f"Ingestion did not load the corrected record ({row[0]})"
    if row[1]:
        reason += f": {row[1]}"
    return _finish(conn, inst, correction_id, failure=reason + ".")
