// Ontology v0 (docs/ontology/ontology-v0.md): one uniqueness constraint per node label,
// keyed by (institution_id, <canonical id>) as in PostgreSQL. Community edition supports
// uniqueness constraints (each creates its backing index). Down: D0002__ontology_v0.cypher.

CREATE CONSTRAINT party_key IF NOT EXISTS
FOR (n:Party) REQUIRE (n.institution_id, n.party_id) IS UNIQUE;

CREATE CONSTRAINT relationship_manager_key IF NOT EXISTS
FOR (n:RelationshipManager) REQUIRE (n.institution_id, n.rm_id) IS UNIQUE;

CREATE CONSTRAINT account_key IF NOT EXISTS
FOR (n:Account) REQUIRE (n.institution_id, n.account_id) IS UNIQUE;

CREATE CONSTRAINT product_offering_key IF NOT EXISTS
FOR (n:ProductOffering) REQUIRE (n.institution_id, n.product_code) IS UNIQUE;

CREATE CONSTRAINT product_holding_key IF NOT EXISTS
FOR (n:ProductHolding) REQUIRE (n.institution_id, n.version_id) IS UNIQUE;

CREATE CONSTRAINT deposit_key IF NOT EXISTS
FOR (n:Deposit) REQUIRE (n.institution_id, n.account_id) IS UNIQUE;

CREATE CONSTRAINT loan_key IF NOT EXISTS
FOR (n:Loan) REQUIRE (n.institution_id, n.loan_id) IS UNIQUE;

CREATE CONSTRAINT card_key IF NOT EXISTS
FOR (n:Card) REQUIRE (n.institution_id, n.card_id) IS UNIQUE;

CREATE CONSTRAINT policy_key IF NOT EXISTS
FOR (n:Policy) REQUIRE (n.institution_id, n.policy_key) IS UNIQUE;

CREATE CONSTRAINT wealth_holding_key IF NOT EXISTS
FOR (n:WealthHolding) REQUIRE (n.institution_id, n.holding_key) IS UNIQUE;

CREATE CONSTRAINT complaint_key IF NOT EXISTS
FOR (n:Complaint) REQUIRE (n.institution_id, n.complaint_id) IS UNIQUE;

CREATE CONSTRAINT interaction_key IF NOT EXISTS
FOR (n:Interaction) REQUIRE (n.institution_id, n.interaction_key) IS UNIQUE;

CREATE CONSTRAINT financial_profile_fact_key IF NOT EXISTS
FOR (n:FinancialProfileFact) REQUIRE (n.institution_id, n.version_id) IS UNIQUE;

CREATE CONSTRAINT ownership_assertion_key IF NOT EXISTS
FOR (n:OwnershipAssertion) REQUIRE (n.institution_id, n.version_id) IS UNIQUE;
