# Project status — initial handoff
Last updated: 2026-12-08
Phase: 0 — not started. This pack contains specifications only; no application, repository, runtime or tests verified.
Approved baseline: SOLUTION_HANDBOOK.md v0.2. Core P0 mandatory; wealth P1 committed. See REQUIREMENTS_AND_GATES.md.

## Current task
Inspect local prerequisites, propose repo structure and pinned compatible versions, then scaffold a minimal runnable local system with synthetic-only configuration, health checks and smoke tests.

## Phase 0 planning (2026-12-08) — PLANNED only
- Plan doc: "Finwoven Phase 0 Implementation Plan" (Claude Docs, project). Handoff: handoff/PHASE0_CLAUDE_CODE_HANDOFF.md. Prompts: BUILD_PROMPTS.md. Rules: CLAUDE.md.
- Handbook v0.2.2 = v0.2 + A1 local-first (ADR-014) + A2 review hardening (ADR-010, 011, 013, 015-020), both owner-approved; requirements unchanged.
- Platform: native Windows 10/11 on several devices (minimum 8 GB RAM, 4 cores, 10 GB disk); CI ubuntu-24.04 always, windows-2025 on PRs to main. Product name: Finwoven (package/identifier prefix `finwoven`, ADR-021). Repo: https://github.com/sruthi-biju/Finwoven (exists; nothing pushed by Claude).
- Stack: PostgreSQL 18.7 + Neo4j Community 2026.10.2 as Windows services (Java 21); uv + Python 3.14; async FastAPI + worker (LISTEN/NOTIFY); cookie-session login; Postgres RLS; read-only graph access from API; Node 26 + shadcn/ui + @hey-api client; demo mode served by FastAPI with strict CSP.
- Versions read from official sources 2026-12-08; not installed or tested together. No repo exists; no code run.
- Still open: CSP style exception (only if needed), code licence, runtime LLM provider/budget, jurisdiction/licences, production deployment target.

## Open decisions
- Exact versions, local RAM/storage and operating environment to verify.
- Runtime LLM provider/model and budget (disabled until configured); separate from Claude coding subscription.
- Jurisdiction, market data licenses, live identity provider and enterprise graph licensing pending.
- No real customer data or real predictive validation available.

## Session handoff template
Date / branch / commit:
Task and requirement IDs:
Implemented files:
Commands and actual test results:
Unrun tests / blockers:
Decisions and changed assumptions:
Next smallest task:
