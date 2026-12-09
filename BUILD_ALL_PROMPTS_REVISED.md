# Finwoven — build prompts, one phase at a time (revised 2026-12-08)

Revised copy of `BUILD_ALL PROMPTS.md` (original kept unchanged). Aligned with:
SOLUTION_HANDBOOK.md v0.2.2 (v0.2 + A1 local-first §15.1 + A2 review hardening §15.2), DECISIONS.md through ADR-021,
CLAUDE.md, PROJECT_STATUS.md, BUILD_PROMPTS.md (Phase 0 slices P0-S0..S11), handoff/PHASE0_CLAUDE_CODE_HANDOFF.md
and the "Finwoven Phase 0 Implementation Plan" doc. Requirement IDs are from REQUIREMENTS_AND_GATES.md.

Product name Finwoven; repo https://github.com/sruthi-biju/Finwoven; identifier prefix `finwoven` (ADR-021).

## Rules for every phase
- Start by reading CLAUDE.md, PROJECT_STATUS.md, DECISIONS.md and the handbook sections named in the phase.
- State scope, requirement IDs, affected files and tests before writing code.
- Ask the owner whenever anything is unclear. Never guess or invent a solution, version, API or data source.
- One phase = one branch and one pull request; one commit per slice. Ask before merging.
- Stop at the end of every phase and wait for the owner's explicit approval before starting the next.
- Report real command output. Keep PLANNED, IMPLEMENTED and VERIFIED separate; VERIFIED needs command, commit and result.
- Native local services only (no Docker, Compose, WSL requirement, Kubernetes or cloud). Synthetic data only. Git-ignored .env.
- The running app uses real PostgreSQL and Neo4j; static JSON or mock services only inside tests.
- Update PROJECT_STATUS.md at every handoff; new material choices get an ADR in DECISIONS.md (proposed until the owner accepts).
- Finish with: changes, files, commands and observed results, requirement coverage, unresolved risks, next smallest task.

## Planning prompt — DONE 2026-12-08
Output exists: the Phase 0 plan doc, handoff/PHASE0_CLAUDE_CODE_HANDOFF.md, CLAUDE.md, BUILD_PROMPTS.md, ADR-009..021.
Reuse only to re-plan: "Read the handbook v0.2.2, REQUIREMENTS_AND_GATES.md, PROJECT_STATUS.md and DECISIONS.md. Confirm P0 banking scope
separately from the P1 wealth module, then update the plan, pins and open decisions. Do not write application code."

## Phase 0 — native local scaffold (handbook §15 step 1, §15.1, §15.2)
Read CLAUDE.md, BUILD_PROMPTS.md and the Phase 0 handoff. Inspect installed tools and git status. Re-check each agreed pin against its
official registry when installing it; if a pin cannot be installed or conflicts, stop and ask (do not substitute a version).
Implement slices P0-S0..S11 exactly as in BUILD_PROMPTS.md:
doctor; repo skeleton (.gitignore, .gitattributes, .env.example, pre-commit, import-linter); Windows PowerShell and Ubuntu scripts to
install/start/stop/status native PostgreSQL 18.7 and Neo4j Community 2026.10.2 (Java 21) bound to 127.0.0.1; init-secrets and init-db
(roles finwoven_migrator/app/worker, DBs finwoven and finwoven_test); uv + Python 3.14 async FastAPI with JSON logs, RFC 9457 errors and
health live/ready; Alembic baseline with FORCE RLS on institution_id and the Neo4j migration runner; cookie-session login (Argon2id,
__Host-finwoven_session, CSRF, rate limit, audit, IdentityProvider seam; HS256 only for tests/machine clients); async worker with
LISTEN/NOTIFY + poll, SKIP LOCKED lease, idempotent MERGE, quarantine, read-only API graph sessions and the Cypher allowlist; seeded
simulator writing one SYNTHETIC customer through outbox -> worker -> Neo4j with the data-mode guard; Node 26 Vite/React/TS 6.0.3/
Tailwind 4/shadcn/ui web app (login, health, customer graph + accessible table) using the @hey-api client, served in demo mode by
FastAPI with strict CSP; `dev.py verify` and GitHub Actions (ubuntu-24.04 every push/PR, windows-2025 on PRs to main, SHA-pinned).
No runtime LLM, no business features, wealth flag off. Exit (REQUIREMENTS_AND_GATES phase 0): fresh device install -> init-secrets ->
start-services -> doctor -> init-db -> migrate -> seed-users -> seed -> demo works -> verify green, on at least one Windows device and
both CI jobs on the same commit. Stop and wait for approval.

## Phase 1 — ontology and data contracts (CORE-01; handbook §4, §6, §7)
Design ontology v0 (retail first; corporate Organization/OWNS/DIRECTOR_OF/EMPLOYED_BY supported) and canonical PostgreSQL schemas for
every CORE-01 source: customer master, accounts, loans, deposits, cards, wealth holdings, insurance, transactions, interactions,
complaints and CRM. Stable IDs, source system + version + timestamps (provenance), exact money (minor units/Decimal + ISO currency,
dated FX), bitemporal columns where the handbook requires them (valid and system intervals, half-open, UTC), institution_id + RLS on
every new table. Extend `finwoven_sim` into a coherent lifecycle simulator: deterministic seeds, labelled ground truth kept separate,
corrections, late, missing and conflicting records, data-quality cases; no real personal data, no demographic-to-risk mapping.
Alembic and Neo4j migrations with up/down tests; small fixture scale in tests; documented commands for larger generation.
Exit: source reconciliation tests pass. Stop and wait for approval.

## Phase 2 — identity and living temporal graph (CORE-02, CORE-04, CORE-05, GOV-02; §4, §5, §6)
Identity resolution with ambiguous-match quarantine and no name-only merges; canonical records; outbox worker projection to Neo4j
(worker is the only writer, Cypher allowlist); replay, reconciliation and rebuild; centralised bitemporal query and correction service;
projection lag exposed via API. Tests: false merges, late-arriving events, duplicate replay, interval boundaries and overlaps, historical
correction, tenant isolation (RLS + Neo4j namespace), current authorisation on historical retrieval, rebuild equals live projection.
Add `dev.py backup` / `restore` (pg_dump + neo4j-admin dump) with a restore drill. Report measured lag. Stop and wait for approval.

## Phase 3 — core intelligence (CORE-06, CORE-07, CORE-08; §8)
Deterministic SQL/Python engines: cross-sell candidates with evidence and eligibility, churn risk flags (not calibrated probabilities)
with unknowns and alternative explanations, explicit vs inferred needs kept separate and reviewable, deterministic policies and action
ranking, evidence records and decision snapshots tied to both time axes. Tests for positive, negative, blocked, missing and stale cases.
No LLM in core decisions. No accuracy claims from synthetic data. Stop and wait for approval.

## Phase 4 — core application and governed AI (CORE-03, CORE-09, CORE-10, GOV-01; §9, §10, §11)
Accessible RM portfolio, Customer 360 with reconciled totals (joint holdings, currencies), Cytoscape dual-time graph explorer with table
equivalents, evidence panel, action queue and feedback, using shadcn/ui and the generated client under strict CSP. Scoped typed tools and
one configurable LLM adapter (disabled by default; no provider keys in the repo). Before enabling any provider, ask the owner to decide
provider, model and budget (open decision D18). Tests: server-side tenant/customer/purpose authorisation on SQL, graph, tools, exports,
SSE and history; prompt injection; tool bounds; no arbitrary SQL/Cypher; citations and abstention; axe. Every P0 requirement passes with
wealth and LLM disabled before Phase 5. Stop and wait for approval.

## Phase 5 — Behavioral Wealth Intelligence (WEALTH-01..07; §18) — one sub-phase per PR, approval after each
Behind FINWOVEN_FEATURE_WEALTH; core P0 suite re-run with the flag off at the end of every sub-phase. Order from §18.11:
- 5A Profile, goals, questionnaire, risk willingness/capacity/knowledge, readiness, horizons (short 6m–<3y, medium 3–<10y, long 10–25y,
  immediate liquidity <6m) and suitability gates; missing inputs abstain; no inference from gender, age, education, occupation or social media. (WEALTH-01)
- 5B Sector catalog, dated source evidence, news/policy/tech events, forecasts kept apart from facts, aggregate sentiment, corrections;
  synthetic research labelled; source rights recorded; stale data blocks affected outputs. (WEALTH-02)
- 5C Explicit interest feedback, instrument comparison (stocks, IPO, MF, ETF; pre-IPO research-only) and constrained allocation
  scenarios with liquidity, fees, exposure overlap, concentration and emergency reserve; exact sums; infeasible returns no plan. (WEALTH-03, 04)
- 5D Neutral education, pre/post measurement, voluntary no-action counted, no causal or suitability overclaim. (WEALTH-05)
- 5E RM game plan with human adviser review, wealth graph lens, source-dated UI, tools, outcomes, demographic invariance tests. (WEALTH-06, 07)
Personal social connector stays disabled (step G deferred until privacy review). No real advice until LIVE-01 gates pass.

## Phase 6 — hardening (PERF-01, GOV-02; §12, §13, §14)
Mixed-workload benchmark (Locust) on stated hardware against §14 targets, security review and restore/recovery drills; record results vs
targets per device; dependency licence inventory; operational runbook; cost estimate from actual usage; institution pilot blockers
(LIVE-01). No production-ready claim without the handbook gates. Stop and wait for approval.

## New session / review prompt
Read PROJECT_STATUS.md, DECISIONS.md, the current branch, open PR and git diff, and the applicable requirements. Summarise verified vs
unverified work, identify regressions, then propose the next smallest task. Review independently for correctness, security, temporal
semantics, cost and missing tests. Do not edit until requested.
