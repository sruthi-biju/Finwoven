# Finwoven threat model (Phase 6 S4, internal review)

Status: internal security review by the build agent, 2026-12-10 (plan choice H2). This is **not** an
external penetration test and not a compliance assessment (handbook §12). It covers the local-first
demonstration build (handbook §15.1 A1) with synthetic data only.

Scope: browser web app, FastAPI API, the one worker, PostgreSQL (canonical store, outbox, audit),
Neo4j (rebuildable projection), synthetic feeds (simulator, research fixtures), the optional LLM
gateway adapter (disabled by default), backups and the `dev.py` operator commands.

Out of scope for this build: real identity provider and MFA, TLS between services (all bound to
127.0.0.1), encryption at rest, a secret manager, hosting and network controls. These are handbook
§12 production gates and stay open until a pilot deployment review.

## Trust boundaries

1. Browser to API (cookie session, CSRF token, Origin check, strict CSP).
2. Machine client to API (HS256 bearer, scoped, short-lived; tools only).
3. API and worker to PostgreSQL (separate roles; RLS FORCE on institution_id; SET LOCAL per transaction).
4. API to Neo4j (read-access sessions; worker is the only writer; all Cypher in `app/graph/queries.py`).
5. Feeds into ingestion (synthetic source files, research fixtures): untrusted until validated.
6. API to LLM gateway (only when FINWOVEN_LLM_ENABLED=true; rewording of verified statements only).
7. Operator commands on the device (`dev.py`): trusted local user with `.env` access.

## STRIDE by component

| Component | Threat | Control in this build | Evidence (tests) |
| --- | --- | --- | --- |
| Web + API auth | **S**poofing: stolen or fixed session | Argon2id, Postgres-stored hashed sessions, `__Host-` cookie Secure/HttpOnly/SameSite=Strict, rotation on login, expiry, login rate limit per account and address | tests/security/test_auth.py |
| Web + API | **T**ampering: cross-site writes | CSRF token and allowed Origin on every unsafe method | tests/security/test_route_matrix.py (every unsafe route), test_auth.py |
| Web | **T**ampering: script injection | Strict CSP, no inline scripts, React escaping; no Swagger UI | test_route_matrix.py `test_security_headers_on_every_kind_of_response` |
| API | **E**levation: role or scope bypass | Server-side permissions per route, customer scope (RM assigned, manager branch, compliance with purpose, adviser fixed purpose, admin none), RLS underneath | test_route_matrix.py (every route x role x machine), test_scope_matrix.py, test_rls.py |
| API | **I**nformation disclosure: admin or machine sees customer or wealth data | Admin has no customer scope; machine clients get no wealth data and no SSE | test_route_matrix.py, test_wealth_invariance.py |
| API | **R**epudiation | Insert-only audit_event for reads with purpose, writes, tool calls, logins; NUL-safe details | test_auth.py, integration audit assertions |
| PostgreSQL | **I**nformation disclosure across institutions | RLS FORCE on institution_id; worker uses a SECURITY DEFINER helper, not an RLS exception | test_rls.py |
| Neo4j | **T**ampering via query text | Only parameterised queries from one module; API sessions read-only; no model-generated Cypher | test_graph_access.py (CI, needs Neo4j) |
| Assistant + tools | **E**levation via prompt injection | Deterministic routing; tools take typed arguments only (extra fields refused); notes and research text returned marked `untrusted`; tools write nothing | tests/integration/test_assistant.py, test_tools.py, tests/security/test_prompt_injection.py |
| LLM adapter | **I**nformation disclosure to a vendor | Disabled by default; never sees question text, notes, keys or other customers; output must keep the same numbers and ids or is discarded; spend cap | tests/unit/test_llm_adapter.py, tests/integration/test_llm_gateway.py |
| Wealth | **E**levation: adviser writes calculations | Advisers write only plan reviews (ADR-064) | test_route_matrix.py (finding F-1 below) |
| Ingestion | **T**ampering: malformed or conflicting feeds | Contracts validate every record; conflicting redelivery rejected; idempotent replay | tests/integration/test_research.py, test_reconciliation.py |
| Worker | **D**enial of service: backlog | Outbox SKIP LOCKED leases, projection lag exposed on health | bench report (docs/benchmarks/) |
| API | **D**enial of service: login brute force, big requests | Login rate limit; bounded page sizes and tool row caps | test_auth.py |
| Repository | **I**nformation disclosure: committed secrets or real data | `.env` git-ignored, template unfilled, synthetic data only | tests/security/test_secret_scan.py |
| Dependencies | Supply chain | Exact pins, one lock file per stack, Actions pinned to SHAs; audits below | pip-audit, npm audit (findings table) |
| Backups | **I**nformation disclosure / loss | Local folder under var/backups, restore drill | Phase 2 restore tests; S5 drill |

## Findings (2026-12-10)

| ID | Severity | Finding | Status |
| --- | --- | --- | --- |
| F-1 | Medium | The adviser role could POST readiness checks and allocation scenarios, which store records. ADR-064 says advisers write nothing except plan reviews. | Fixed (commit 0e4530b): both endpoints refuse advisers; the web hides the buttons. Covered by test_route_matrix.py. |
| F-2 | Low | The wealth sector dossier tool returned third-party research text (event titles, counterevidence) without the `untrusted` marking that core tools use for notes. No model reads it today. | Fixed (commit f1daf29): items marked `untrusted`, limitation added; test_prompt_injection.py. |
| F-3 | Medium (dev tooling only) | npm audit: the client generator (@hey-api/openapi-ts, dev dependency) pulled cross-spawn 7.0.6 (Windows command injection advisories) and js-yaml 4.2.0 (CPU exhaustion). Runtime bundle: 0 vulnerabilities. | Fixed: npm `overrides` pin cross-spawn 7.1.2 and js-yaml 4.3.3 (patch releases in the same major); npm audit now reports 0; client regenerates unchanged. |
| F-4 | Info | pip-audit of the locked backend dependencies (uv export, 94 packages): no known vulnerabilities. | Re-run before each release. |
| F-5 | Info | Secret scan of all tracked files: no credential shapes, only reserved example email domains, no tracked `.env`. | Enforced by test_secret_scan.py on every CI run. |

## Residual risks (open, need a pilot decision)

- No MFA or enterprise identity provider; local passwords only (IdentityProvider interface is ready).
- No TLS or encryption at rest on the device; acceptable only for synthetic data on localhost.
- Neo4j Community has no per-user database security; the API relies on read-only sessions and
  server-side scope filtering (handbook §12).
- Single-device backups with no off-site copy.
- The internal review is not a penetration test; an independent test is a stage 7 gate.
