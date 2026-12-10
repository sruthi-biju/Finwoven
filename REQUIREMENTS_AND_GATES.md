# Release traceability checklist
Status for every item: NOT_STARTED. Mark VERIFIED only with test path, command, commit and actual result. Handbook v0.2 remains detailed authority.
Evidence as of Phase 6 (synthetic data only): docs/PILOT_HANDOFF.md, "Requirement evidence". LIVE-01 not started.

| ID | Priority | Requirement and acceptance evidence |
|---|---|---|
| CORE-01 | P0 | All banking sources (master, accounts, loans, deposits, cards, wealth, insurance, transactions, interactions, complaints, CRM) ingest and reconcile; source fixtures and end-to-end tests |
| CORE-02 | P0 | Identity resolution links authorized source IDs; ambiguous matches quarantined; false merge tests |
| CORE-03 | P0 | Customer 360 totals reconcile incl. joint holdings and currencies |
| CORE-04 | P0 | Neo4j typed living graph; outbox replay, duplicates, late correction and projection freshness tested |
| CORE-05 | P0 | Dual time snapshots reconstruct historical decisions; interval boundary and overlap tests |
| CORE-06 | P0 | Cross-sell candidates with evidence and eligibility; blocked cases tested |
| CORE-07 | P0 | Churn indicators reproduce from features; unknowns and alternative explanations |
| CORE-08 | P0 | Explicit vs inferred needs separated, traceable and reviewable |
| CORE-09 | P0 | RM dashboard, graph explorer, action queue and feedback work end-to-end |
| CORE-10 | P0 | Authorized machine tools and copilot retrieve evidence; abstain and block arbitrary queries |
| GOV-01 | P0 | Tenant/party/purpose isolation, current auth on historical data, prompt injection tests |
| GOV-02 | P0 | Audit, retention, deletion, backups/restore, idempotent migrations and secret hygiene |
| WEALTH-01 | P1 | Goal, risk, capacity, literacy, readiness and horizon assessment; missing inputs abstain |
| WEALTH-02 | P1 | Sector research, dated news/policy/tech events, forecasts vs facts, sentiment and historical corrections |
| WEALTH-03 | P1 | Explicit interest feedback, suitable instrument matching, stocks/IPO/MF/ETF/pre-IPO research |
| WEALTH-04 | P1 | Allocation scenarios respect limits, liquidity, exposure overlap, fees; sum exactly; infeasible -> no plan |
| WEALTH-05 | P1 | Neutral education and pre/post measurements; voluntary no-action included; no causal overclaim |
| WEALTH-06 | P1 | RM game plan and human review; no autonomous advice/execution; demographic invariance tests |
| WEALTH-07 | P1 | Wealth graph lens, source-dated UI, tools and outcomes; core tests pass with wealth disabled |
| PERF-01 | P0 | Measure handbook targets on stated hardware/workload; no unmeasured SLA claims |
| LIVE-01 | Release gate | Authorized real data, legal/privacy/licensing approval, suitability validation, security review, operational readiness and pilot |

## Phase exits
0: reproducible local scaffold, health checks, migrations and smoke tests.
1: ontology, coherent synthetic source fixtures and data contracts.
2: identity resolution, outbox, Neo4j projection, temporal tests.
3: deterministic core intelligence and policy tests.
4: RM UI, graph and AI tools; core acceptance independently passes.
5: wealth module per handbook §18, each substage tested.
6: mixed-load benchmarks, security/recovery tests, documentation and pilot handoff.
