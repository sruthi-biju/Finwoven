# Phase 1 plan: ontology and data contracts (CORE-01)

Status: PLANNED (2026-12-09). Owner said "start phase 1" on 2026-12-09.
Sources: BUILD_PROMPTS.md Phase 1; SOLUTION_HANDBOOK.md §4 (data design, ontology v0, identity
resolution), §5 (bitemporal rules), §6 (event envelope), §7 (simulation plan); CLAUDE.md.

## Goal and exit criterion
Every CORE-01 source (customer master, accounts, deposits, loans, cards, wealth holdings,
insurance, transactions, interactions, complaints, CRM) has a written data contract, a canonical
PostgreSQL schema with provenance, and synthetic source data from a coherent lifecycle simulator.
Exit: source reconciliation tests pass (handbook §15 / BUILD_PROMPTS Phase 1).

## Not in Phase 1 (so nothing is half-done)
- Probabilistic identity matching, merge/split lineage, review queue: Phase 2. Phase 1 links
  source records to a party only through the trusted enterprise customer ID or a verified
  cross-reference (handbook §4 identity step 1); anything else is parked as a data-quality issue.
- The temporal correction service and full graph projection of every entity: Phase 2. Phase 1
  creates the bitemporal columns and constraints and keeps the Phase 0 demo working on the new
  tables (current state only).
- Signals, insights, scoring: Phase 3. Wealth module tables: Phase 5.

## Design
### Source landing (handbook §6 envelope)
`source_record`: institution_id, source_system, source_record_id, source_version, entity_type,
entity_key, event_type, schema_version, effective_at, source_emitted_at, received_at,
source_sequence, payload (jsonb), payload_sha256, ingest_status, correlation_id.
Unique (institution_id, source_system, source_record_id, source_version): replay-safe.
Payloads never go to logs.

### Canonical tables (all with institution_id, RLS FORCE, provenance columns)
Provenance on every row: source_system, source_record_id, source_version, ingested_at (UTC).
| Area | Tables | Time model |
|---|---|---|
| Parties | party (person/organization), party_identifier (source keys, verified flag) | current + history via identifier rows |
| Relationship managers | relationship_manager, rm_assignment | bitemporal |
| Products | product_offering (catalogue), account, account_holder (joint holders, roles) | holdings bitemporal |
| Deposits | deposit_terms (term deposit rate, maturity) | bitemporal |
| Loans | loan_terms, loan_schedule_item, loan_repayment | terms bitemporal; repayments are events |
| Cards | card (masked, no PAN), card_limit | limit bitemporal |
| Wealth | wealth_holding (instrument reference, units as exact decimal) | bitemporal |
| Insurance | insurance_policy | bitemporal |
| Transactions | txn (event history: corrects/reverses links, no deletes) | event + correction lineage |
| Interactions / CRM | interaction, crm_opportunity | event history |
| Complaints | complaint, complaint_status_event | event history |
| Profile facts | financial_profile_fact (income etc., verification status) | bitemporal |
| Corporate | ownership_assertion (OWNS, DIRECTOR_OF, EMPLOYED_BY), reified with provenance | bitemporal |
| Quality | data_quality_issue (rule, severity, source record, status) | append + status |
| Money | currency (ISO 4217), fx_rate (dated; schema only, see below) | dated |

Bitemporal rows carry valid_from/valid_to (half-open, date or timestamptz per source semantics)
and system_from/system_to (timestamptz UTC). Non-overlap of current valid intervals per fact key
is enforced in PostgreSQL with partial EXCLUDE constraints (btree_gist extension, proposed
ADR-029), because unique constraints cannot prevent overlap (handbook §5).

Money is bigint minor units plus ISO currency everywhere. Joint accounts are one account with
several holders, so portfolio totals never double count (handbook §4).

### Ontology v0 (handbook §4) in Neo4j
Constraints and indexes for Party (Person/Organization), Account, ProductOffering,
ProductHolding, Loan, Deposit, Card, Policy, WealthHolding, Complaint, Interaction,
FinancialProfileFact, OwnershipAssertion, RelationshipManager, keyed by (institutionId, id).
Migrations get matching down scripts and up/down tests. Signal/Insight/EvidenceReference
constraints arrive with Phase 3.

### Lifecycle simulator (handbook §7)
Seeded NumPy + Faker (en_IN) state machines: onboarding, salary and income changes, deposits
and maturities, loan disbursement and repayment (with missed payments), card spend, insurance
renewals, wealth purchases and redemptions, interactions, complaints and their resolution,
RM assignment changes, corporate ownership and directorships.
- Several source systems with their own keys (core banking, cards, loans, wealth, insurance,
  CRM, complaints) and a cross-reference feed.
- Deliberate data-quality cases at configurable rates: late-arriving records, corrections
  (including back-dated income corrections like handbook §5's salary example), duplicate source
  IDs, conflicting values between sources, missing fields, orphan references, unknown currency.
- Ground truth (true party for every source record, injected defects and their kind) written to
  a separate schema `sim_truth` that the app and worker roles cannot read.
- Scales: `tiny` for tests; `standard` = handbook start size (1,000 retail, 100 corporate,
  12 months, 100k-300k transactions) for `dev.py seed`; `benchmark` = 10k/1k/36 months
  documented but not run in CI.
- No demographic-to-risk mapping. Gender is not generated in Phase 1 (nothing uses it yet).

### Ingestion
Contracts are typed Pydantic models per source (also exported as JSON Schema to
docs/contracts/). Ingestion validates each source_record against its contract, then writes
canonical rows and the outbox event in one transaction. Invalid, orphan or ambiguous records
become data_quality_issue rows instead of guesses. Idempotent on the source_record key.

### Reconciliation (exit criterion)
`dev.py reconcile` and tests check, per institution:
1. Every source record is either loaded or has a data-quality issue (counts per source match).
2. Account balance = opening balance + sum of posted transactions, per currency.
3. Loan outstanding = principal - sum of principal repaid; schedule totals match terms.
4. Deposits: maturity value follows the stated terms; matured deposits are closed.
5. No current overlapping valid intervals for any bitemporal fact key.
6. Referential integrity across sources (no orphan holder, card, policy or holding).
7. Injected defects are detected (compared against sim_truth): precision and recall reported for
   each defect kind, on synthetic data only.
8. Nothing sums money across different currencies.

## Slices (one commit each, one PR for the phase)
S1 ontology v0 doc + contracts; S2 PostgreSQL migration 0003 (+ down, tests, RLS);
S3 Neo4j V0002 constraints (+ down, tests); S4 simulator; S5 ingestion + data-quality issues;
S6 reconciliation + `dev.py reconcile`; S7 customer list/graph on the new model (retire
synthetic_customer with a reversible migration); S8 docs, status, ADRs, PR.

## Choices made in this plan (flag any you disagree with)
- FX: the fx_rate table is created but no rates are loaded. Rates would be fabricated prices,
  which the project rules forbid; totals stay per currency until a licensed rate source is chosen.
- Most synthetic data is INR, with a small share of USD accounts so multi-currency handling is
  tested.
- Phase 0's `synthetic_customer` table is replaced by `party` + `account` (synthetic dev data only).

## Owner decision: reference datasets (2026-12-09)
After the licence review (docs/data-sources/reference-datasets.md) the owner chose
**UCI Bank Marketing + IBM AML only**. The simulator derives aggregate parameters from those two
(cited, derivation script committed, raw data never committed). CFPB, GLEIF and Berka are not used.
All other distributions are documented hand-set values.
