# Project status
Last updated: 2026-12-10
UI redesign (owner request 2026-12-10, plan docs/plans/ui-redesign-plan.md, ADR-072 accepted
by the owner 2026-12-10): MERGED (PR 15), CI green on ubuntu and windows.
New visual system, public home page at `/`, redesigned sign-in, platform entry `/app`, new app
shell. Presentation only: no API, permission or business-logic change. Verified locally: web
lint, typecheck, 46 unit tests, build; e2e 10 of 12 pass in demo mode on a machine without
Neo4j (the two failures need the worker's graph projection and insights: CI covers them).
UI round 2 and correction requests (owner request 2026-12-10, ADR-073 accepted by the owner 2026-12-10): IMPLEMENTED in PR 18
(branch claude/project-thread-0ias5w; owner merges). Sidebar
"Synthetic data only" card removed (header badge kept); page and card animations (off with
reduced motion); thin scrollbars; info icons with hover/focus help on pages, sections and stats
(apps/web/src/lib/help.ts); SVG charts (portfolio attention ring, Customer 360 totals bars, team
follow-up bars, correction outcomes ring); threshold editing on Rule sets (draft, then approval by
another compliance user); correction requests for bank records (migration 0020, /api/v1/corrections,
worker apply through ingestion, Customer 360 "Record corrections" section, compliance page
/corrections). Verified locally: ruff, mypy, import-linter, web lint/typecheck/unit tests/build,
backend unit + security + integration suites (Neo4j-dependent tests skip locally; wealth flag-off
tests pass with FINWOVEN_FEATURE_WEALTH=false). e2e runs in CI.
Wealth tracking layer (owner request 2026-12-10, plan docs/plans/wealth-tracking-plan.md,
ADR-074..078 proposed, WEALTH-08..12 proposed): IMPLEMENTED on branch claude/project-thread-9ce45s;
owner approved merging once CI is green. Migration 0021 (broker coverage and feed records,
trades, income, statements, dated prices, price targets, review cases and events, monthly
reviews; erasure function extended). Pure engines app/wealth/tracking.py (average-cost
positions, statement reconciliation, stale-aware valuation with partial totals, income to bank
credit matching, target checks, monthly summary, research-event matching); broker feed loader
app/wealth/broker_feed.py (coverage quarantine, versioned supersede); tracking view and case
sync app/wealth/tracking_store.py; API app/wealth/tracking_api.py (view, xlsx snapshot, coverage,
targets, refresh, monthly reviews, case close/defer, case queue, tracking health); worker daily
refresh; simulator `finwoven_sim tracking` with planted cases; workbook importer (stand-ins
only, owner choice); web Wealth tab sections and Tracking health on Awareness. Verified locally:
ruff, mypy, import-linter, web lint/typecheck/vitest/build, unit and integration tracking tests,
retention and security tests. Not done: graph HOLDS edge, goal-progress panel, corporate
actions beyond transfers (listed in the plan as follow-ups).
Phase: 6 (benchmarks, security, recovery, pilot handoff) IMPLEMENTED on branch
claude/project-thread-lm6ot4, PR to main next (owner approval needed before merge).
Plan docs/plans/phase6-plan.md; handoff docs/PILOT_HANDOFF.md. Phase 5 complete: 5A (PR 9),
5B (PR 10), 5C (PR 11), 5D (PR 12), 5E (PR 13, merge d62e5b2), all CI green.
ADR-042..071 accepted by the owner 2026-12-10; only ADR-009 still proposed.
Phase 4 merged (PR 7), Phase 3 (PR 6), Phase 2 (PR 4), Phase 1 (PR 3), Phase 0 (PR 1).
Not production-ready: stage 7 (authorized pilot) items are listed in docs/PILOT_HANDOFF.md.
Approved baseline: SOLUTION_HANDBOOK.md v0.2.2 (A1 local-first, A2 review hardening).
Core P0 mandatory; wealth P1 committed. See REQUIREMENTS_AND_GATES.md.

## Phase 6 slices (plan: docs/plans/phase6-plan.md)
| Slice | What | State |
|---|---|---|
| S1 | `dev.py bench` harness (20 RM sessions, weighted mix, p50/p95/p99, projection probe, environment) and .github/workflows/bench.yml (dispatch or "[bench]" commit) | implemented; tests/unit/test_bench.py; local smoke run on the small dev DB |
| S2-S3 | Benchmark-scale seed and runs on a GitHub runner, plus drill and graph rebuild timings | see docs/benchmarks/ (results recorded as measured or failed) |
| S4 | Security review: route-by-role matrix from OpenAPI, prompt-injection cases for wealth tools, secret scan, pip-audit and npm audit, threat model docs/security/threat-model.md | implemented and verified locally; findings F-1 (adviser could store readiness/scenarios) and F-2 (research text not marked untrusted) fixed; F-3 dev-only npm advisories patched via overrides |
| S5 | Migration 0019 + wealth erasure (RM/compliance asks, another compliance user approves; SECURITY DEFINER erase function; graph drops erased goal/plan nodes); retention policy for every table (app/audit/retention.py, docs/governance/retention-policy.md); worker purges expired sessions (finding); `dev.py drill`; `dev.py backup --prune-days` | implemented; integration tests pass locally (graph erasure test CI only); local drill PASSED (89 tables, 12,180 rows); erasure screens checked in the browser, screenshots /mnt/project-files/phase6/ |
| S6 | docs/PILOT_HANDOFF.md, ADR-068..071 (accepted by the owner 2026-12-10), runbook section 17, this file | implemented |

Device upgrade: `uv run --project backend python scripts\dev.py migrate` (0019); then
`... dev.py drill` to time a restore on that device (runbook 17).

## Phase 5E slices (plan: docs/plans/phase5-plan.md, "5E in detail") - MERGED (PR 13)
| Slice | What | State |
|---|---|---|
| S1 | Migration 0018: adviser role, wealth_plan, plan_review (four eyes and all checks in the database), plan_outcome; permission wealth:review; scope purpose adviser_review (institution-wide, fixed purpose, plan choice F1) | implemented, applied to dev and test DBs |
| S2 | `app/wealth/plans.py` (pure: fingerprint, staleness incl. 30-day window F2, questions, disclosures, gates) and plans API (build from a feasible current scenario, submit, withdraw, adviser queue and review, outcomes; "accepted" creates nothing, F4) | implemented, 5 unit + 3 integration tests |
| S3 | Eight typed wealth tools under /api/v1/tools/wealth (read-only, users only F3, audited through the core runner) | implemented, integration test |
| S4 | Graph: InvestorGoal (HAS_GOAL), WealthPlan (HAS_PLAN, ADDRESSES_GOAL), Sector node kind; goal, plan and interest writes queue party.changed; reconciliation counts; web Wealth lens | implemented; graph test needs Neo4j (CI only, skipped locally) |
| S5 | Plan outcomes on the awareness report (approval rate, approved uptake, declines, no action, cancellations, complaints; small cells hidden); tests/security/test_wealth_invariance.py (static scan + two-customer counterfactual) | implemented, tests pass locally |
| S6 | Web: Meeting plans section, Plan review page (adviser), Awareness block; e2e + axe 10 passed locally with the flag on; screenshots /mnt/project-files/phase5e/ | implemented |
| S7 | Docs, ADR-064..067 proposed, runbook section 16, full suite with the flag off | see PR |

Device upgrade: `uv run --project backend python scripts\dev.py migrate` (0018), `... dev.py
seed-users` (creates adviser.demo), `... dev.py graph-rebuild` (goals and plans in the graph);
runbook 16.

## Phase 5D slices (plan: docs/plans/phase5-plan.md, "5D in detail") - MERGED (PR 12)
| Slice | What | State |
|---|---|---|
| S1 | Migration 0017: education_content (four eyes), knowledge_form A/B, knowledge_attempt, education_session, wealth_choice, education_preference (all insert-only except content governance), sim_truth.education_truth; seed-users adds 7 illustrative cards and forms A/B | implemented, applied to dev and test DBs |
| S2 | `app/education/metrics.py` (pure): score, paired gain with missingness, interest transitions, informed choice with no action counted, small-cell suppression | implemented, 8 unit tests (incl. handbook example 4/10 -> 8/10 = +40 points) |
| S3 | API: education read, sessions, checks (server-scored, key never returned), choices, opt-out / opt-in, content drafts and approval, awareness report over the caller's scope | implemented, 3 integration tests |
| S4 | Simulator `dev.py sim education` (sessions, incomplete and missing checks, opt-outs, choices) with ground truth; `dev.py seed` runs it when the flag is on | implemented, integration test checks the API against ground truth |
| S5 | Web: Education and choices section (cards, record session / check / choice / opt-out), Awareness page | implemented; e2e + axe 9 passed locally with the flag on; screenshots /mnt/project-files/phase5d/ |
| S6 | Full suite with the flag off, mypy, ruff, import contracts, docs, ADR-061..063 proposed, runbook section 15 | see PR |

Device upgrade: `uv run --project backend python scripts\dev.py migrate` (0017), `... dev.py
seed-users` (cards and forms), then with the flag on `... dev.py sim education` (runbook 15).

## Phase 5C slices (plan: docs/plans/phase5-plan.md, "5C in detail") - MERGED (PR 11)
| Slice | What | State |
|---|---|---|
| S1 | Migration 0016: interest_feedback (insert-only), instrument_terms_version and instrument_exposure_version (bitemporal, loaded by the research loader), allocation_policy (four eyes, seed v1 illustrative), allocation_scenario (insert-only with inputs and result) | implemented, applied to dev and test DBs |
| S2 | Interest API (consent required, newest per sector, party.changed outbox) and INTERESTED_IN graph projection | implemented, integration tested; graph path runs in CI (no local Neo4j) |
| S3 | Pure engine `app/wealth/allocation.py`: gates, discussion ranking, capped equal-weight fill with look-through caps, loss-budget scaling, minimum-investment drop and refill, largest-remainder split, fees and downside/base/upside after fees, no-new-investment alternative | implemented, 19 unit tests |
| S4 | API: candidates comparison, scenarios (amount capped at verified surplus; stored), allocation policies; simulator loads terms, exposures (one invalid exposure rejected on purpose) and 28 simulated interests; `dev.py sim` passthrough | implemented, 4 integration tests |
| S5 | Web: Sector interests cards and dialog, product comparison table (gated products behind a toggle with reasons), scenario simulator with labels; primary hover contrast fixed | implemented; e2e + axe 8 passed twice locally with the flag on; screenshots /mnt/project-files/phase5c/ |
| S6 | Full suite with the flag off (430 passed, 20 skipped for no local Neo4j), mypy, ruff, import contracts, docs, ADR-057..060 proposed, runbook section 14 | done locally; CI next |

Device upgrade: `uv run --project backend python scripts\dev.py migrate` (0016), `... dev.py
seed-users` (allocation policy v1), then with the flag on `... dev.py sim research` (runbook
section 14). Sections 11 and 13 now use `dev.py sim ...` (the earlier `python -m finwoven_sim`
form fails without the simulator on the import path).

## Phase 5B slices (plan: docs/plans/phase5-plan.md, "5B in detail") - MERGED (PR 10)
| Slice | What | State |
|---|---|---|
| S1 | Migration 0015: research sources (rights, verification), delivery log, sectors and subsectors, issuers, instruments (catalog only), bitemporal metric versions (historical / forecast / assumption), market event versions with stages, insert-only compliance reviews, aggregate sentiment windows (no customer columns), dossier cache | implemented, applied to dev and test DBs |
| S2 | Worker-side loader (`app/market_intelligence/loader.py`): rejects unregistered or unverified sources, excerpts the rights forbid, conflicting redeliveries, forecasts without assumptions, unmapped sectors; duplicates are idempotent; corrections supersede | implemented, tested |
| S3 | Dossier (`dossier.py`): output CAGR in basis points (Decimal, labelled not an investor return), forecasts with realized error, proposed policy never in force, review state per material event, sentiment index suppressed under the minimum sample, stale and blocked flags; replay at any (valid_at, known_at) | implemented, 9 unit tests |
| S4 | API (`/api/v1/sectors`, `/sectors/{key}/dossier`, `/research/review`, `/research/events/{id}/review`, `/research/sources`), `research:review` for compliance, daily dossier refresh in the worker, synthetic feed `python -m finwoven_sim research` (run by dev.py seed when the flag is on) | implemented, 3 integration tests; contract fuzz runs with wealth on |
| S5 | Web: Sector research hub (sector list with flags, dossier with as-of replay, historical / forecasts / assumptions, events with stages and review state, sentiment card) and Research review page for compliance; nav links only when the flag is on | implemented; e2e + axe pass locally with the flag on; screenshots light and dark |
| S6 | Full suite with the flag off after merging main with PR 8 (407 passed, 20 skipped for no local Neo4j), local fuzz (only health/ready fails, no local Neo4j), docs, ADR-053..056 proposed | done locally; CI next |

Fixed while building 5B: the review queue lists only the latest stage of each event (an earlier
stage answers 409), and the wealth profile and readiness routes now refuse machine clients
before validating dates (the fuzzer found a 422 where 403 was due).
Device upgrade: `uv run --project backend python scripts\dev.py migrate` (0015), then with
`FINWOVEN_FEATURE_WEALTH=true` in .env `uv run --project backend python -m finwoven_sim research`
(runbook section 13).

## Phase 5A slices (plan: docs/plans/phase5-plan.md) - MERGED (PR 9)
| Slice | What | State |
|---|---|---|
| S1 | Migration 0013: wealth consent, investor facts, goals, questionnaire versions and responses (bitemporal), suitability policy (four eyes) and results, idempotency keys, simulator ground truth | implemented, tested locally |
| S2 | `app/suitability`: deterministic gates per product family (consent, legal eligibility, verified and fresh finances, reserve, debt service, stress, willingness vs capacity, knowledge, liquidity, horizons from goal dates); abstains when inputs are missing | implemented, 31 unit tests |
| S3 | Wealth API: profile (as-of), consent, facts, goals, questionnaire writes (idempotent, audited, new versions only), readiness evaluate + history, questionnaire, policies; 404 when the flag is off; machine clients 403 | implemented, 10 integration tests; contract fuzz runs with wealth on (locally without Neo4j) |
| S4 | Simulator fact-finds from each customer's own core data, injected defects, ground truth | implemented, tested (every defect makes readiness abstain with its reason) |
| S5 | Wealth tab in Customer 360 (only when the flag is on) | implemented; e2e + axe pass locally with the flag on |
| S6 | Full suite with the flag off (364 passed, 20 skipped for no local Neo4j), demographic invariance test, docs, ADR-048..051 proposed | done locally; CI next |

Owner decision 2026-12-09: questionnaire and thresholds are illustrative and labelled (P1/P2).
Device upgrade: `python scripts/dev.py migrate` (0013), `python scripts/dev.py seed-users`,
set `FINWOVEN_FEATURE_WEALTH=true` in .env to try it, then `python -m finwoven_sim wealth`
(runbook section 11). With the flag off nothing changes for core.

## Optional AI model gateway (owner request 2026-12-09, PR 8, branch claude/project-thread-is7izh)
| Item | State |
|---|---|
| OpenAI-compatible adapter, off by default, rewords verified statements only (ADR-052 proposed) | implemented, tested locally (fake gateway) |
| Spend ledger, migration 0014, hard cap with stop | implemented, tested locally |
| `dev.py llm-check [--models]`, `GET /api/v1/assistant/status`, Ask tab badge | implemented, tested locally |
| Runbook section 12 (PowerShell setup, key only in .env) | written |
| Owner's gateway: base URL, prices, live `llm-check` on the work laptop | pending owner |

D18: model chosen (azure/genailab-maas-gpt-4.1-mini), credit USD 25; prices pending (base URL given by owner; stays in their .env only).
Device upgrade: `dev.py migrate` (0015).

## Phase 4 slices (plan: docs/plans/phase4-plan.md) - MERGED (PR 7)
| Slice | What | State |
|---|---|---|
| S1 | Customer scope (migration 0010): RM = assigned customers, manager = branch, compliance = all with stated purpose (audited), admin none | implemented, tested locally |
| S2-S5 | Customer list (search, filters, paging), portfolio, Customer 360 with per-currency totals, web redesign, insights tab | implemented, tested locally |
| S6 | Graph explorer: point in time, compare, lenses, legend, inspector, table equivalent, freshness | implemented, tested locally (graph e2e needs Neo4j: CI only) |
| S7 | Action queue (migration 0011): idempotent proposals, four-eyes sales approval, outcomes, feedback, SSE + polling | implemented, tested locally |
| S8 | Typed tools `/api/v1/tools` with bounds, rate limit, audit | implemented, tested locally |
| S9 | Assistant `POST /api/v1/assistant/query`: deterministic routing, citations, abstention; LLM adapter disabled (D18 open) | implemented, tested locally |
| S9b | Assistant gap log (owner request 2026-12-09, migration 0012): redacted unanswerable questions, `GET /api/v1/assistant/gaps` grouped for admin/compliance, worker retention purge (180 days default) | implemented, tested locally (Assistant gaps page for admin and compliance) |
| S10 | Team summary `GET /api/v1/actions/team`; Team, Identity review, Rule sets pages; pipeline health card | implemented, tested locally |
| S11 | Scope matrix security test over every customer surface; audited CSV export (plan choice C4) | implemented, tested locally |
| S12 | Runbook section 10, ADR-042..047 proposed, PR 7, CI | done; CI green, merged 2026-12-09 |

Phase 4 follow-ups: the owner decides ADR-042..047 (proposed); D18 (LLM gateway) see the section above.
"Tested locally" rows above were also verified by CI on PR 7 (with Neo4j, including the API
contract fuzz tests, which found and fixed undocumented 400/422 responses before the merge).
The LLM gateway stays off by default. Device upgrade for this phase: `python scripts/dev.py migrate`
(0010-0012) then restart.

Finding to report with the PR: the simulator posts mandatory debits even when they overdraw
(lifecycle.py post_ledgers), so a few dev savings accounts end negative; not changed yet.

## Phase 3 slices (plan: docs/plans/phase3-plan.md)
| Slice | What | State |
|---|---|---|
| S1 | Migration 0007 rule sets, `/api/v1/rule-sets`, four-eyes approval by compliance, seed v1 "illustrative, uncalibrated" (ADR-038) | implemented, tested locally |
| D1 | Synthetic marketing consent feed, migration 0008, simulator consent and withdrawals (ADR-039, owner decision A) | implemented, tested locally |
| S2 | Point-in-time features at (valid_at, known_at) with known, unknown and stale states and source references | implemented, tested locally |
| S3-S6 | Opportunity candidates with eligibility and blocks; churn attention tiers with unknowns and alternatives; explicit, inferred and unknown needs; next best action with "no action" always present | implemented, tested locally |
| S7 | Migration 0009 snapshots, insights, evidence, refresh queue; worker refresh on party.changed and daily; insights, evidence and need review API (ADR-040, ADR-041) | implemented, tested locally |
| S8 | Scenario matrix on loaded simulations (default rates plus a labelled complaint-stress scenario), stale cutoff, replay, demographic invariance | implemented, tested locally |
| S9 | Runbook section 9, status, ADR-038..041 (accepted 2026-12-09), PR | this handoff |

"Tested locally" means the cloud sandbox (PostgreSQL 16, no Neo4j). CI results go here once the
PR's checks finish. Not yet run on the owner's Windows device.

## Phase 3 actual results (2026-12-09, cloud sandbox)
- pytest 281 passed, 20 skipped (all need Neo4j); ruff, ruff format, mypy --strict and
  import-linter clean.
- Scenario matrix (3 tiny institutions x 5 cutoffs, labels counted per party and cutoff):
  maturing deposit 15, consent missing 67, do-not-contact 5, serious complaint 7, missed
  repayment 32, activity not known 312, eligible candidate 17, no signal 74. Every label met
  its expectations (for example: no sales action without consent; serious complaint puts
  complaint follow-up first and blocks sales; missed repayment blocks credit).
- Demographic invariance: changing segment, name, customer-since and the birth-date match
  key of every party changed no engine output.
- Bug found by the matrix: a "watch" flag from a balance outflow had no alternative
  explanation. Flags now always carry at least one (one-off payment, or "cause not
  established: ask the customer").
- These results show the rules behave as written on synthetic data. They are not evidence
  of accuracy on real customers, and the thresholds are illustrative, not calibrated.

## Phase 2 slices (plan: docs/plans/phase2-plan.md)
| Slice | What | State |
|---|---|---|
| S1 | Migration 0005: held records, identity review cases, merge lineage, match keys, link method on party identifiers; FORCE RLS | verified (CI ubuntu) |
| S2 | Keyed-hash identity attributes (ADR-032, owner decision D1), match rules, candidate matching in ingestion, simulator identity scenarios and ground truth | verified (CI ubuntu) |
| S3 | Review API (compliance only), decisions applied by the worker, non-deleting merges and splits (ADR-033) | verified (CI ubuntu) |
| S4 | Central temporal service: as-of predicate and sequenced-update corrections (ADR-034) | verified (CI ubuntu) |
| S5 | Versioned graph projection; `GET /customers/{id}/graph?valid_at=&known_at=`; migration 0006 first_known_at (ADR-035) | verified (CI ubuntu, real Neo4j) |
| S6 | `dev.py graph-rebuild` with canonical vs graph count check; rebuild, stale and repeated event tests | verified (CI ubuntu, real Neo4j) |
| S7 | `GET /api/v1/admin/pipeline-health` with measured projection lag (ADR-036) | verified (CI ubuntu) |
| S8 | `dev.py backup` / `restore` / `reset-dev`; scratch-database drill test; CI restore drill | verified (CI ubuntu, real Neo4j) |
| S9 | Runbook section 8, status, ADR-032..036 (proposed), PR | this handoff |

Not yet run on the owner's Windows device, and the windows-2025 CI job runs only on the PR.

## Phase 2 actual results (2026-12-09)
- Cloud sandbox (PostgreSQL 16, no Neo4j): pytest 241 passed, 20 skipped (all need Neo4j);
  ruff, ruff format, mypy --strict and import-linter clean; web tsc, eslint, vitest 16 passed.
- Standard scale in a scratch institution of finwoven_test (1,000 retail + 100 corporate):
  load 97 s; 1,838 records held for identity review; reconcile RESULT PASS; every injected
  defect kind (including missing_xref 35, partial_identity 74, duplicate_onboarding 8,
  unverified_xref 79) found with recall 1.0 and precision 1.0; 1,203 identity links checked
  against ground truth, 0 linked to the wrong person; no temporal.superseded_other_record
  issues (the simulator never overlaps its own facts). Synthetic data only: this shows the
  pipeline handles the cases the simulator injects, not real-world matching accuracy.
- CI ubuntu-24.04 with PostgreSQL 18.7 and Neo4j 2026.10.2 (run 48240022948, commit 4a1b926):
  `dev.py verify --ci` passed; pytest 261 passed with no skips, branch coverage 87.0% (floor
  80%); vitest 16 passed. Restore drill: backup, restore and graph rebuild (count check PASS:
  27 parties, 91 HOLDS, 42 profile facts, 12 RM assignments, 7 OWNS, 3 DIRECTOR_OF); Neo4j
  stopped, offline dump (331 KB) and load, count check PASS; reset-dev (159 graph nodes
  deleted, database migrated to head) and re-seed; Playwright smoke tests 3 passed.
- Bug found by the drill: neo4j-admin run directly from the install folder ignored the
  service's configuration and found no database; it now gets NEO4J_CONF (fixed in 4a1b926).

## Phase 1 slices (plan: docs/plans/phase1-plan.md)
| Slice | What | State |
|---|---|---|
| S1 | Ontology v0 (docs/ontology/ontology-v0.md); 24 typed source contracts (JSON Schema in docs/contracts) | implemented, unit-tested locally |
| S2 | PostgreSQL 0003 canonical bitemporal model: parties, identifiers, accounts, holders, balances, deposits, transactions, loans and schedules, cards, wealth, insurance, interactions, CRM, complaints, data-quality issues, currencies, fx_rate (empty), sim_truth; FORCE RLS, composite tenant keys, no-overlap constraints (ADR-029), write roles (ADR-030) | implemented, integration-tested locally (PostgreSQL 16) |
| S2b | Neo4j V0002 ontology constraints with down migrations (D files) | implemented; needs CI (no local Neo4j) |
| S3 | Exact finance helpers: EMI, amortization schedules, deposit maturity (Decimal, ROUND_HALF_UP) | implemented, unit-tested |
| S4 | Deterministic lifecycle simulator (9 source systems, corrections, late and duplicate deliveries, conflicts, missing fields, orphans, unverified cross-references), ground truth, landing service, dataset-derivation script | implemented, tested locally |
| S5 | Ingestion: contract validation, identity only through CIF or verified cross-reference, versioned/bitemporal writes, data-quality issues, party.changed outbox events | implemented, tested locally |
| S6 | Reconciliation checks 1-8 and injected-defect scoring; `dev.py ingest`, `dev.py reconcile` | implemented, tested locally |
| S7 | Customer list and graph on the canonical party model; worker projects party.changed; Neo4j V0003 and PostgreSQL 0004 retire the Phase 0 demo tables | implemented; graph parts need CI (no local Neo4j) |
| S8 | Runbook, status, decisions, phase report | this handoff |

"Implemented, tested locally" means it ran in the cloud sandbox against PostgreSQL 16 without
Neo4j. All slices then passed in CI on PR 3 (see below), so Phase 1 is verified in CI; it is
not yet verified on the owner's Windows device.

## Phase 1 CI results (PR 3, commit 925a28b, run 48232377979)
- ubuntu-24.04, `dev.py verify --ci` against PostgreSQL 18.7 and Neo4j 2026.10.2: every step
  passed; pytest 210 passed, 0 skipped, branch coverage 89.5%; vitest 16 passed; audits clean.
  Neo4j migrations V0001-V0003 applied; `dev.py seed --scale tiny` loaded 3,000 records and
  queued 29 party projections; Playwright smoke tests 3 passed (graph and table from Neo4j,
  axe, zero CSP violations).
- windows-2025: install, migrate, seed and `dev.py verify --ci` passed; pytest 210 passed,
  coverage 89.5%.

## Phase 1 actual results (2026-12-09, cloud sandbox, informal)
- Backend: ruff and ruff format clean; mypy --strict clean on Linux and `--platform win32`;
  import-linter 2 contracts kept. pytest 196 passed, 14 skipped (all 14 need Neo4j), branch
  coverage 85.4% (floor 80%).
- Web: tsc, eslint, vitest 16 passed, production build OK; generated client regenerated.
- Standard scale (1,000 retail + 100 corporate customers, 12 months): simulate 3.2 s; land
  247,948 records in 24.3 s (2,199 duplicate deliveries, 361 conflicting duplicates); load
  245,919 records and reject 2,024 in 100 s; reconcile 3.2 s. Every injected defect kind was
  detected with recall 1.0 and precision 1.0, and every balance and deposit break is explained
  by an injected defect. Synthetic data only: this shows the pipeline catches the defects the
  simulator injects, not how it performs on real bank data.
- `dev.py seed --scale tiny` then `dev.py reconcile` on the dev database: RESULT PASS.
- Not run in the sandbox: anything needing Neo4j, Playwright, Windows (all passed in CI).

## Phase 0 slices (merged)
| Slice | What | State |
|---|---|---|
| S0 | `dev.py doctor`: RAM/cores/disk minimums, version pins, ports, .env, ARM64 guard | verified (CI ubuntu) |
| S1 | Repo skeleton, exact pins, uv.lock, ruff/mypy strict, import-linter, pre-commit + gitleaks | verified (CI ubuntu) |
| S2 | Install/start/stop/status scripts, Windows and Ubuntu; services on 127.0.0.1, capped config | verified (CI ubuntu and windows-2025, owner Windows device) |
| S3 | Settings (synthetic-only guard), roles and databases (`init-db`, idempotent) | verified (CI ubuntu) |
| S4 | Async FastAPI core: JSON logs with redaction, RFC 9457 problems, security headers, health live/ready | verified (CI ubuntu) |
| S5 | Alembic + Neo4j migrations; RLS FORCE on every institution table; append-only audit | verified (CI ubuntu) |
| S6 | Cookie-session login (Argon2id, CSRF, origin check, rate limit, audit), scoped HS256 machine tokens | verified (CI ubuntu) |
| S7 | Worker: LISTEN/NOTIFY + polling, SKIP LOCKED leases, idempotent projection, quarantine, checkpoint | verified (CI ubuntu, real Neo4j) |
| S8 | Seeded synthetic simulator (outbox), customer list (RLS) and graph (read-only Neo4j) API | verified (CI ubuntu) |
| S9 | React web app (login, health, customers, Cytoscape graph + accessible table), generated client, demo mode | verified (CI ubuntu, Playwright) |
| S10 | `dev.py verify`, schemathesis contract fuzzing, Playwright + axe + CSP smoke tests, CI | verified (CI ubuntu and windows-2025; browser tests ubuntu only) |
| S11 | Status, ADRs, runbook, PR | done in this handoff |

"Verified" means it ran in GitHub Actions ubuntu-24.04 against native PostgreSQL 18.7 and Neo4j
Community 2026.10.2 (Java 21) with every service required, and passed.

## Phase 0 actual results (2026-12-08)
- CI ubuntu-24.04, `dev.py verify --ci`: ruff, ruff format, mypy --strict, import-linter,
  pytest 112 passed with 87% branch coverage (floor 80%), npm ci, eslint, tsc, vitest 16 passed,
  generated client current, pip-audit and npm audit clean.
- CI browser smoke tests (demo mode, Chromium, axe WCAG 2.1 AA, zero CSP violations): 3 passed
  (login and wrong password, sign in/health/sign out, customer graph and table from Neo4j).
  Run 48162019617, commit 447f881.
- Cloud sandbox (PostgreSQL 16, no Neo4j, informal only): pytest 100 passed and 12 skipped (all
  12 need Neo4j); Playwright login, health and sign-out passed.
- CI windows-2025 (PR 1, commit 456c89c): install.ps1 (EDB PostgreSQL 18.7, Neo4j zip as a
  service), doctor 16/16, init/migrate/seed, and `dev.py verify --ci` all passed: pytest 112
  passed, 88% coverage, vitest 16 passed, audits clean. The runner's own Java 21 was used, so
  the Temurin-through-winget step is still unverified.
- Owner device run (2026-12-09, Windows x64, repo on D:): install.ps1 completed: uv, Python
  3.14.10, 94 backend packages, .env, Node 26.14.0, Temurin 21.0.13 through winget (now verified),
  PostgreSQL 18.7 (EDB), Neo4j 2026.10.2 service on Java 21. Then start-services, init-db,
  migrate, seed-users, seed and demo: health page Ready (PostgreSQL and Neo4j up); rm.demo saw
  the seeded customer SIM-42-0001 and its graph (customer + 3 products) with the table view.
  Phase 0 is verified on the owner's Windows device (owner confirmed 2026-12-09). `dev.py verify`
  was not run on the device; it passes on the windows-2025 runner.

## Bugs found and fixed by the Phase 0 tests
- Neo4j would not start where another JDK is the default (CI had Java 17): Java 21 pinned (ADR-028).
- Windows only: install.ps1 dropped session-only tools from PATH; the worker closed its LISTEN
  connection before a cancelled wait unwound (broke Windows' select loop); mypy failed on a
  Linux-only call; schemathesis ran the app on the Proactor loop psycopg cannot use.
- Doctor read a Java error message as the Neo4j version: calendar-version match.
- Zod 4 and Cytoscape each caused a CSP violation: fixed without weakening the CSP (ADR-026).
- Sign-out left the user cached, so /login bounced back: session query cleared.
- A Neo4j outage returned 500: now 503 "Graph unavailable" with Retry-After.
- The OpenAPI document omitted the error responses the API really returns; machine tokens on
  browser-only endpoints got 400 instead of 403.

## Requirement coverage
- Phase 3: CORE-06 cross-sell candidates with evidence and eligibility (consent, complaint
  and stress blocks); CORE-07 churn attention flags (tiers, not probabilities, with unknowns
  and alternative explanations); CORE-08 explicit vs inferred needs kept separate and
  reviewable; deterministic policies and action ranking; CORE-05 decision snapshots tied to
  both time axes with replay; GOV-01/02 approved rule versions, audited reviews.
- Phase 2: CORE-02 identity resolution (exact trusted IDs and verified cross-references first,
  keyed-hash candidate matching with review, no name-only matching, merge/split lineage,
  corrections re-project the affected parties); CORE-05 bitemporal history (central temporal
  service, as-of graph reads, corrections preserved, current authorization on history);
  CORE-04 living graph (versioned relationships, rebuild equals live projection, idempotent and
  order-independent replay, measured projection lag); GOV-01 (compliance-only identity review,
  app role never writes identity facts) and GOV-02 (audited decisions, backup and restore).
- Phase 0 (foundation): GOV-01 tenant scope (RLS + app-layer checks), GOV-02 audit, outbox to
  graph projection with idempotent replay, synthetic-data guard.
- Phase 1: CORE-01 ontology v0 and canonical model (retail first, corporate ownership,
  directorship and employment supported); handbook §5 selective bitemporal facts with half-open
  intervals, preserved corrections and non-overlapping current versions; multi-source synthetic
  histories with ground truth, corrections, missing and conflicting records (ADR-004);
  data-quality issues instead of guesses; source reconciliation (Phase 1 exit criterion);
  exact money in minor units with ISO currency, no cross-currency sums; projection of current
  party state to Neo4j (CORE-02, LIVE foundation). Identity resolution beyond CIF and verified
  cross-references is Phase 2.

## Owner decisions needed
- ADR-009 (Neo4j version) is still proposed.
- Plan choices F1-F4 (5E): adviser sees all customers for review with a fixed purpose; plans
  expire after 30 days; wealth tools for signed-in users only; "accepted" records only.
- Review and merge the Phase 3 PR (after CI). ADR-029..041 accepted by the owner 2026-12-09.
- Run runbook section 9 on a Windows device.
- Rule thresholds are illustrative: a real approval needs a compliance reviewer.
- Phase 4 go-ahead given by the owner 2026-12-09, to start once the Phase 3 checks pass.
- Still open from planning: code licence, LLM gateway prices (D18; model and credit chosen, ADR-052 proposed),
  jurisdiction and data licences, production deployment target, ADR-009 (Neo4j version),
  FX rate source, optional dataset derivation (runbook section 7).

## Known gaps and risks
- Wealth 5E: plan status changes are audited in PostgreSQL but the graph shows each plan's
  current status (no status history on the node). Checks are the adviser's attestation; the
  platform does not verify conflicts itself. No real advice until legal and adviser approval
  gates pass. The graph test for goals and plans runs only where Neo4j is available (CI).
- Wealth 5B: all research is a synthetic fixture (no live feeds, no real prices, news or
  sentiment). Thresholds (sentiment minimum 50, stale after 400 / 180 / 14 days) are illustrative.
  Sector growth is output growth, never an investor return. Instruments are a catalog only;
  matching and scenarios come in 5C/5D. Research e2e runs only when the flag is on.
- Wealth 5A: questionnaire and thresholds are illustrative (owner decision); readiness is a
  discussion gate, not advice. Simulated fact-finds mark expenses and surplus as declared, so
  simulated customers stay "review required" until an RM verifies them. Holdings outside the
  bank are unknown unless declared. Wealth e2e runs only when the flag is on (CI runs core with
  it off).
- Insights are API-only; no screens until Phase 4. Owner feedback 2026-12-09: the current UI
  looks poor (one long unpaged customer list, overlapping graph labels). Phase 4 must add
  search, filters, paging, a proper graph layout and a polished design.
- Thresholds are illustrative and uncalibrated; no accuracy can be claimed from synthetic data.
- account.closed_on, card.status and loan.status are current values, so a closure learnt later
  can appear at an earlier cutoff; time-based facts are fully bitemporal.
- Only core-banking balances have a freshness check; CRM and complaint feeds have no heartbeat.
- Rule set editing has an API but no screen; approving needs a second compliance user.
- Identity review has an API but no screens yet (Phase 4 UI); the as-of graph is API-only.
- Match rules are deterministic and tested only on simulator scenarios (look-alikes, partial
  identity, duplicate onboarding); thresholds are not calibrated on real data.
- Historical graph reads show current node attributes (status, type); only relationships and
  profile facts are historical. Loans, cards and complaints have a single interval from their
  opening date and first load (no closing date modelled).
- Rows that existed before migration 0006 take first_known_at from ingested_at, which can be
  later than their first load: they appear slightly later in historical views, never earlier.
- The offline Neo4j dump needs Neo4j stopped (Community edition); without it a restore
  rebuilds the graph from PostgreSQL. Backups hold password hashes and keyed identity hashes:
  they stay in var/ and are never uploaded.
- Loading the standard scale takes about 100 s in the sandbox; Windows devices may be slower.
  Benchmark scale (10,000 customers) is defined but not run.
- The customer list returns the first 200 parties; search and paging come with the Phase 4 UI.
- Only verified corporate relations are projected; declared or disputed ones stay in
  PostgreSQL as data-quality evidence for Phase 2.
- Windows on ARM64 unsupported (no psycopg-binary win_arm64 cp314 wheel).
- Role-to-permission map and login rate limiter are Phase 0 placeholders (ADR-023).
- Bundle is ~1 MB (Cytoscape); code-splitting deferred.
- UI: in the graph, the customer's label can overlap other nodes (seen on the owner's device);
  more node kinds now make it likelier. Fix with the graph explorer work in Phase 4.

## Next smallest task (after approval)
Merge the 5E PR when CI is green (standing approval). Phase 5 is then complete; next is the
owner's call (ADR decisions for Phase 5, release gates in REQUIREMENTS_AND_GATES.md).

## Session handoff
Date / branch: 2026-12-09 / claude/project-thread-lm6ot4 (Phase 5E PR to main).
Commands: README quick start and docs/runbooks/local-setup.md (section 9 for Phase 3).

## No-admin Windows setup (separate PR from main, ADR-037 proposed)
- Implemented: `scripts/windows/install-user.ps1` (no elevation; zips under
  %LOCALAPPDATA%\finwoven-tools), user-mode start/stop/status, runbook section 2b, CI job
  windows-user (install under a basic-user token, then doctor, migrate, seed tiny, reconcile,
  integration tests, stop/start).
- Verified in CI (windows-2025, commit 592ea65): install ran non-elevated; doctor, migrate,
  seed tiny, reconcile PASS, 56 integration tests passed, stop/start cycle worked. Owner's work
  laptop run 2026-12-09: health up, customer list and graph render (merged as PR 5).
- Not verifiable here: AppLocker/WDAC or proxy rules on a specific managed laptop; the scripts
  report them with the site or folder to ask IT about.
