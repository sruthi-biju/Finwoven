# Phase 6 plan: benchmarks, security, recovery and pilot handoff

Owner go: 2026-12-10 ("continue the build"). Requirement IDs: PERF-01, GOV-01, GOV-02, plus
closing evidence for every row of REQUIREMENTS_AND_GATES.md. Handbook: §14 (proposed acceptance
targets), §15 stage 6 (exit: measured benchmark, penetration review, restore drill), §18.13
(wealth security and performance), §13 (security), §104 (retention of decision records).

Exit for this phase (handbook §15 stage 6, gates "6"): a measured mixed-load benchmark on stated
hardware, a written security review with automated tests for what it found, a timed restore
drill, retention and deletion that cover projections and backups under a stated policy, and a
pilot handoff pack. Nothing here makes Finwoven production-ready: LIVE-01 (real data, legal,
suitability validation, external security review, operations, pilot) stays open.

## Plan choices (the owner may flag any)
- H1 Benchmark targets are the handbook §14 proposals (p95 customer overview < 1 s, bounded
  graph < 2 s, assistant < 8 s with the LLM off, urgent projection < 60 s, sector dossier and
  allocation < 2 s) at 20 concurrent RM sessions on the benchmark scale (10k retail, 1k
  corporate, 36 months). They are reported as measured or failed on named hardware; no SLA claim.
- H2 The security review is internal (threat model, code and configuration review, automated
  tests, dependency audit). It is not an external penetration test; that stays a LIVE-01 item.
- H3 Deletion: a customer's optional wealth data (interests, education records, plans, fact-find)
  is erased on request after a compliance four-eyes approval, then the graph is re-projected.
  Core banking records, audit events and decision snapshots are kept (legal retention, handbook
  §104) but the erasure is recorded. Backups older than the retention window are pruned by a
  command; a backup taken before an erasure is documented as still holding the data until it
  ages out.
- H4 Benchmark users are synthetic RM users created by `dev.py bench --setup` in the dev
  database only, with random passwords kept in var/ (git-ignored), like seed-users.

## Slices
| Slice | What | Tests / evidence |
|---|---|---|
| S1 | `dev.py bench`: async mixed workload (N RM sessions with think time; customer list, overview, insights, graph, graph compare, action queue, assistant, sector dossier, scenario), p50/p95/p99 and errors per operation, urgent-event projection lag, environment capture (CPU, RAM, OS, versions, data scale), report in var/bench/<ts>/ (JSON + Markdown) | unit tests for percentile and report code; integration smoke run against finwoven_test |
| S2 | Benchmark-scale seed: run `seed --scale benchmark`, record load time and database size, fix what breaks (memory, batch sizes, indexes from measured plans) | timing table in PROJECT_STATUS; EXPLAIN plans for slow queries |
| S3 | Measurement runs: sandbox (PostgreSQL paths; graph marked unavailable when Neo4j is absent) and the owner's Windows device (full). Results recorded as measured, with hardware | var/bench reports, copied to docs/benchmarks/ |
| S4 | Security review: docs/security/threat-model.md (STRIDE per component), route authorization matrix test generated from OpenAPI (every route x role x machine client), CSRF on every unsafe route, security headers and CSP on every response, session cookie flags and fixation, secret-pattern scan of the repository, prompt-injection cases for the assistant and wealth tools, dependency audit (pip-audit, npm audit) results | tests/security/*; findings table with fixes |
| S5 | GOV-02: retention policy file (per table: keep, purge after N days, erase on request), wealth erasure workflow (request by RM or compliance, approval by another compliance user, erase, re-project, audit), backup pruning, timed restore drill command (`dev.py drill`: backup, restore into a scratch database, rebuild graph, reconcile, report RTO and row counts) | integration tests; drill report |
| S6 | Handoff: docs/PILOT_HANDOFF.md (what is real, what is illustrative, LIVE-01 gaps, operations runbook pointers, known risks), REQUIREMENTS_AND_GATES.md evidence column, ADRs proposed, runbook section 17, PR | CI green; owner merges or tells me to |

## Not in scope
Production deployment, HA, external pen test, real data, licensed feeds, LLM provider enablement
(D18), Kafka/Redis/Kubernetes. Upgrade triggers from handbook §13 are only reported if the
benchmark shows them.
