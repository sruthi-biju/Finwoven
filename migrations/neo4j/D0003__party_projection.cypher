// Down for V0003__party_projection.cypher. Restores the phase 0 constraints; the phase 0
// nodes themselves are not restored (the projection is rebuildable, ADR-002).

DROP INDEX party_business_key IF EXISTS;

CREATE CONSTRAINT customer_key IF NOT EXISTS
FOR (c:Customer) REQUIRE (c.institution_id, c.customer_id) IS UNIQUE;

CREATE CONSTRAINT product_key IF NOT EXISTS
FOR (p:Product) REQUIRE (p.institution_id, p.product_id) IS UNIQUE;
