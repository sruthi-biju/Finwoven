# Ontology v0 (Phase 1, CORE-01)

Source: SOLUTION_HANDBOOK.md §4 (ontology v0, data ownership), §5 (bitemporal rules).
Retail first; corporate relationships (OWNS, DIRECTOR_OF, EMPLOYED_BY) supported.
PostgreSQL is canonical; Neo4j is a rebuildable projection (ADR-002). All keys are namespaced by
`institution_id` (same property name in PostgreSQL and Neo4j; Neo4j constraints in
`migrations/neo4j/V0002__ontology_v0.cypher`).

## Time model
- **Bitemporal** (valid + system time, half-open, UTC system timestamps): financial profile
  facts, product holdings (account holders), RM assignments, deposit terms, card limits, wealth
  holdings, insurance policies, ownership assertions.
- **Event history with correction lineage** (immutable; corrections reference what they
  correct): transactions, loan repayments, interactions, CRM opportunities, complaint status.
- **Current + provenance**: parties, accounts, product offerings, relationship managers.
- Valid intervals of the current system version never overlap per fact key (enforced in
  PostgreSQL by partial EXCLUDE constraints).

## Nodes (Neo4j labels) and their canonical tables
| Label | Key | PostgreSQL table | Projected from phase |
|---|---|---|---|
| Party:Person / Party:Organization | party_id | party | 1 (current state) |
| RelationshipManager | rm_id | relationship_manager | 1 (current state) |
| Account | account_id | account | 1 (current state) |
| ProductOffering | product_code | product_offering | 1 |
| ProductHolding | version_id | account_holder (+ loan, card, policy, wealth) | 2 |
| Deposit | account_id | deposit_terms | 2 |
| Loan | loan_id | loan | 1 (current state) |
| Card | card_id | card | 1 (current state) |
| Policy | policy_key | insurance_policy | 1 (current state) |
| WealthHolding | holding_key | wealth_holding | 1 (current state) |
| Complaint | complaint_id | complaint | 1 (current state) |
| Interaction | interaction_key | interaction | 2 |
| FinancialProfileFact (typed, e.g. IncomeFact) | version_id | financial_profile_fact | 2 |
| OwnershipAssertion | version_id | ownership_assertion | 2 |
| Signal, Insight, EvidenceReference | — | (Phase 3) | 3 |

Transactions stay in PostgreSQL; the graph gets references and aggregates only (handbook §4).

**Phase 1 projection (S7).** Ingestion writes one `party.changed` outbox event per changed party
in the same transaction as the canonical rows. The worker reads that party's current state
(latest system version whose valid interval contains today) and rebuilds the party's outgoing
edges, so replays and duplicate events converge on the same subgraph. Phase 0's Customer and
Product nodes are retired by Neo4j migration V0003; PostgreSQL migration 0004 drops
`synthetic_customer`.

## Relationships
| Type | From → To | Notes |
|---|---|---|
| HOLDS | Party → Account / Loan / Card / Policy / WealthHolding | role (primary, joint, authorized_signatory, borrower, cardholder, policyholder, investor) and valid_from on the edge |
| INSTANCE_OF | Account / Loan / Card → ProductOffering | policies carry no product code in the simulated feeds |
| HAS_PROFILE_FACT | Party → FinancialProfileFact | bitemporal fact node |
| HAS_COMPLAINT | Party → Complaint | |
| HAD_INTERACTION | Party → Interaction | |
| ASSIGNED_TO | Party → RelationshipManager | valid interval on the edge |
| OWNS / DIRECTOR_OF / EMPLOYED_BY | Party → Organization | Phase 1 projects verified current assertions only (OWNS carries share_bps); reified OwnershipAssertion in Phase 2 |
| SUPPORTED_BY, HAS_SIGNAL, HAS_INSIGHT | | Phase 3 |

Never infer family relationships from transactions. Corporate ownership needs a verified source
(`verification_status = verified`) before it is treated as fact.

## Source systems and identity (Phase 1 scope)
Each synthetic source system has its own customer key. Phase 1 links a source record to a
party only through (a) the enterprise customer ID (CIF) issued by core banking, or (b) a
**verified** cross-reference row from the `xref` feed (handbook §4 identity step 1). Unverified,
missing or conflicting links become data-quality issues for Phase 2's identity resolution;
nothing is merged by name.

| Source system | Records | Customer key |
|---|---|---|
| core_banking | party, account, account_holder, balance_snapshot, deposit_terms, transaction, rm, rm_assignment, profile_fact | CIF |
| loans | loan, loan_schedule_item, loan_repayment | loans borrower key → xref |
| cards | card, card_limit, card_statement | cardholder key → xref |
| wealth | wealth_holding (units and cost basis only, no prices) | investor key → xref |
| insurance | insurance_policy | policyholder key → xref |
| crm | interaction, crm_opportunity | CIF |
| complaints | complaint, complaint_status | complainant key → xref |
| xref | cross_reference | — |
| registry | organization party, ownership_assertion | registry key = CIF for organizations |

Contracts: `backend/app/ingestion/contracts.py`; JSON Schemas: `docs/contracts/`.
