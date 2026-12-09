"""The only place Cypher lives (ADR-018). Every query is named, static and parameterised.

The API may run READ_QUERIES only, through read-access sessions. WRITE_QUERIES are used by the
worker alone. No Cypher is ever built from strings or produced by a model.
"""

from __future__ import annotations

from typing import Final

READ_QUERIES: Final[dict[str, str]] = {
    "health.ping": "RETURN 1 AS ok",
    "customer.graph": """
        MATCH (c:Customer {institution_id: $institution_id, customer_id: $customer_id})
        OPTIONAL MATCH (c)-[r:HOLDS]->(p:Product {institution_id: $institution_id})
        RETURN c {.customer_id, .display_name, .segment, .synthetic} AS customer,
               collect(CASE WHEN p IS NULL THEN NULL ELSE
                   p {.product_id, .product_type, .currency, .opened_on, .status} END) AS products
    """,
    "schema.constraints": "SHOW CONSTRAINTS YIELD name RETURN name ORDER BY name",
    "migrations.applied": """
        MATCH (m:FinwovenMigration)
        RETURN m.version AS version, m.checksum AS checksum ORDER BY version
    """,
}

WRITE_QUERIES: Final[dict[str, str]] = {
    # Returns created=true only the first time an event is seen: the idempotency gate.
    "event.claim": """
        MERGE (e:AppliedEvent {event_id: $event_id})
        ON CREATE SET e.institution_id = $institution_id, e.event_type = $event_type,
                      e.applied_at = datetime(), e.created = true
        ON MATCH SET e.created = false
        WITH e, e.created AS created
        REMOVE e.created
        RETURN created
    """,
    "customer.upsert": """
        MERGE (c:Customer:SYNTHETIC {institution_id: $institution_id, customer_id: $customer_id})
        SET c.display_name = $display_name, c.segment = $segment, c.synthetic = true,
            c.source_event_id = $event_id
    """,
    "product.upsert": """
        MATCH (c:Customer {institution_id: $institution_id, customer_id: $customer_id})
        MERGE (p:Product:SYNTHETIC {institution_id: $institution_id, product_id: $product_id})
        SET p.product_type = $product_type, p.currency = $currency, p.opened_on = $opened_on,
            p.status = $status, p.synthetic = true, p.source_event_id = $event_id
        MERGE (c)-[h:HOLDS]->(p)
        SET h.source_event_id = $event_id
    """,
    "migrations.record": """
        MERGE (m:FinwovenMigration {version: $version})
        ON CREATE SET m.name = $name, m.applied_at = datetime(), m.checksum = $checksum
    """,
    "migrations.forget": """
        MATCH (m:FinwovenMigration {version: $version}) DELETE m
    """,
    "test.cleanup_institution": """
        MATCH (n {institution_id: $institution_id}) DETACH DELETE n
    """,
}


def read_query(name: str) -> str:
    try:
        return READ_QUERIES[name]
    except KeyError:
        raise PermissionError(f"query {name!r} is not an allowlisted read query") from None


def write_query(name: str) -> str:
    try:
        return WRITE_QUERIES[name]
    except KeyError:
        raise PermissionError(f"query {name!r} is not an allowlisted write query") from None
