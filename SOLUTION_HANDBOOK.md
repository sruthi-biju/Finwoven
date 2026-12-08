# Financial Relationship Intelligence Platform
## Implementation handbook — v0.2.2
**Date:** 8 December 2026 | **Status:** Recommended architecture baseline; implementation and enterprise approval pending

**Change log.** v0.2.2 (8 Dec 2026): Amendment A2, review hardening approved by the project owner (ADR-010, 011, 013, 015–020); see §15.2. Requirements and gates unchanged. v0.2.1 (8 Dec 2026): Amendment A1, local-first development (ADR-014), requested by the project owner. Initial development runs PostgreSQL and Neo4j as native local services, the backend in a Python venv, FastAPI and the worker as native processes and the frontend with Vite; no Docker, Compose, Kubernetes or cloud. Requirements, gates and governance are unchanged. Edits: §2 Simplify, §3 Ops, §12, §13, §15, new §15.1.

## 1. Purpose and scope
Unify fragmented customer master, accounts, loans, deposits, cards, wealth, insurance, transactions, complaints and CRM records into a living customer knowledge graph. Enable relationship managers (RMs) and authorized AI agents to discover cross-sell opportunities, churn indicators and customer needs with evidence and appropriate controls.

This is an internal banking decision-support application, not a core banking replacement, autonomous financial adviser or transaction execution platform. Retail banking is the first vertical; corporate relationships are supported in the ontology and expanded after retail workflows work. An investment ecosystem module for companies such as Temasek is explicitly deferred; it must not assume access to portfolio companies' personal customer data.

The original banking requirements are mandatory P0 release gates. Behavioral Wealth Intelligence is a committed additional P1 module (Section 18), using the same architecture and independent feature flags.

### Requirement traceability
| Requirement | Implementation | Acceptance evidence |
|---|---|---|
| Customer master, accounts, loans, deposits, cards, insurance, wealth, transactions, interactions, complaints and CRM | Canonical schemas, source adapters and graph relationships | Each source represented and reconciled in an end-to-end test |
| Fragmented records | Connectors, canonical schema, identity mapping | One customer linked to all authorized source records |
| Complete relationship | Customer 360 and typed graph | Reconciled balances and product holdings |
| Cross-sell | Product matching and policy engine | Evidence-backed eligible candidates; unsuitable candidates blocked |
| Churn risk | Transparent behavioral indicators | Reproducible flags and alternative explanations |
| Customer needs | Explicit CRM needs and inferred signals | Clearly separated facts and hypotheses |
| RM access | Portfolio dashboard, customer detail, action queue | End-to-end RM workflow |
| AI agent access | Scoped tools and grounded explanations | Authorized retrieval, source references, abstention |

## 2. Architectural decisions
- **Keep:** Neo4j living graph, selective bitemporality, PostgreSQL, Obsidian-inspired Cytoscape.js graph explorer, governed AI tool access, evidence-linked decisions.
- **Simplify:** local-first native development (A1, no containers until a deployment ADR); modular FastAPI monolith plus one worker; PostgreSQL transactional outbox; scheduled and event-driven processing; deterministic engines before LLM inference; PostgreSQL full-text search first, pgvector only when semantic retrieval is useful.
- **Defer:** Kafka, Kubernetes, Redis, separate vector DB, ClickHouse, graph data science platform, independent LLM agents, 3D graphs, Temasek-style institutional investment module and external customer contact automation.
- **Do not compromise:** current authorization, auditability, historical correctness, identity accuracy, policy checks, backup/restore and evidence provenance.

```mermaid
flowchart TD
  S[Banking source adapters / synthetic source feeds] --> I[Validate and resolve identities]
  I --> P[(PostgreSQL canonical records and outbox)]
  P --> W[Background worker: replayable events and aggregates]
  W --> G[(Neo4j living temporal graph)]
  W --> E[Deterministic intelligence engines]
  G --> E
  E --> P
  P --> A[FastAPI modular application]
  G --> A
  A --> T[Governed AI tools and LLM adapter]
  T --> A
  A --> U[React: Customer 360, graph, copilot, action queue]
```
PostgreSQL is the local canonical ingestion/event and decision store; upstream banking systems remain authoritative for their own facts. Neo4j is a rebuildable connected projection, not a second independent system of record. The API exposes projection freshness and never implies cross-database atomicity.

## 3. Technology baseline
| Layer | Choice |
|---|---|
| Web | React, TypeScript, Tailwind, Cytoscape.js; shadcn/ui components, TanStack Table, react-hook-form + zod, client generated from OpenAPI (A2) |
| API | Python, async-first FastAPI, Pydantic, SQLAlchemy, Alembic, official Neo4j driver; RFC 9457 problem details; uv-managed environment with one cross-platform lockfile (A2) |
| Data | PostgreSQL; Neo4j Community for development; pgvector optional |
| Worker | Python process, PostgreSQL job/outbox tables, scheduled jobs |
| Identity | Enterprise OIDC; local password provider with synthetic accounts, Argon2id hashes and server-side cookie sessions with CSRF protection behind an identity-provider interface; short-lived bearer tokens only for tests and scoped machine clients (A2) |
| AI | Provider adapter, typed tools, structured outputs; simple orchestration first; LangGraph only if branching/recovery demands it |
| Models | Approved compact tool-capable LLM chosen by evaluation; optional local BGE-M3 embeddings for notes |
| Intelligence | SQL/Python rules; scikit-learn or gradient boosting only after appropriate labels |
| Ops | Local-first (A1): native PostgreSQL and Neo4j services, Python venv, native FastAPI/worker processes, Vite; per-platform install/start/stop/DB-init scripts; git-ignored .env; structured logs, metrics, health checks, encrypted backups. Containers and production infrastructure chosen by later ADR after pilot |
| Testing | pytest, Playwright, load testing with Locust or k6 |
Pin tested dependency and image versions; no floating latest tags in releases. Use supported model versions and configurable providers.

## 4. Data design and ownership
| PostgreSQL | Neo4j |
|---|---|
| source_records, identity_mappings, customer/account/product tables | Stable Party, Account, Product, Organization identities |
| transactions, balances, repayment records, monthly features | Ownership, employment, membership, authorized business relationships |
| interactions, complaints, consent and policy history | Selected versioned financial facts and relationship assertions |
| outbox, job leases, checkpoints, processing errors | Relevant event references and derived signal references |
| insight_evidence, decisions, action tasks, audit records | Traversable evidence links and temporal views |
| optional note chunks and embeddings | No raw bulk transaction replication or unrestricted note copies |

Money: integer minor units or exact decimal plus ISO currency; never binary float. Do not sum different currencies without explicit dated FX rates. All timestamps timezone-aware UTC; business-effective dates retain source semantics. Stable IDs include institution namespace; source keys map to canonical identity. Joint holdings must not double count portfolio totals.

### Ontology v0
Nodes: Party (Person/Organization), Account, ProductOffering, ProductHolding, Loan, Deposit, Card, Policy, WealthHolding, Complaint, Interaction, FinancialProfileFact, OwnershipAssertion, Signal, Insight, EvidenceReference, RelationshipManager.
Relationships: HOLDS, INSTANCE_OF, HAS_ACCOUNT, HAS_PROFILE_FACT, HAS_COMPLAINT, HAD_INTERACTION, ASSIGNED_TO, EMPLOYED_BY, OWNS, DIRECTOR_OF, SUPPORTED_BY, HAS_SIGNAL, HAS_INSIGHT. Reify ownership and other complex facts when provenance or multiple versions require identity. Never infer family relationships from transactions alone. Corporate ownership needs verified source and access boundaries.

### Identity resolution
1. Exact trusted enterprise customer ID or verified cross-reference; normalize source identifiers.
2. Candidate matching using approved attributes, with conservative thresholds calibrated on labeled test cases.
3. Ambiguous links go to review; no automatic name-only merges.
4. Preserve mapping history and merge/split lineage. Corrections trigger projection rebuild and affected insight invalidation.
5. Enforce tenant and entitlement scope before candidate retrieval or graph expansion.

## 5. Living bitemporal graph
Valid time = when the assertion applies in the business world. System time = when the application committed that knowledge. Source event time and ingestion time are separate metadata. Use half-open intervals [from,to); null end means open. For each authoritative fact key, visible valid intervals must not overlap at any given system snapshot. Conflicting unverified assertions can coexist but must not be presented as resolved truth.

Versioned properties: fact_id, version_id, subject_id, attribute/type, value, valid_from, valid_to, system_from, system_to, source_system, source_record_id, event_id, provenance, verification status. Use typed fact labels and typed date/datetime properties. Version attributes and relationships, not entire customer subgraphs. Protect concurrent updates with per-fact serialization and transaction checks; unique constraints alone do not prevent interval overlap.

Example: salary 12 lakh known from January; verified on July 15 that salary became 18 lakh June 1. Close old system version July 15; add corrected January–June and June onward valid intervals with system_from July 15. Query June 20 as known June 20 = 12 lakh; as known July 20 = 18 lakh.

```cypher
MATCH (c:Party {institutionId: $institutionId, partyId: $partyId})-[:HAS_PROFILE_FACT]->(f:IncomeFact)
WHERE f.validFrom <= date($validDate)
  AND (f.validTo IS NULL OR date($validDate) < f.validTo)
  AND f.systemFrom <= datetime($knownAt)
  AND (f.systemTo IS NULL OR datetime($knownAt) < f.systemTo)
RETURN f.amountMinor, f.currency, f.sourceRecordId, f.versionId
```
Illustrative internal query only; service must first authorize party and field access. Historical queries apply current access policy, not historical permissions. A historical graph traversal must constrain all time-varying nodes and edges; reconstruct the evidence cutoff across SQL and graph. Index stable IDs and common temporal lookup keys; benchmark actual plans. Current-state queries may use indexed current projections; avoid global snapshots.

Bitemporal: financial profiles, product holdings, ownership, decision-relevant policies and consent history. Event history: transactions and CRM interactions with correction lineage. Versioned immutable logical decision records (subject to approved retention/deletion) include input evidence versions, rules/model/prompt versions, valid/system cutoff, action and reviewer. UI preferences and telemetry need no bitemporality.

## 6. Event pipeline and consistency
Envelope: event_id, institution_id, source, source_record_id, entity_key, event_type, schema_version, effective_at, source_emitted_at, received_at, source_sequence (if available), payload/hash and correlation_id. No sensitive payload in operational logs.

Canonical update and outbox insert in one PostgreSQL transaction. Worker claims jobs with leases / SKIP LOCKED, applies idempotent graph updates using event IDs and source versions, then acknowledges. Crash after graph commit before acknowledgment must be safe to replay. Retry transient errors with backoff; quarantine permanent errors. Track ordering per aggregate; late data goes through temporal correction logic rather than last-write-wins. Reconcile graph checkpoint and canonical data; provide rebuild and replay tooling. Avoid relying on exactly-once delivery across stores.

Urgent complaint/product closure: targeted update. Routine transactions: persist and aggregate hourly/daily. Maturity checks: daily. Recompute only affected subjects; debounce repeated changes. Mark insights stale when evidence changes. Display source and graph freshness; block critical recommendations if required data is stale or unavailable.

## 7. Data simulation plan
Start with 1,000 retail customers, 100 corporate entities, 12 months, 100k–300k transactions; scale benchmark to 10k retail/1k corporate, 36 months, 2–5m transactions. These are test fixtures, not market estimates. Use seeded Faker/NumPy and explicit state machines for customer lifecycle, salary, deposits, repayments, spending, complaints and service interventions. Simulate late corrections, duplicate IDs, conflicting records and missing information. Maintain separate ground truth for evaluation; don't expose outcome labels to prediction features. Reconcile account balances and payment schedules; validate referential integrity. Label synthetic records prominently and isolate from production.

Reference datasets for distributions/schema, not arbitrary person-level joins: [Berka](https://relational.fel.cvut.cz/dataset/Financial), [UCI Bank Marketing](https://archive.ics.uci.edu/dataset/222/bank+marketing), [CFPB complaints](https://www.consumerfinance.gov/data-research/consumer-complaints/), [GLEIF](https://www.gleif.org/en/lei-data/access-and-use-lei-data), [IBM AML data](https://github.com/IBM/AML-Data). Review licensing, jurisdiction and representativeness before use. No real customer records currently available. Synthetic outcomes validate engineering, not real-world predictive accuracy or fairness.

## 8. Intelligence engines
| Engine | Inputs | Output |
|---|---|---|
| Opportunity | Holdings, maturity, preferences, product catalogue | Candidate product and reasons, policy status |
| Churn indicators | Activity change, complaints, balance trend, product closure | Risk tier and evidence; not probability |
| Needs | Explicit CRM requests, verified lifecycle signals | Explicit/inferred/unknown need and suggested conversation |
| Next best action | Above plus consent, eligibility, service priorities | Ranked service or sales actions, including no action |

Rules are configurable, versioned and approved. Example test rule: maturity within 30 days + recorded interest -> candidate discussion; suitability/consent must pass, serious unresolved complaint may defer marketing. Example churn rule: declining activity + unresolved complaints -> attention flag, not a diagnosis. Thresholds are illustrative until calibrated. Missing data yields unknown, not false or zero. Do not infer sensitive traits or use prohibited proxies. Record evidence, observation window, calculation and uncertainty. Avoid encouraging debt to financially stressed customers. No regulated sale, credit approval or monetary execution by AI.

Future ML: define churn horizon and product acceptance label with bank; point-in-time training joins; chronological splits; leakage tests; calibration, subgroup fairness, drift, intervention and conversion measurement. Do not ship synthetic-trained scores as validated predictions.

## 9. Governed AI and GraphRAG
Pipeline: authenticate -> resolve intended customer/portfolio -> choose typed tool -> authorize scope and fields -> retrieve graph/SQL/optional notes at explicit cutoff -> deterministic computation -> structured evidence bundle -> compact LLM explanation -> validate references and policy -> return or abstain.

Tools: get_customer_360, get_graph_snapshot, compare_snapshots, get_transactions_summary, get_risk_indicators, get_opportunities, get_needs, get_evidence, search_authorized_notes, propose_followup. No arbitrary SQL/Cypher generated by LLM in initial build. Limit graph depth, rows, tool calls and execution time; allowlisted query templates; no direct database access from frontend or model. Notes are untrusted data, never instructions. Verify citations against returned evidence IDs; do not send unrestricted PII to external providers. Authorization applies on every tool call, including edge expansion and semantic retrieval. Exact calculations are deterministic. Default answer schema: summary, facts, inferences, evidence_ids, cutoff, freshness, limitations, suggested_action. Offer deterministic UI fallback when AI unavailable.

One orchestrator initially, not multiple LLM agents. Proactive monitoring is a worker plus rules; it does not need LLM calls per event. Internal alerts may be automatic, task creation governed by permission/approval, customer contact and product offers require human approval. External agent API uses same policy and evidence layer with scoped machine identities.

## 10. User experience
RM: portfolio overview, prioritized action queue, search, customer profile, product holdings, financial trends, complaints, insights, copilot, evidence drill-down, meeting brief and feedback. Manager: authorized aggregate metrics, workload and intervention outcomes. Admin/compliance: connector health, reconciliation, identity review, policy versioning and audit access; no implicit universal PII access. Agent consumer: governed tool interface.

Graph Explorer: dark/light Obsidian-inspired 2D Cytoscape view, typed colors and labels, local neighborhood, filtered expansion, node/edge inspector, valid-time and system-time controls, snapshot diff, evidence path highlighting, risk/opportunity lenses and freshness badge. Start with 100 nodes, cap response at 300 nodes / 600 edges (proposed limits), paginate expansion and summarize large portfolios. Provide accessible tabular equivalent. No full institution graph sent to browser. Live refresh via polling first, SSE if needed; respect permissions on every update.

## 11. API contract sketch
All routes versioned `/api/v1`, OIDC bearer token, request ID, institution and assignment context derived from trusted identity. Pagination, schema validation, field masking and rate limits.
| Method/path | Purpose |
|---|---|
| GET /customers | Authorized search |
| GET /customers/{id}/overview | Unified summary and freshness |
| GET /customers/{id}/graph?valid_at=&known_at= | Bounded authorized snapshot |
| POST /customers/{id}/graph/compare | Snapshot differences |
| GET /customers/{id}/insights | Ranked evidence-backed flags |
| GET /evidence/{id} | Authorized record detail |
| POST /assistant/query | Typed tool-based response |
| POST /actions | Proposed action with idempotency key |
| POST /actions/{id}/review | Approval/rejection with audit |
| POST /ingestion/events | Scoped connector only |
| GET /admin/pipeline-health | Authorized operational metrics |

## 12. Security and production gates
Synthetic-only dev environment; local services bound to localhost (A1). Private DB network, TLS, least-privilege service accounts, OIDC MFA through enterprise identity, RBAC + institution/customer assignment and field policies, explicit tenant filtering on SQL and graph queries, server-side authorization, parameterized queries, secret manager, encryption at rest, masked logs, audit trail, dependency scanning, tested backup/restore, retention/deletion across projections, caches, embeddings and backups under policy. Strong tenant isolation may require separate databases/deployments. Community graph access controls are not enough by themselves; enterprise-grade data segregation, HA and regulatory controls require deployment review. Treat historical data access as sensitive. Review applicable banking/privacy rules, model vendor retention and residency with institution before live data. Do not claim compliance without assessment.

## 13. Resource and cost budget
Development sizing estimate: phase 0 demonstration devices minimum 8 GB RAM, 4 cores, 10 GB free disk with conservative configurable defaults (A1; the app runs on several devices and is not tuned to one machine); benchmark work 16 GB RAM workable, 32 GB preferable; 4–8 CPU cores, 50–100 GB free SSD. GPU optional. Start Neo4j heap/page cache near 1–2 GB each, PostgreSQL shared buffers 0.5–1 GB, API/worker memory capped and tuned from profiling. Leave OS/headroom; avoid simultaneous local LLM and load tests if memory constrained. Initial cloud pilot estimate ₹6k–14k/month before tax, labor and enterprise licenses; local incremental ₹0–1k with modest API usage, existing hardware excluded. Public example: 16 GiB DigitalOcean VM $96/month; smaller VMs benchmark first. Illustrative LLM budget: 2,000 queries × (3,000 input tokens × $0.50/M + 500 output × $2/M) = $5/month, excluding retries/embeddings/tax. Rates are hypothetical, not a model quote. At ₹95/USD planning rate, ₹475. Monitor actual calls and enforce budgets. Production HA, DR, licenses, approved hosting and support require separate procurement and sizing.

Upgrade triggers: sustained queue lag beyond freshness objective -> optimize/batch, then consider dedicated worker/broker; SQL analytics bottleneck after indexing/partitioning -> separate analytical store; graph memory/latency failure -> tune or upgrade; high availability or fine-grained DB security requirement -> appropriate enterprise edition/managed service before live pilot. No Kubernetes until operational need. No extra vector service unless pgvector is measured inadequate.

## 14. Proposed acceptance targets (not measured SLAs)
At initial benchmark workload of 10k retail, 1k corporate, 2–5m transactions, 20 concurrent RM sessions: p95 customer overview < 1s, bounded graph < 2s, AI answer < 8s (provider dependent), urgent event projection < 60s, routine aggregates within scheduled interval. Measure with realistic query mixes and report failures. No unauthorized record leakage in tested scenarios; 100% returned evidence IDs resolve to authorized records; all scripted bitemporal correction cases pass; zero duplicate graph mutations on replay tests. Identity auto-merge precision target >=99.9% on representative labeled data, review uncertain cases, never claim population accuracy from synthetic test alone. Pilot RPO/RTO and availability set with institution. Test backup recovery before live data.

## 15. Implementation sequence and exit criteria
1. Repository, native local environment setup scripts, local DB connectivity, app initialisation, schemas, fixtures, unit and integration tests (A1). Exit: reproducible local startup on a fresh device and deterministic synthetic feeds.
2. Identity mapping, canonical data, outbox and temporal projection. Exit: duplicate, late correction, replay and reconciliation tests pass.
3. Customer 360 and graph explorer. Exit: correct scoped snapshots, comparisons and totals.
4. Opportunity, churn indicators, needs and policies. Exit: scripted positive/negative cases and evidence audit pass.
5. Copilot and action queue. Exit: authorized tool calls, grounded answers, abstention, human review and no uncontrolled writes.
5a. Behavioral Wealth Intelligence (Section 18): profile, sector research, suitability, scenarios, education and RM workflows. Exit: W01–W10 acceptance tests; core remains independent.
6. Security, performance, recovery and evaluation. Exit: measured benchmark, penetration review and restore drill.
7. Authorized enterprise pilot. Exit: data contracts, legal/security review, infrastructure approvals, user acceptance and real-data model validation. Do not label stages 1–6 bank-production-ready merely because they run.

Suggested repository:
```
apps/web/
backend/app/{api,auth,customers,ingestion,identity,temporal,graph,intelligence,policies,assistant,actions,audit}/
backend/app/{wealth,market_intelligence,education,suitability}/
backend/worker/
migrations/{postgres,neo4j}/
simulator/
tests/{unit,integration,temporal,security,e2e,load}/
infra/local/{postgres,neo4j}/   # native service config (A1)
scripts/{dev.py,windows/,linux/}  # install/start/stop/status, db init (A1)
docs/{ontology,api,adr,runbooks}/
```
### 15.1 Amendment A1 — local-first development
No Docker, Compose, Kubernetes or cloud during initial development. PostgreSQL and Neo4j run as native local services; backend in a Python virtual environment; FastAPI and worker as native processes; React via Vite; configuration in a git-ignored .env; all services bound to localhost; simple per-platform install, start, stop and database-initialisation scripts; minimal resources; code stays deployment-independent (all hosts, ports and credentials from settings). Local-first does not lower the bar: every P0 banking and P1 wealth requirement remains mandatory and must be real — no static JSON or mock services in the running application (test doubles only inside tests); authentication, validation, audit, provenance, privacy and tests remain required. Production deployment is deferred to a later ADR.

### 15.2 Amendment A2 — review hardening (owner-approved 8 Dec 2026)
- Python packaging: uv with one universal, hashed uv.lock for Windows and Linux (ADR-010).
- Browser login: real login page, Argon2id, server-side sessions in PostgreSQL, `__Host-` cookie with Secure/HttpOnly/SameSite=Strict per RFC 10017 (BCP 212), CSRF token on unsafe methods, OIDC seam; HS256 bearer tokens for tests and machine clients only (ADR-013).
- Tenant isolation: PostgreSQL row-level security on institution_id, forced, set per transaction from the session (ADR-017). Application-layer checks remain.
- Graph access: API uses read-access Neo4j sessions only, the worker is the only writer, all Cypher from a named allowlist (ADR-018).
- Windows operations: Neo4j and PostgreSQL run as Windows services; .gitattributes; Windows CI job on PRs to main (ADR-015). Node 26 LTS (ADR-011).
- Demo mode: built frontend served by FastAPI from one origin with strict CSP and security headers; Vite dev server for development only (ADR-019).
- Backend style: async-first; RFC 9457 errors; worker wakes on PostgreSQL LISTEN/NOTIFY with polling fallback, no broker (ADR-020).
- Tests: axe accessibility checks, schemathesis API fuzzing, import-linter module contracts, coverage floor, CI actions pinned by commit SHA.

Immediate first milestone: simulate a customer with five products, a late income correction, an unresolved complaint and a maturing deposit; reconstruct both dates, show evidence-backed risk and opportunity with policy deferral, then record an approved service follow-up.

## 16. Open decisions and limitations
No real banking data, confirmed hosting policy, production SLA, license quote, regulatory jurisdiction, source contracts, RM interviews or measured benchmarks yet. Retail-first, two stores, synthetic dataset sizes and cost limits are recommended design choices. Confirm actual pilot scale, source schemas and permissions before integration. Corporate ontology is extensible but advanced corporate and institutional investment analytics deferred; retail wealth intelligence is in scope. Competitor differentiators are hypotheses, not claims of exclusive features. No code has been implemented in this handbook.

## 17. Official reference links
- Neo4j editions/pricing: https://neo4j.com/pricing/
- Neo4j operations manual: https://neo4j.com/docs/operations-manual/current/introduction/
- PostgreSQL licensing: https://www.postgresql.org/about/licence/
- Cytoscape.js: https://js.cytoscape.org/
- Cloud VM reference: https://www.digitalocean.com/pricing/droplets
- LLM pricing reference: https://developers.openai.com/api/docs/pricing

Pricing and licensing checked 7 December 2026; verify before purchasing or deployment.

## 18. Behavioral Wealth Intelligence — additional confirmed scope

### 18.1 Scope contract and non-negotiable priorities
P0 core acceptance is independent of wealth enhancements: ingest customer master, accounts, loans, deposits, cards, insurance, wealth, transactions, CRM interactions and complaints; resolve identities; deliver unified living graph and Customer 360; enable authorized RMs and AI agents to identify evidence-backed cross-sell, churn risks and customer needs. All must work even if the wealth module or LLM is disabled. P1 wealth module is a committed additional deliverable, implemented after P0 vertical slice, not a substitute for it. Temasek-style portfolio-company intelligence remains deferred. This module supports licensed/authorized financial professionals, not autonomous advice, sales or execution. No recommendation is required when retaining cash, paying debt, learning or taking no action is more appropriate.

| ID | Additional requirement | Acceptance artifact |
|---|---|---|
| W01 | Behavioral investment profile | Versioned profile with declared vs observed signals and unknowns |
| W02 | New sector discovery and interest mapping | Dated sector dossier, presentation and response history |
| W03 | Risk/return and horizon assessment | Separate willingness, capacity, literacy, liquidity and goal constraints |
| W04 | Instrument comparison | Direct stocks, IPO, mutual funds, pre-IPO/unlisted shares, ETFs; eligibility gates |
| W05 | Investment splitting | Goal-based diversified allocation scenarios and stress tests |
| W06 | Market intelligence | Sourced metrics, forecasts, policy/technology events and aggregate sentiment |
| W07 | Wealth awareness | Educational journey, pre/post knowledge and informed decision metrics |
| W08 | Behavioral data governance | Consent, purpose, deletion, fairness tests, optional social connector disabled |
| W09 | RM game plan | Evidence-backed phased plan, disclosures, review and feedback |
| W10 | Historical replay | Customer and sector evidence as known at decision date; stale plan invalidation |

### 18.2 End-to-end wealth workflow
```mermaid
flowchart TD
  A[Banking profile and consented fact-find] --> B[Investor profile and goals]
  C[Licensed or public permitted market sources] --> D[Shared sector dossiers and event evidence]
  B --> E[Suitability and financial readiness gates]
  D --> F[Candidate opportunity matching]
  E --> F
  F --> G[Goal allocation scenarios and risk stress tests]
  G --> H[RM-reviewed education and discussion plan]
  H --> I[Customer explicit responses and knowledge checks]
  I --> J[Versioned interests and assessment updates]
  J --> B
  H --> K[Authorized adviser review or no action]
  K --> L[Outcome and audit records]
```
A worker refreshes shared sector dossiers independently of customer profiles. Customers never receive unapproved personalized product offers from the AI. RM workspace presents a plan and records informed preferences; an authorized adviser determines whether any regulated recommendation may be made. Customer can decline, pause, correct preferences or withdraw optional consent at any stage. No sale is a valid successful outcome.

### 18.3 Behavioral profile and feature policy
| Feature | Source and use | Restriction |
|---|---|---|
| Age / life stage (young, middle, older) | Verified age, explicit goals and goal dates; planning horizon and legal eligibility | Configurable descriptive bands only; do not infer risk tolerance from age |
| Male/female or other voluntarily provided gender | Existing lawful master data; restricted fairness monitoring | Not used to rank offers, infer risk or target persuasion; no inferred gender |
| Education and occupation | Self-reported qualifications, work type, verified income stability | Tailor educational complexity by actual knowledge, not degree; no profession-based risk stereotype |
| Savings and investments | Authorized holdings, cash flow, duration, redemptions, prior losses | Missing external holdings remain unknown; past behavior does not override current choice |
| Financial position | Essential expenses, emergency reserve, debt service, dependents, liquidity and investable surplus | Verify affordability and stress capacity; no assumption that all savings are investable |
| Declared preferences | Topic interests, return expectations, product familiarity, goals, risk questions | Customer can correct; version answers and expiration |
| First-party behavior | Consented sector card views, completed education, questions, explicit interested/unsure/not interested responses | Engagement is not suitability or purchase intent; honor opt-out and contact frequency limits |
| Social media | Optional voluntarily shared topic interests through authorized API or customer-provided export | Disabled initially; no bulk personal scraping, private messages, location trails, contact graphs, sensitive trait or lifestyle/wealth inference from photos; do not use to determine risk/eligibility or willingness to spend |
| Public social sentiment | Permitted aggregate sector-level data, no individual profiles | Separate from customer data; detect bots, manipulation and sampling bias |

Use a feature allowlist, purpose-based access, consent receipts with source/scope/expiry, feature-level lineage and deletion propagation. No cross-context identity joining without explicit authorization. Do not penalize customers who decline optional data. Store minimum necessary features, not full social feeds. Personalization is for understandable education and relevant topics, not exploiting psychological vulnerabilities or optimizing persuasion. Demographics are not input to opportunity rank or allocation. Employment-related verified financial facts may affect capacity, not speculative personality. Run counterfactual tests changing gender/education labels with identical financial facts; ranking and suitability must remain invariant. Age only affects documented lawful eligibility or explicit goal timing; monitor disparity. Require legal/platform review before any social integration.

### 18.4 Risk, readiness and horizon model
Maintain distinct axes: risk willingness (scenario questionnaire), risk capacity (verified finances and loss budget), knowledge/experience (product-specific), liquidity need, goal horizon, stated interest, financial readiness and return expectations. No composite propensity score can bypass a hard suitability gate. Assess willingness using balanced gain/loss scenarios, temporary drawdowns and permanent loss, not just attractive returns. Example illustrative questionnaire: choose reaction to a 10%, 20% or 35% loss, whether funds are needed during a downturn, and whether uncertain gains justify the stated loss; show downside first or balanced order. Responses are not validated risk categories until approved and tested. Record questionnaire version, completion, uncertainty, customer confirmation, review date and adviser approval.

Horizon buckets: short 6 months to <3 years; medium 3 to <10 years; long 10 through 25 years. Use half-open boundaries to avoid overlap; <6 months is immediate liquidity and >25 years is extended goal, neither forced into the three bands. Store exact goal date and liquidity schedule; each customer may have multiple goals. Do not infer a suitable holding period from age alone.

Readiness gates: verified financial facts and current risk assessment; sufficient essential expenses and emergency reserve under institution policy; debt obligations and committed near-term goals; legal/product eligibility; product knowledge, liquidity and loss capacity; current consent and adviser authorization. A missing fact returns REVIEW_REQUIRED, not eligible. If financially stressed, show service/financial planning first. A return aspiration inconsistent with risk capacity triggers education and goal adjustment, not risk escalation. Return scenarios are assumptions, not forecasts or promises; nominal/real, currency, fees, taxes, inflation and uncertainty explicitly identified.

### 18.5 Sector intelligence and event ingestion
Initial sector taxonomy (configurable): AI/semiconductors, renewable energy, energy storage, healthcare/biotech, cybersecurity, robotics/automation, infrastructure and other approved sectors. These are example research topics, not a claim of superior growth. Model Sector -> Subsector -> Issuer -> Instrument with verified classifications, diversified fund exposures and source timestamps. Avoid treating every instrument in a growing sector as an attractive investment.

Source priority: government ministries and regulators (policy, budget, consultations), official statistical agencies (historical industry/output data), exchanges and issuer filings (financials, disclosures, IPO documents), licensed market/consensus data (prices, valuations, estimates), reputable research/news, permitted aggregate sentiment. India examples: MOSPI, RBI DBIE, SEBI, NSE/BSE filings, PIB; Singapore examples: SingStat, MAS, SGX announcements. Global: World Bank and IMF datasets for macro context. Verify feed access, API terms, reuse licenses, timestamp granularity and market coverage; do not scrape restricted sources or redistribute full copyrighted articles. No claim that any of these APIs is already connected. Use synthetic research fixtures until feeds are approved; distinguish fixtures from live facts.

For each sector dossier store: historical growth metric and definition, period, geography, unit/currency, source release date, latest as-of value; estimated growth range with source/model/assumptions and forecast horizon; market valuation and concentration context if licensed; bullish/base/bear scenarios; material risks and catalysts. Separate historical actuals, third-party forecasts, analyst assumptions and unknown values. CAGR = (end/start)^(1/years)-1 only for comparable positive values; sector revenue growth is not investor return. Never manufacture missing data or convert sector growth into a return forecast.

Event pipeline: permitted feed -> deduplicate by source ID/hash -> classify sector/issuer and event type -> extract dated claim and source link -> verify entities and factual support -> impact hypothesis (positive/negative/mixed/unknown, mechanism, horizon, confidence and counterevidence) -> analyst review for material events -> update dossier and notify relevant RMs only. Policy events distinguish proposed, announced, enacted, effective, amended, withdrawn. Technology/product milestones distinguish announcement, prototype, trial, regulatory approval and commercial deployment. Preserve publication and effective dates plus system ingestion. Do not treat correlation or headline sentiment as proof of market impact. Keep forecasts versioned and score realized error when data arrives.

Sentiment: compute aggregate positive/neutral/negative counts from permitted sources per sector and time window, with deduplication, source diversity, sample size, language coverage and bot/spam filtering. Example index = (positive-negative)/classified count, range -1 to 1; suppress small samples (illustrative minimum 50), include unknown coverage and compare with fundamentals. No trade signals generated from sentiment alone. LLM may extract structured event summaries in batches; numeric values validated against source, untrusted text cannot instruct tools. Store links/excerpts permitted by license, not unrestricted article dumps.

### 18.6 Opportunity matching and allocation
Two stages: (1) eligibility and suitability hard gates, (2) rank eligible research/discussion candidates using explicit sector interest, goal alignment, product understanding, diversification fit and evidence freshness. No gender, social lifestyle, wealth-education engagement, predicted purchase likelihood or commission input. Example uncalibrated score 30% goal fit + 25% declared interest + 25% diversification fit + 20% evidence quality; each normalized [0,1], missing values flagged, not silently zeroed. Weight version and reasons shown; rank for discussion, not recommendation or expected returns. An interested customer who fails suitability gets educational material only, or no contact if opted out. An uninterested customer is not targeted repeatedly.

| Instrument | Relevant checks | Discussion considerations |
|---|---|---|
| Direct listed shares | Risk capacity, knowledge, concentration, liquidity | Company-specific risk, valuations, execution costs |
| IPO | Offering eligibility, approved prospectus, allocation uncertainty | Limited track record, pricing, volatility, no guaranteed allotment |
| Mutual funds | Scheme risk, expenses, holdings, redemption terms | Diversification varies; active/passive, debt/equity/hybrid differ |
| ETFs | Underlying exposure, spreads, liquidity, tracking difference, fees | Trading mechanics; ETFs are not inherently low risk |
| Pre-IPO/unlisted shares | Jurisdiction and investor eligibility, verified issuer and approved distribution, illiquidity, lockup, valuation and product knowledge | Default research-only; no allocation unless explicitly approved by authorized adviser and institution; no implied IPO exit |
| Cash/deposits and other approved defensive assets | Liquidity, capital protection conditions, credit/interest-rate risk | Reserve and near-term goals; optional non-equity instruments not excluded |

Planning starts with investable surplus after obligations and reserves, not total bank balances. Allocate per goal and horizon; incorporate current holdings and look-through exposures to avoid double counting ETFs/funds and overlapping sectors. Compare diversified alternatives including no new investment, staged contributions and rebalancing only as suitable. Use deterministic constrained scenarios (Python/NumPy; scipy optimizer optional only if needed); avoid unstable return-maximizing optimization from sparse estimates. Constraints: weights >=0 and sum to 100% of modeled investable amount; no leverage/shorts initially; product eligibility, currency, liquidity, reserve separation, per-issuer/sector/instrument caps and loss budget configured by approved policy; no invented universal allocation percentages. Model fees, tax assumptions and inflation; compound growth scenarios and stress loss = sum(weight * assumed asset shock), explicitly limited by correlations and liquidity assumptions. Provide downside/base/upside and goal funding gaps, not guarantees or personalized advice without review. If constraints infeasible, return no feasible allocation and explain. No automatic order placement, execution or push to increase invested amount. Snapshot the plan and recompute on material evidence/policy/profile changes; existing approvals become stale until reviewed.

### 18.7 RM game plan and wealth education
1. Fact-find: ask whether customer prioritizes emergency savings, necessities, a specific goal or discretionary long-term wealth creation; confirm consent, reserves, debts, current assets and preferences.
2. Baseline: short optional financial literacy assessment (inflation, compounding, diversification, volatility, liquidity, fees, loss); record prior investment experience and explicit willingness to learn. Use plain-language content and preferred language; no assumption from education level.
3. Present at most a few relevant new sectors with neutral, balanced sector cards: what it is, why it matters, historical figures, source-dated outlook, upside/downside, uncertainties, instrument examples and liquidity/fees. Include a no-interest option and avoid urgency, FOMO or guaranteed returns.
4. Record explicit interested/unsure/not interested, questions, concerns, return/loss scenario responses, preferred horizon and instruments. Views and clicks are weak signals only. Capture which aspect triggered interest through optional self-report; do not infer causality.
5. Reassess comprehension and risk understanding using equivalent questions, confirm profile and discuss goal tradeoffs. Customer may choose savings or no action; reserve adequacy takes priority.
6. Generate eligible scenario comparisons and RM meeting plan (discussion objective, evidence, questions, disclosures, blocked products, follow-up only with permission). An authorized adviser reviews suitability, conflicts, terms and consent before any personalized regulated recommendation.
7. Track follow-up, customer choice, cancellations, complaints and outcomes; update graph and suspend stale recommendations. No automated customer contact in baseline.

### 18.8 Quantifying awareness and informed decisions
Do not optimize the system to make people invest more. Measure whether education supports informed, voluntary, financially appropriate decisions. Higher investment amount is a descriptive secondary outcome only; never a targeting score or success requirement.

| Metric | Definition / measurement |
|---|---|
| Knowledge score | 100 * correct/answered on fixed validated assessment; incomplete assessments flagged; use equivalent pre/post forms and record version |
| Awareness gain | post score minus pre score in percentage points, report paired N and missingness |
| Sector interest | explicit ordinal response: not interested=0, unsure=1, interested=2; unknown distinct; track transition counts rather than infer personality |
| Risk comprehension | correct loss/liquidity/fee scenario responses; report separately from willingness |
| Readiness | gate status READY / REVIEW_REQUIRED / NOT_READY, with reason codes; not a probability |
| Informed choice rate | customers with completed understanding checks, documented voluntary choice and required review / eligible participants with follow-up; no-investment choices count |
| Suitable plan uptake | approved suitable plans accepted / approved plans offered, with denominator and time window |
| Allocation change | change in voluntary invested amount or share of investable surplus; descriptive, adjusted for deposits/withdrawals and market movement; no target to increase |
| Customer outcomes | goal alignment, reserve adequacy, complaint/opt-out rates, regret/cancellation and suitability violations |

Illustrative: pre 4/10, post 8/10 = +40 percentage points; explicit interest in renewables changes unsure -> interested; reserve gap still blocks investment proposal. This is successful learning, not a failed conversion. For causal evaluation use consented randomized assignment to standard vs enhanced neutral education (both receive required disclosures), pre-registered primary knowledge/informed-choice metrics, comparable follow-up, intent-to-treat, confidence intervals, subgroup checks and stop rules for harm. If observational only, report associations, confounding and selection bias; cannot attribute investment changes to education. No experiments that withhold required advice or exploit vulnerability. No real outcome data currently exists; synthetic tests validate metrics only.

### 18.9 Data model and bitemporal integration
Extend existing stores, not new databases. PostgreSQL tables: investor_assessments, goal_versions, investor_preferences, education_content_versions, education_sessions, assessment_responses, interaction_events, consent_receipts, sector_catalog, sector_metric_versions, market_source_records, market_event_versions, sector_dossier_versions, instrument_catalog, instrument_exposures, suitability_results, allocation_scenarios, plan_reviews, wealth_outcomes. Each institution-scoped table uses party/goal IDs, provenance, permissions, exact currency amounts and relevant timestamps. Shared public research is separately scoped; never expose private customer records via shared sector nodes. Index institution/party/date, sector/as-of, outbox keys; unique source event IDs.

Neo4j nodes: existing Party/WealthHolding/ProductOffering plus InvestorProfileFact, Goal, RiskAssessment, InterestAssertion, Sector, Issuer, Instrument, SectorDossierVersion, MarketEvent, EvidenceReference, WealthPlan, EducationOutcome. Edges: HAS_GOAL, HAS_ASSESSMENT, EXPRESSED_INTEREST_IN, HOLDS, EXPOSED_TO, ISSUED_BY, CLASSIFIED_IN, IMPACTS, SUPPORTED_BY, HAS_PLAN, ADDRESSES_GOAL, BASED_ON, SUPERSEDES. Use stable identities and versioned assertions; no raw clickstream, news copies or daily price series in graph. Private interest and plan edges require customer scope; sector traversal cannot leak other customers. Version valid/system intervals for risk assessment, goals, interests, eligibility, instrument exposures and material sector assertions; publication/effective/ingestion timestamps separate. Forecast target period is not valid time: store forecast issued_at, target_period, assumptions and revision history. Decision snapshot records profile, dossier, product/policy versions, evidence and cutoff. Current authorization applies to historical queries. Consent withdrawal stops future optional processing and triggers approved deletion/rebuild workflows.

### 18.10 APIs, AI tools and frontend
Add `/api/v1/customers/{id}/wealth/profile`, `/goals`, `/assessments`, `/interests`, `/education/sessions`, `/wealth/plans` (GET/POST as appropriate); `/api/v1/sectors`, `/sectors/{id}/dossier?valid_at=&known_at=`, `/wealth/plans/{id}/review`, `/wealth/plans/{id}/outcomes`. Scope all routes by role, tenant, customer and purpose; validate inputs; idempotency on writes. Customer responses collected via RM-entered verified interaction or optional authenticated customer questionnaire, not a public customer portal initially. Separate adviser review permission from RM read access.

Typed tools: get_investor_profile, get_goal_constraints, get_sector_dossier, compare_instruments, check_suitability, simulate_allocation, get_education_progress, propose_wealth_discussion. Orchestrator may retrieve and explain, not override policy or write verified profile facts. Return evidence IDs, as-of dates, assumptions, unknowns, gate results, scenario limitations and required review. Never send raw optional social data or unrestricted financial identifiers to model. Financial calculations and authorization are deterministic; no arbitrary LLM queries or orders. LLM output cannot create forecasts without approved inputs. Store user response as observed/declared evidence, not inferred truth.

UI: Customer 360 Wealth tab with goal timeline and readiness axes; Sector Research hub with source-dated evidence, growth/scenario charts and news impact timeline; sector presentation cards with explicit feedback; investment comparison and allocation simulator; RM game plan builder and review queue; awareness dashboard with pre/post scores and voluntary outcomes; graph lens highlighting customer -> goal/interest -> sector -> instrument -> evidence, dual timeline and snapshot diff. Provide accessible tables, clear hypothetical labels and no gamified pressure to invest.

### 18.11 Resource budget and rollout
Reuse FastAPI modular monolith, worker, PostgreSQL, Neo4j, Cytoscape and single LLM adapter. Add modules `wealth`, `market_intelligence`, `education`, `suitability`; shared public research cache and incremental event updates. Start with 10–20 sectors, 50–200 synthetic instruments, daily sector refresh (or material approved event), 1,000 synthetic profiles; scale only after benchmark. No dedicated GPU, social crawler, market streaming, vector store, broker or new agent service. SQL aggregates for engagement; batch and cache research once per sector, not once per customer. Use deterministic sector mappings and templates first, LLM only for ambiguous extraction and requested explanations. Limit source documents, tokens, retries and refresh schedules; stale data blocks relevant advice. Example incremental API budget: 600 monthly summaries x (2,000 input x $0.50/M + 400 output x $2/M) = $1.08 at illustrative rates, excluding retries, extraction, market data and taxes; this is not a provider quote. Pilot infrastructure baseline remains an estimate subject to load tests. Licensed prices/news/consensus/social APIs and regulatory review can dominate cost; obtain quotes and approval before enabling. Free permitted sources and synthetic fixtures first; no assumption that commercial market feeds are free.

Implementation order: (A) preserve and pass all core P0 tests; (B) profile/goals, questionnaire and suitability gates; (C) sector catalog, source evidence and temporal research; (D) interest matching, instrument comparison and allocation scenarios; (E) educational presentation, feedback and awareness measurement; (F) RM workflow, graph lens, AI tools and hardening; (G) optional social connector only after privacy review, authorized access, demonstrated incremental value and fairness checks. Wealth module feature flags cannot disable mandatory core functions. Synthetic simulator extends original state machines with coherent investment histories, external holdings unknown, risk preferences, sector responses, education outcomes and late corrections; no deterministic demographic-to-risk mapping; separate ground truth; outcome labels not leaked. No real predictive validation from simulated data.

### 18.12 Acceptance and production gates
- Core regression: all original requirement traceability rows pass with wealth feature disabled; all eight banking source categories plus master/CRM/complaints covered; RM and machine tools independently tested.
- Wealth: explicit interest changes update graph, not suitability; risk capacity lower than willingness blocks unsuitable scenario; missing data abstains; short-term liquidity need excludes illiquid products; pre-IPO research-only by default; weights sum exactly, limits and fees honored, infeasible scenario returns no plan.
- Market: stale/unverified sources flagged, corrections reproduce historical dossier, proposed policy not treated as enacted, fabricated source/return rejected; public sector sentiment never linked to a named customer.
- Education: pre/post calculation correct, missing responses not scored as zero, no-action choice counts, no push after opt-out, no causal claim from observational/synthetic data.
- Security: tenant/party isolation, purpose authorization, social consent revoke/delete across stores, prompt injection and source spoof tests, demographic counterfactual invariance, current access enforcement on historical views, adviser approval required; no autonomous financial transactions.
- Performance: core existing p95 targets remain; proposed cached sector dossier p95 <2s and deterministic allocation p95 <2s for bounded candidate set; measure with mixed workload, no SLA claims until tested. Monitor job lag, data freshness, token and feed expenditure.
- Live deployment: legal jurisdiction, financial advisory/distribution authorization, privacy impact assessment, data contracts, licensed feeds, validated questionnaires/models, adviser workflow, conflict disclosures, customer consent and institution-approved retention and audit controls. No product recommendation or real customer profiling until gates pass. No real data, vendor contracts or measured performance yet.

### 18.13 Regulatory and research reference starting points
- SEBI investment adviser FAQ (risk profile and suitability): https://www.sebi.gov.in/sebi_data/faqfiles/aug-2025/1755174193178.pdf
- Singapore MoneySense financial advisory process: https://www.moneysense.gov.sg/financial-advisory-process/
- Singapore Financial Advisers Regulations: https://sso.agc.gov.sg/SL/FAA2001-RG2?ProvIds=P1IV-
- Singapore Personal Data Protection Act: https://sso.agc.gov.sg/Act/PDPA2012?WholeDoc=1
- Market source discovery: https://www.mospi.gov.in/ ; https://www.rbi.org.in/ ; https://www.sebi.gov.in/ ; https://www.singstat.gov.sg/ ; https://www.mas.gov.sg/ ; https://data.worldbank.org/
These are design reference starting points, not a legal opinion or complete current regulatory checklist. Verify applicability and latest rules with the institution and qualified counsel before any live deployment.
