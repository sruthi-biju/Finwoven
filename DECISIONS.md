# Architecture decision register
Accepted design baseline (not implementation verification):
- ADR-001: modular monolith + one worker; defer distributed infrastructure.
- ADR-002: PostgreSQL canonical local store/outbox; Neo4j rebuildable connected projection.
- ADR-003: selective bitemporal facts and relationships; deterministic temporal service.
- ADR-004: synthetic coherent data first; licensed/public references only with permitted use.
- ADR-005: deterministic core engines, one governed LLM adapter; no autonomous transactions.
- ADR-006: Cytoscape.js with Obsidian-inspired UI, no Obsidian vault synchronization.
- ADR-007: wealth module committed P1; independent core P0 release gates; responsible suitability and neutral education.
- ADR-008: local development first; enterprise deployment and licenses gated by pilot evidence.

## Accepted
- ADR-014 (accepted 2026-12-08, approver: sruthi): Local-first development, Amendment A1. Context: demonstration on several Windows devices; owner instruction "locally deploying this for demonstration purposes hence no docker". Decision: no Docker/Compose/Kubernetes/cloud in initial development; native PostgreSQL and Neo4j services bound to localhost; Python venv; native FastAPI + worker; Vite; git-ignored .env; per-platform install/start/stop/db-init scripts; minimal configurable resources; deployment-independent code. Requirements unchanged; no static JSON or mock services in the running app (test doubles in tests only). Tradeoffs: per-device install effort and OS differences vs container overhead (Windows CI added by ADR-015). Consequences: handbook v0.2.1 (§2, §3, §12, §13, §15, §15.1); testcontainers dropped; ADR-008 local development first is reinforced. Rollback: a later deployment ADR may add containers without code changes. Tests: dev.py doctor, integration tests against native DBs, CI install.sh.

- ADR-010 (accepted 2026-12-08, sruthi, via independent review): uv 0.13.13 with one universal uv.lock; Python 3.14 installed by uv. Replaces pip-tools, whose lockfiles are per-platform and can fail hash-checked installs across Windows/Linux. Rollback: export requirements from uv.lock.
- ADR-011 (accepted 2026-12-08): Node 26 LTS (Node 24 entered maintenance 2026-10-20); TypeScript 6.0.3 until typescript-eslint supports 7; React Router + TanStack Query.
- ADR-013 (accepted 2026-12-08): Cookie-session login (Argon2id, Postgres sessions, __Host- cookie Secure/HttpOnly/SameSite=Strict, CSRF, rate limit, audit) behind an IdentityProvider interface for OIDC later; HS256 bearer tokens only for tests and scoped machine clients. Ref: RFC 10017 (BCP 212). Keycloak rejected for now (extra ~1 GB Java process on 8 GB devices).
- ADR-015 (accepted 2026-12-08): Windows operations. Neo4j and PostgreSQL as Windows services (Neo4j under a dedicated non-LocalSystem account); .gitattributes for line endings; CI ubuntu-24.04 on every push/PR and windows-2025 on PRs to main only (cost). Neo4j tests use a test-<run id> institution namespace with targeted cleanup (Community has one user database).
- ADR-016 (accepted 2026-12-08): Frontend libraries shadcn/ui (generated into repo), TanStack Table, react-hook-form + zod, @hey-api/openapi-ts client. openapi-typescript rejected (requires TypeScript 5). MUI/Mantine rejected (conflict with Tailwind).
- ADR-017 (accepted 2026-12-08): PostgreSQL row-level security on institution_id with FORCE ROW LEVEL SECURITY; SET LOCAL frip.institution_id per transaction; app roles cannot bypass. GOV-01 defence in depth; app-layer authorization still required.
- ADR-018 (accepted 2026-12-08): Neo4j Community lacks fine-grained roles, so the app enforces: API read-access sessions only, worker sole writer, Cypher only from graph/queries.py allowlist, parameterised. Tests prove API write is rejected.
- ADR-019 (accepted 2026-12-08): Demo mode serves the built frontend from FastAPI (same origin) with strict CSP and security headers; Vite dev server only for development. A narrow style-src exception requires its own ADR if needed.
- ADR-020 (accepted 2026-12-08): Async-first backend (async SQLAlchemy/psycopg 3, async Neo4j driver); RFC 9457 problem+json errors; worker wakes on PostgreSQL LISTEN/NOTIFY with polling fallback; no broker.

- ADR-021 (accepted 2026-12-08, sruthi): Product and repository name Finwoven. Repo https://github.com/sruthi-biju/Finwoven. Identifier prefix `finwoven` for packages (e.g. simulator `finwoven_sim`), env vars `FINWOVEN_*`, databases `finwoven`/`finwoven_test`, roles `finwoven_migrator`/`finwoven_app`/`finwoven_worker`, Postgres setting `finwoven.institution_id`, cookie `__Host-finwoven_session`. The handbook title "Financial Relationship Intelligence Platform" describes the product; requirement IDs (CORE-, GOV-, WEALTH-, PERF-, LIVE-) are unchanged. Earlier ADR text using `frip` identifiers is read as `finwoven`.

- ADR-022 (accepted 2026-12-09, approver: sruthi, Phase 0): Login under FORCE RLS. A user's institution is unknown before login, so three SECURITY DEFINER functions (auth_lookup_user, auth_lookup_session, auth_record_event) owned by finwoven_migrator, fixed search_path, EXECUTE granted only to finwoven_app, return the minimum columns. The migrator has USING (true) policies for migrations and seeding; the worker has a dispatcher policy on outbox_event only. Risk: definer functions bypass RLS, so they stay narrow and are covered by tests/security/test_rls.py and test_auth.py. Rollback: replace with an OIDC provider that supplies the institution claim (ADR-013 seam).
- ADR-023 (accepted 2026-12-09, approver: sruthi, Phase 0): Placeholders until the authorization phase: role-to-permission map in code (rm, manager: customer:read; compliance: customer:read, audit:read; admin: audit:read) and an in-memory sliding-window login limiter (per process, resets on restart; acceptable for one local API process). Both are replaced by policy-backed and PostgreSQL-backed versions before any multi-process run.
- ADR-024 (accepted 2026-12-09, approver: sruthi): Additions beyond the handoff pin list, all exact: sqlalchemy[asyncio] extra (pulls greenlet, required by SQLAlchemy async); @types/react 19.3.3, @types/react-dom 19.3.0, @types/node 26.6.11 (TypeScript types only, dev); pre-commit hooks ruff-pre-commit v0.17.6 and gitleaks v8.30.1 (secret scanning before commit). Rollback: remove the hook or package; no runtime behaviour depends on the @types or hooks.
- ADR-025 (accepted 2026-12-09, approver: sruthi): shadcn/ui components are copied from the shadcn-ui/ui repository at tag shadcn@4.24.1 (commit a3ba5d44947e53034ac124f728e20b3b5b20e53f) instead of running the shadcn CLI, so the source is pinned and reviewable (apps/web/src/components/ui/README.md). Same components and licence (MIT); updating means re-copying from a newer tag.
- ADR-026 (accepted 2026-12-09, approver: sruthi): Strict CSP kept without exceptions (ADR-019). Zod 4 runs in jitless mode because its `new Function` capability probe is reported as a CSP violation under script-src 'self'; the browser smoke tests fail on any CSP violation. Cytoscape 3.35 injects a one-rule inline <style> unless an element with id __________cytoscape_stylesheet exists, so index.html carries that marker and the rule (position: relative on its container) lives in src/index.css; verified with and without the marker under the same CSP. Cost: slightly slower validation of small forms (negligible); the marker must be kept if Cytoscape is upgraded.
- ADR-027 (accepted 2026-12-09, approver: sruthi): Simulator defaults to INR and the Faker en_IN locale (configurable); all names are synthetic and labelled "(synthetic)". Windows ARM64 devices are unsupported until psycopg-binary 3.3.x publishes a win_arm64 cp314 wheel; dev.py doctor fails fast there.
- ADR-028 (accepted 2026-12-09, approver: sruthi): Neo4j runs on an explicitly chosen Java 21 (FINWOVEN_JAVA_HOME; systemd drop-in on Ubuntu, JAVA_HOME at service install on Windows) because devices and CI runners often default to another JDK, which Neo4j 2026.x refuses. A Neo4j outage returns 503 problem+json ("Graph unavailable", Retry-After) while PostgreSQL-backed reads keep working.

## Proposed (pending sruthi approval)
- ADR-009: Neo4j Community 2026.10.2 with Java 21; fallback 5.26 LTS if driver 6.x ready check fails.
- ADR-012: superseded by ADR-014 (everything runs natively).

## New ADR template
ID / date / status (proposed, accepted, superseded)
Context and requirement IDs
Options and tradeoffs (cost, security, performance, complexity)
Decision and approver
Migration / rollback / tests
