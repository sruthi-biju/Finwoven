"""The only place Cypher lives (ADR-018). Every query is named, static and parameterised.

The API may run READ_QUERIES only, through read-access sessions. WRITE_QUERIES are used by the
worker alone. No Cypher is ever built from strings or produced by a model.
"""

from __future__ import annotations

from typing import Final

# Bitemporal interval properties set on every versioned relationship (handbook §5): valid time
# as dates, system time as UTC datetimes, both half-open; null end = open. A constant fragment,
# never input.
_INTERVAL = """h.version_id = i.version_id,
            h.valid_from = CASE WHEN i.valid_from IS NULL THEN NULL ELSE date(i.valid_from) END,
            h.valid_to = CASE WHEN i.valid_to IS NULL THEN NULL ELSE date(i.valid_to) END,
            h.system_from = datetime(i.system_from),
            h.system_to = CASE WHEN i.system_to IS NULL THEN NULL ELSE datetime(i.system_to) END,
            h.source_event_id = $event_id"""

# Relationship types a party projection owns (rebuilt on every party.changed).
_PARTY_LINKS = (
    "HOLDS|HAS_COMPLAINT|ASSIGNED_TO|OWNS|DIRECTOR_OF|EMPLOYED_BY|MERGED_INTO|HAS_PROFILE_FACT"
    "|INTERESTED_IN|HAS_GOAL|HAS_PLAN"
)

_READ: dict[str, str] = {
    "health.ping": "RETURN 1 AS ok",
    # One party and its direct neighbours as of (valid_at, known_at): only relationship
    # versions whose valid interval contains $valid_at and whose system interval contains
    # $known_at. Parties merged into it at $known_at contribute their neighbours (with `via`).
    # Bounded: at most $limit neighbours, plus the total so callers can say it was cut.
    "party.graph": """
        MATCH (p:Party {institution_id: $institution_id, party_key: $party_key})
        OPTIONAL MATCH (m:Party {institution_id: $institution_id})-[mr:MERGED_INTO]->(p)
        WHERE mr.system_from <= $known_at AND (mr.system_to IS NULL OR mr.system_to > $known_at)
        WITH p, [p] + collect(DISTINCT m) AS sources
        UNWIND sources AS s
        OPTIONAL MATCH (s)-[r:__PARTY_LINKS__]->(n)
        WHERE n.institution_id = $institution_id
          AND (s = p OR type(r) <> 'MERGED_INTO')
          AND (r.valid_from IS NULL OR r.valid_from <= $valid_at)
          AND (r.valid_to IS NULL OR r.valid_to > $valid_at)
          AND r.system_from <= $known_at
          AND (r.system_to IS NULL OR r.system_to > $known_at)
        WITH p, s, r, n ORDER BY type(r), coalesce(n.key, n.party_key), s.party_key
        WITH p, collect(CASE WHEN n IS NULL THEN NULL ELSE {
                   rel: type(r), role: r.role, share_bps: r.share_bps,
                   valid_from: r.valid_from, valid_to: r.valid_to,
                   via: CASE WHEN s = p THEN NULL ELSE s.party_key END,
                   labels: labels(n),
                   node: n {.key, .party_key, .display_name, .kind, .type, .currency,
                            .status, .opened_on, .product_code, .severity, .amount_minor,
                            .verification_status, .label, .goal_key}
               } END) AS neighbours
        RETURN p {.party_id, .party_key, .kind, .display_name, .segment, .status,
                  .synthetic} AS party,
               neighbours[..$limit] AS neighbours, size(neighbours) AS total
    """,
    # Graph reconciliation (worker.rebuild): parties and relationship versions per type.
    "reconcile.party_count": """
        MATCH (p:Party {institution_id: $institution_id}) RETURN count(p) AS n
    """,
    "reconcile.edge_counts": """
        MATCH (:Party {institution_id: $institution_id})-[r:__PARTY_LINKS__]->()
        RETURN type(r) AS rel, count(r) AS n
    """,
    # Tests only: every projected relationship of one institution, for rebuild comparisons.
    "test.snapshot_institution": """
        MATCH (p:Party {institution_id: $institution_id})-[r:__PARTY_LINKS__]->(n)
        RETURN p.party_id AS party, type(r) AS rel, r.version_id AS version_id,
               coalesce(n.party_id, n.account_id, n.loan_id, n.card_id, n.policy_key,
                        n.holding_key, n.complaint_id, n.rm_id, n.key,
                        toString(n.version_id)) AS target,
               toString(r.valid_from) AS valid_from, toString(r.valid_to) AS valid_to,
               toString(r.system_from) AS system_from, toString(r.system_to) AS system_to,
               r.role AS role, r.share_bps AS share_bps
        ORDER BY party, rel, target, version_id, system_from
    """,
    "schema.constraints": "SHOW CONSTRAINTS YIELD name RETURN name ORDER BY name",
    "migrations.applied": """
        MATCH (m:FinwovenMigration)
        RETURN m.version AS version, m.checksum AS checksum ORDER BY version
    """,
}

_WRITE: dict[str, str] = {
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
              -[r:__PARTY_LINKS__]->()
        DELETE r
    """,
    "party.attach_accounts": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (a:Account {institution_id: $institution_id, account_id: i.id})
        SET a:SYNTHETIC, a.key = i.key, a.type = i.type, a.currency = i.currency,
            a.status = i.status, a.opened_on = i.opened_on, a.product_code = i.product_code,
            a.source_event_id = $event_id
        CREATE (p)-[h:HOLDS]->(a)
        SET h.role = i.role, __INTERVAL__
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
        CREATE (p)-[h:HOLDS]->(l)
        SET h.role = i.role, __INTERVAL__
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
        CREATE (p)-[h:HOLDS]->(c)
        SET h.role = i.role, __INTERVAL__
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
        CREATE (p)-[h:HOLDS]->(x)
        SET h.role = i.role, __INTERVAL__
    """,
    "party.attach_wealth": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (w:WealthHolding {institution_id: $institution_id, holding_key: i.id})
        SET w:SYNTHETIC, w.key = i.key, w.type = i.type, w.currency = i.currency,
            w.status = i.status, w.opened_on = i.opened_on,
            w.instrument_ref = i.instrument_ref, w.source_event_id = $event_id
        CREATE (p)-[h:HOLDS]->(w)
        SET h.role = i.role, __INTERVAL__
    """,
    "party.attach_complaints": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (c:Complaint {institution_id: $institution_id, complaint_id: i.id})
        SET c:SYNTHETIC, c.key = i.key, c.type = i.type, c.severity = i.severity,
            c.status = i.status, c.opened_on = i.opened_on, c.source_event_id = $event_id
        CREATE (p)-[h:HAS_COMPLAINT]->(c)
        SET __INTERVAL__
    """,
    "party.attach_managers": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (m:RelationshipManager {institution_id: $institution_id, rm_id: i.id})
        SET m:SYNTHETIC, m.key = i.key, m.display_name = i.display_name,
            m.source_event_id = $event_id
        CREATE (p)-[h:ASSIGNED_TO]->(m)
        SET __INTERVAL__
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
            CREATE (p)-[h:OWNS]->(o)
            SET h.share_bps = i.share_bps, __INTERVAL__)
        FOREACH (_ IN CASE WHEN i.relation = 'DIRECTOR_OF' THEN [1] ELSE [] END |
            CREATE (p)-[h:DIRECTOR_OF]->(o)
            SET __INTERVAL__)
        FOREACH (_ IN CASE WHEN i.relation = 'EMPLOYED_BY' THEN [1] ELSE [] END |
            CREATE (p)-[h:EMPLOYED_BY]->(o)
            SET __INTERVAL__)
    """,
    # A merged party points at its survivor, one relationship per merge with the merge's system
    # interval (a split closes it). Lineage details stay in PostgreSQL.
    "party.attach_merged_into": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (o:Party {institution_id: $institution_id, party_id: i.id})
        ON CREATE SET o:SYNTHETIC, o.party_key = i.key, o.display_name = i.name,
                      o.kind = i.kind, o.synthetic = true
        CREATE (p)-[h:MERGED_INTO]->(o)
        SET __INTERVAL__
    """,
    # Profile facts are nodes (one per canonical version, ontology v0) linked by a
    # relationship that carries the same intervals, so the as-of filter is uniform.
    "party.attach_profile_facts": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (f:FinancialProfileFact {institution_id: $institution_id, version_id: i.version_id})
        SET f:SYNTHETIC, f.key = i.key, f.type = i.type, f.amount_minor = i.amount_minor,
            f.currency = i.currency, f.verification_status = i.verification_status,
            f.valid_from = date(i.valid_from),
            f.valid_to = CASE WHEN i.valid_to IS NULL THEN NULL ELSE date(i.valid_to) END,
            f.system_from = datetime(i.system_from),
            f.system_to = CASE WHEN i.system_to IS NULL THEN NULL ELSE datetime(i.system_to) END,
            f.source_event_id = $event_id
        CREATE (p)-[h:HAS_PROFILE_FACT]->(f)
        SET __INTERVAL__
    """,
    # Declared interest in a sector (wealth 5C). Sector nodes are shared research nodes; the
    # customer's reaction lives on the relationship (role = response), as-of filtered like the
    # rest. Reading starts from the party, so a sector node never leads to other customers.
    "party.attach_interests": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (s:Sector {institution_id: $institution_id, key: i.key})
        SET s:SYNTHETIC, s.display_name = i.name
        CREATE (p)-[h:INTERESTED_IN]->(s)
        SET __INTERVAL__, h.role = i.response, h.aspect = i.aspect
    """,
    # Investor goals (wealth 5A): one node per canonical version, like profile facts.
    "party.attach_goals": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (g:InvestorGoal {institution_id: $institution_id, version_id: i.version_id})
        SET g:SYNTHETIC, g.key = i.key, g.type = i.type, g.label = i.label,
            g.amount_minor = i.amount_minor, g.currency = i.currency,
            g.target_date = date(i.target_date), g.status = i.status,
            g.source_event_id = $event_id
        CREATE (p)-[h:HAS_GOAL]->(g)
        SET __INTERVAL__
    """,
    # RM plans (wealth 5E) and the goal version each was built on. ADDRESSES_GOAL is merged,
    # so re-projection does not duplicate it.
    "party.attach_plans": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
        UNWIND $items AS i
        MERGE (w:WealthPlan {institution_id: $institution_id, version_id: i.version_id})
        SET w:SYNTHETIC, w.key = i.key, w.goal_key = i.goal_key, w.status = i.status,
            w.type = 'wealth_plan', w.source_event_id = $event_id
        CREATE (p)-[h:HAS_PLAN]->(w)
        SET __INTERVAL__
        WITH w, i
        OPTIONAL MATCH (g:InvestorGoal {institution_id: $institution_id,
                                        version_id: i.goal_version})
        FOREACH (_ IN CASE WHEN g IS NULL THEN [] ELSE [1] END |
            MERGE (w)-[:ADDRESSES_GOAL]->(g))
    """,
    # Goal and plan nodes belong to one customer. Collected before the links are rebuilt; any
    # that no longer has a HAS_GOAL or HAS_PLAN link afterwards was erased in the canonical model
    # (Phase 6 erasure) and is deleted, with its ADDRESSES_GOAL links.
    "party.private_nodes": """
        MATCH (p:Party {institution_id: $institution_id, party_id: $party_id})
              -[:HAS_GOAL|HAS_PLAN]->(n)
        RETURN collect(DISTINCT elementId(n)) AS ids
    """,
    "party.drop_unlinked": """
        MATCH (n) WHERE elementId(n) IN $ids AND n.institution_id = $institution_id
              AND NOT ()-[:HAS_GOAL|HAS_PLAN]->(n)
        DETACH DELETE n
    """,
    "migrations.record": """
        MERGE (m:FinwovenMigration {version: $version})
        ON CREATE SET m.name = $name, m.applied_at = datetime(), m.checksum = $checksum
    """,
    "migrations.forget": """
        MATCH (m:FinwovenMigration {version: $version}) DELETE m
    """,
    # Rebuild: delete one institution's projected nodes in batches (the graph is rebuildable).
    "rebuild.delete_institution_batch": """
        MATCH (n {institution_id: $institution_id})
        WITH n LIMIT $batch
        DETACH DELETE n
        RETURN count(*) AS deleted
    """,
    # reset-dev: delete every institution's projected nodes (migration records have none).
    "reset.delete_projection_batch": """
        MATCH (n) WHERE n.institution_id IS NOT NULL
        WITH n LIMIT $batch
        DETACH DELETE n
        RETURN count(*) AS deleted
    """,
    "test.cleanup_institution": """
        MATCH (n {institution_id: $institution_id}) DETACH DELETE n
    """,
}


def _expand(queries: dict[str, str]) -> dict[str, str]:
    """Substitute the constant fragments; done once at import, never with input."""
    return {
        name: q.replace("__INTERVAL__", _INTERVAL).replace("__PARTY_LINKS__", _PARTY_LINKS)
        for name, q in queries.items()
    }


READ_QUERIES: Final[dict[str, str]] = _expand(_READ)
WRITE_QUERIES: Final[dict[str, str]] = _expand(_WRITE)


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
