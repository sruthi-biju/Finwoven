# Project status
Last updated: 2026-12-09
Phase: 0 (native environment, connectivity, initialization) merged to main 2026-12-09 (PR 1).
Phase 1 not started: waits for the owner's explicit go-ahead. Not production-ready.
Approved baseline: SOLUTION_HANDBOOK.md v0.2.2 (A1 local-first, A2 review hardening).
Core P0 mandatory; wealth P1 committed. See REQUIREMENTS_AND_GATES.md.

## Phase 0 slices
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

## Actual results (2026-12-08)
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

## Requirement coverage in Phase 0 (foundation only)
GOV-01 tenant scope (RLS + app-layer checks), GOV-02 audit (append-only, login events),
CORE-02/LIVE outbox to graph projection with idempotent replay (foundation), synthetic-data
guard. No banking domain model yet (Phase 1).

## Owner decisions needed
- Phase 0 PR merged by the owner 2026-12-09; ADR-022..028 accepted 2026-12-09.
- Explicit go-ahead to start Phase 1.
- Run the Windows setup once on one device (docs/runbooks/local-setup.md) and paste the output.
- Still open from planning: code licence, runtime LLM provider and budget (Phase 4),
  jurisdiction and data licences, production deployment target, ADR-009 (Neo4j version) status.

## Known gaps and risks
- Windows path verified on the windows-2025 runner only; a real device may differ (Temurin
  through winget, antivirus, existing PostgreSQL/Java installs).
- Windows on ARM64 unsupported (no psycopg-binary win_arm64 cp314 wheel).
- Role-to-permission map and login rate limiter are Phase 0 placeholders (ADR-023).
- Bundle is ~1 MB (Cytoscape); code-splitting deferred.
- UI: in the graph, the customer's label can overlap product nodes (seen on the owner's device).
  Fix with the graph explorer work in Phase 4 (label placement and layout spacing).

## Next smallest task (after approval)
Phase 1: ontology v0 and data contracts with coherent multi-source synthetic fixtures (CORE-01).

## Session handoff
Date / branch: 2026-12-08 / claude/project-thread-lm6ot4 (PR to main).
Commands: see README quick start and docs/runbooks/local-setup.md.
