"""Writes synthetic customers and their outbox events in one transaction (transactional outbox).

Runs as finwoven_app inside the target institution's RLS scope. Refuses to run unless both the
configuration and the database say the data mode is synthetic.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import psycopg

from app.core.settings import Settings
from finwoven_sim.generator import SyntheticCustomer

EVENT_NAMESPACE = uuid.UUID("6f1f6a52-6b0e-4d55-9a53-0e1c9f0c2a11")


class DataModeGuardError(RuntimeError):
    pass


@dataclass(frozen=True)
class WriteResult:
    inserted: int
    skipped: int


def event_id_for(institution_id: uuid.UUID, customer: SyntheticCustomer) -> uuid.UUID:
    return uuid.uuid5(EVENT_NAMESPACE, f"{institution_id}:{customer.customer_id}:{customer.seed}")


def assert_database_synthetic(conn: psycopg.Connection) -> None:
    row = conn.execute("SELECT value FROM schema_info WHERE key = 'data_mode'").fetchone()
    if row is None or row[0] != "synthetic":
        raise DataModeGuardError("database data_mode is not 'synthetic'; refusing to write")


def write_customers(
    settings: Settings,
    institution_id: uuid.UUID,
    customers: list[SyntheticCustomer],
    *,
    database: str | None = None,
) -> WriteResult:
    if settings.data_mode != "synthetic":  # pragma: no cover - Settings already rejects it
        raise DataModeGuardError("FINWOVEN_DATA_MODE must be 'synthetic'")
    inserted = skipped = 0
    with psycopg.connect(settings.pg_conninfo("app", database=database)) as conn:
        assert_database_synthetic(conn)
        with conn.transaction():
            conn.execute(
                "SELECT set_config('finwoven.institution_id', %s, true)", (str(institution_id),)
            )
            for customer in customers:
                payload = customer.event_payload()
                row = conn.execute(
                    "INSERT INTO synthetic_customer (institution_id, customer_id, display_name, "
                    "segment, products, seed) VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (institution_id, customer_id) DO NOTHING RETURNING customer_id",
                    (
                        institution_id,
                        customer.customer_id,
                        customer.display_name,
                        customer.segment,
                        json.dumps(payload["products"]),
                        customer.seed,
                    ),
                ).fetchone()
                if row is None:
                    skipped += 1
                    continue
                conn.execute(
                    "INSERT INTO outbox_event (event_id, institution_id, aggregate_type, "
                    "aggregate_id, event_type, payload) VALUES (%s, %s, 'customer', %s, "
                    "'customer.upserted', %s) ON CONFLICT (event_id) DO NOTHING",
                    (
                        event_id_for(institution_id, customer),
                        institution_id,
                        customer.customer_id,
                        json.dumps(payload),
                    ),
                )
                inserted += 1
    return WriteResult(inserted=inserted, skipped=skipped)
