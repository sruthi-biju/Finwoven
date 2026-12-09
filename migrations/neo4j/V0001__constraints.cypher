// Stable-identity constraints for the phase 0 projection (Neo4j Community supports these).
CREATE CONSTRAINT customer_key IF NOT EXISTS
FOR (c:Customer) REQUIRE (c.institution_id, c.customer_id) IS UNIQUE;

CREATE CONSTRAINT product_key IF NOT EXISTS
FOR (p:Product) REQUIRE (p.institution_id, p.product_id) IS UNIQUE;

CREATE CONSTRAINT applied_event_id IF NOT EXISTS
FOR (e:AppliedEvent) REQUIRE e.event_id IS UNIQUE;

CREATE CONSTRAINT finwoven_migration_version IF NOT EXISTS
FOR (m:FinwovenMigration) REQUIRE m.version IS UNIQUE;
