// Down for V0001__constraints.cypher. finwoven_migration_version is the runner's own
// bookkeeping constraint and is never dropped.
DROP CONSTRAINT customer_key IF EXISTS;
DROP CONSTRAINT product_key IF EXISTS;
DROP CONSTRAINT applied_event_id IF EXISTS;
