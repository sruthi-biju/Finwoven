"""The only place Cypher lives (ADR-018). Every query is named, static and parameterised.

The API may run READ_QUERIES only, through read-access sessions. WRITE_QUERIES are used by the
worker alone. No Cypher is ever built from strings or produced by a model.
"""

from __future__ import annotations

from typing import Final

READ_QUERIES: Final[dict[str, str]] = {
    "health.ping": "RETURN 1 AS ok",
    # One party and its direct neighbours (holdings, complaints, managers, related parties).
    "party.graph": """
        MATCH (p:Party {institution_id: $institution_id, party_key: $party_key})
        OPTIONAL MATCH
            (p)-[r:HOLDS|HAS_COMPLAINT|ASSIGNED_TO|OWNS|DIRECTOR_OF|EMPLOYED_BY|MERGED_INTO]->(n)
        WHERE n.institution_id = $institution_id
        WITH p, r, n ORDER BY type(r), coalesce(n.key, n.party_key)
        RETURN p {.party_id, .party_key, .kind, .display_name, .segment, .status,
                  .synthetic} AS party,
               collect(CASE WHEN n IS NULL THEN NULL ELSE {
                   rel: type(r), role: r.role, share_bps: r.share_bps,
                   labels: labels(n),
                   node: n {.key, .party_key, .display_name, .kind, .type, .currency,
                            .status, .opened_on, .product_code, .severity}
               } END) AS neighbours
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
    # Party projection (party.changed). The party's outgoing edges are rebuilt from the
    # canonical model on every event, so a replay converges on the same graph.
    "party.upsert": """
        MERGE (p:Party {institution_id: $institution_id, party_id: $party_id})
        SET p:SYNTHETIC, p.party_key = $party_key, p.kind = $kind,
            p.display_name = $display_name, p.segment = $segment, p.status = $status,
            p.synthetic = true, p.source_event_id = $event_id
        FOREACH (_ IN CASE WHEN $kind = 'person' THEN [1] ELSE [] END | SET p:Person)
        FOREACH (_ IN CASE WHEN $kind = 'organization' THEN [1] ELSE [] END | SET p:Organization)
    """,
    "party.clear_links": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
              -[r:HOLDS|HAS_COMPLAINT|ASSIGNED_TO|OWNS|DIRECTOR_OF|EMPLOYED_BY|MERGED_INTO]->()
        DELETE r
    """,
    "party.attach_accounts": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (a:Account {institution_id: $institution_id, account_id: i.id})
        SET a:SYNTHETIC, a.key = i.key, a.type = i.type, a.currency = i.currency,
            a.status = i.status, a.opened_on = i.opened_on, a.product_code = i.product_code,
            a.source_event_id = $event_id
        MERGE (p)-[h:HOLDS]->(a)
        SET h.role = i.role, h.valid_from = i.valid_from, h.source_event_id = $event_id
        WITH a, i WHERE i.product_code IS NOT NULL
        MERGE (o:ProductOffering {institution_id: $institution_id, product_code: i.product_code})
        MERGE (a)-[:INSTANCE_OF]->(o)
    """,
    "party.attach_loans": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (l:Loan {institution_id: $institution_id, loan_id: i.id})
        SET l:SYNTHETIC, l.key = i.key, l.type = i.type, l.currency = i.currency,
            l.status = i.status, l.opened_on = i.opened_on, l.product_code = i.product_code,
            l.source_event_id = $event_id
        MERGE (p)-[h:HOLDS]->(l)
        SET h.role = i.role, h.valid_from = i.valid_from, h.source_event_id = $event_id
        WITH l, i WHERE i.product_code IS NOT NULL
        MERGE (o:ProductOffering {institution_id: $institution_id, product_code: i.product_code})
        MERGE (l)-[:INSTANCE_OF]->(o)
    """,
    "party.attach_cards": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (c:Card {institution_id: $institution_id, card_id: i.id})
        SET c:SYNTHETIC, c.key = i.key, c.type = i.type, c.currency = i.currency,
            c.status = i.status, c.opened_on = i.opened_on, c.product_code = i.product_code,
            c.source_event_id = $event_id
        MERGE (p)-[h:HOLDS]->(c)
        SET h.role = i.role, h.valid_from = i.valid_from, h.source_event_id = $event_id
        WITH c, i WHERE i.product_code IS NOT NULL
        MERGE (o:ProductOffering {institution_id: $institution_id, product_code: i.product_code})
        MERGE (c)-[:INSTANCE_OF]->(o)
    """,
    "party.attach_policies": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (x:Policy {institution_id: $institution_id, policy_key: i.id})
        SET x:SYNTHETIC, x.key = i.key, x.type = i.type, x.currency = i.currency,
            x.status = i.status, x.opened_on = i.opened_on, x.source_event_id = $event_id
        MERGE (p)-[h:HOLDS]->(x)
        SET h.role = i.role, h.valid_from = i.valid_from, h.source_event_id = $event_id
    """,
    "party.attach_wealth": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (w:WealthHolding {institution_id: $institution_id, holding_key: i.id})
        SET w:SYNTHETIC, w.key = i.key, w.type = i.type, w.currency = i.currency,
            w.status = i.status, w.opened_on = i.opened_on,
            w.instrument_ref = i.instrument_ref, w.source_event_id = $event_id
        MERGE (p)-[h:HOLDS]->(w)
        SET h.role = i.role, h.valid_from = i.valid_from, h.source_event_id = $event_id
    """,
    "party.attach_complaints": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (c:Complaint {institution_id: $institution_id, complaint_id: i.id})
        SET c:SYNTHETIC, c.key = i.key, c.type = i.type, c.severity = i.severity,
            c.status = i.status, c.opened_on = i.opened_on, c.source_event_id = $event_id
        MERGE (p)-[h:HAS_COMPLAINT]->(c)
        SET h.source_event_id = $event_id
    """,
    "party.attach_managers": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (m:RelationshipManager {institution_id: $institution_id, rm_id: i.id})
        SET m:SYNTHETIC, m.key = i.key, m.display_name = i.display_name,
            m.source_event_id = $event_id
        MERGE (p)-[h:ASSIGNED_TO]->(m)
        SET h.valid_from = i.valid_from, h.source_event_id = $event_id
    """,
    # Only verified assertions arrive here (ontology v0: unverified ownership is not fact).
    # The related party may not be projected yet: its own party.changed event fills it in.
    "party.attach_relations": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (o:Party {institution_id: $institution_id, party_id: i.id})
        ON CREATE SET o:SYNTHETIC, o.party_key = i.key, o.display_name = i.name,
                      o.kind = i.kind, o.synthetic = true
        FOREACH (_ IN CASE WHEN i.relation = 'OWNS' THEN [1] ELSE [] END |
            MERGE (p)-[h:OWNS]->(o)
            SET h.share_bps = i.share_bps, h.valid_from = i.valid_from,
                h.source_event_id = $event_id)
        FOREACH (_ IN CASE WHEN i.relation = 'DIRECTOR_OF' THEN [1] ELSE [] END |
            MERGE (p)-[h:DIRECTOR_OF]->(o)
            SET h.valid_from = i.valid_from, h.source_event_id = $event_id)
        FOREACH (_ IN CASE WHEN i.relation = 'EMPLOYED_BY' THEN [1] ELSE [] END |
            MERGE (p)-[h:EMPLOYED_BY]->(o)
            SET h.valid_from = i.valid_from, h.source_event_id = $event_id)
    """,
    # A merged party points at its survivor (merge lineage stays in PostgreSQL).
    "party.attach_merged_into": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (o:Party {institution_id: $institution_id, party_id: i.id})
        ON CREATE SET o:SYNTHETIC, o.party_key = i.key, o.display_name = i.name,
                      o.kind = i.kind, o.synthetic = true
        MERGE (p)-[h:MERGED_INTO]->(o)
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
