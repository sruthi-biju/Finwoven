// Phase 1 party projection: retire the phase 0 Customer/Product projection (rebuilt from the
// canonical model by party.changed events) and index Party by its business key for lookups.
// Down: D0003__party_projection.cypher.

MATCH (n) WHERE n:Customer OR n:Product DETACH DELETE n;

DROP CONSTRAINT customer_key IF EXISTS;
DROP CONSTRAINT product_key IF EXISTS;

CREATE INDEX party_business_key IF NOT EXISTS
FOR (n:Party) ON (n.institution_id, n.party_key);
