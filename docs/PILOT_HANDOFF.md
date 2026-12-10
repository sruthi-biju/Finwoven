# Finwoven pilot handoff (Phase 6, 2026-12-10)

**Status: not production-ready.** Phases 0 to 6 of the handbook sequence (§15) are built and
tested on synthetic data on a local device. Stage 7 (an authorized enterprise pilot) has not
started and needs every item under "Before a pilot" below. Nothing here has been run on real
banking data, and no result here proves real-world model or business performance.

Words used below: **implemented** = code exists; **verified** = an automated test or a recorded
run passed, with its location; **not verified** = no evidence yet.

## What exists

- Native local stack (ADR-014, A1): PostgreSQL canonical store with RLS, outbox, one worker,
  Neo4j projection, FastAPI API, React web app served by the API in demo mode. Windows and Ubuntu
  scripts; CI on ubuntu-24.04 and windows-2025 (elevated and non-admin).
- Core banking intelligence (P0): ingestion of eleven synthetic sources, identity resolution
  with review, bitemporal service, Customer 360, living graph and explorer, deterministic
  cross-sell, churn indicators and needs with evidence, action queue, typed tools and a
  deterministic assistant (LLM adapter off by default).
- Behavioral Wealth Intelligence (P1, behind `FINWOVEN_FEATURE_WEALTH`): fact-find and readiness,
  sector research, interest and product comparison, constrained allocation scenarios, neutral
  education and awareness measurement, meeting plans with adviser review, wealth tools and graph
  lens, and (Phase 6) erasure on request.
- Phase 6: benchmark harness and GitHub bench job, internal security review, retention policy
  for every table, wealth erasure with four eyes, timed restore drill, backup pruning.

## Requirement evidence

| ID | State | Evidence (tests run in CI on every push; graph tests need Neo4j, so CI only) |
| --- | --- | --- |
| CORE-01 | verified (synthetic) | tests/integration/test_simulator_and_customers_api.py, test_reconciliation.py, test_canonical_schema.py |
| CORE-02 | verified (synthetic) | tests/unit/test_identity_matching.py, tests/integration/test_identity_review.py. Precision target ≥99.9% is not claimed: synthetic labels only |
| CORE-03 | verified (synthetic) | tests/integration/test_customer_overview.py |
| CORE-04 | verified (synthetic) | tests/integration/test_outbox_worker.py, test_versioned_graph.py, test_graph_rebuild.py, test_reconciliation.py |
| CORE-05 | verified (synthetic) | tests/integration/test_temporal_service.py, tests/unit/test_temporal_points.py |
| CORE-06..08 | verified (synthetic) | tests/unit/test_engines.py, tests/integration/test_insights.py, test_insight_scenarios.py. Thresholds illustrative, uncalibrated |
| CORE-09 | verified (synthetic) | tests/integration/test_actions.py, web e2e apps/web/e2e/smoke.spec.ts |
| CORE-10 | verified (synthetic) | tests/integration/test_tools.py, test_assistant.py |
| GOV-01 | verified (synthetic) | tests/security/test_scope_matrix.py, test_route_matrix.py, test_rls.py, test_graph_access.py, test_prompt_injection.py |
| GOV-02 | verified (synthetic) | audit: tests/security/test_auth.py; retention: tests/unit/test_retention_policy.py, tests/integration/test_retention_jobs.py; deletion: tests/integration/test_wealth_erasure.py; backup/restore: tests/integration/test_backup_restore.py, CI restore drill, `dev.py drill`; secrets: tests/security/test_secret_scan.py |
| WEALTH-01..07 | verified (synthetic) | tests/unit/test_suitability.py, test_allocation.py, test_education_metrics.py, test_wealth_plans.py; tests/integration/test_wealth_api.py, test_research.py, test_allocation_api.py, test_education_api.py, test_wealth_plans_api.py; tests/security/test_wealth_invariance.py. Questionnaire and thresholds illustrative and unvalidated |
| PERF-01 | see docs/benchmarks/ | Measured by the GitHub bench job on a GitHub-hosted runner at benchmark scale; results and failures recorded there. Not an SLA |
| LIVE-01 | not started | Everything under "Before a pilot" |

## Security review (internal, not a penetration test)

docs/security/threat-model.md: STRIDE by component with test evidence. Findings fixed in Phase 6:
advisers could store readiness checks and scenarios (F-1); research text in the wealth dossier
tool was not marked untrusted (F-2); dev-only npm packages had advisories (F-3, pinned to patched
releases); expired login sessions were never purged (ADR-070). pip-audit and npm audit report no
known vulnerabilities as of 2026-12-10.

## Recovery

- Backup: `dev.py backup` (PostgreSQL dump with manifest and checksums; optional offline Neo4j dump).
- Restore: `dev.py restore --yes` then migrate and graph rebuild (runbook section 8).
- Drill: `dev.py drill` (timed, scratch database, row counts). Benchmark-scale times: docs/benchmarks/.
- Pruning: `dev.py backup --prune-days N [--yes]`.
- RPO and RTO are not set: they are agreed with the institution (handbook §14).

## Before a pilot (open, owner and institution decisions)

1. Institution authorization for real data, data contracts per source, legal, privacy and
   licensing review (handbook §12, LIVE-01).
2. Identity provider with MFA behind the existing IdentityProvider interface; TLS; encryption at
   rest; a secret manager; hosting approved by the institution (Neo4j edition and HA decision,
   ADR-009 still proposed).
3. Legal retention periods for "record" tables (docs/governance/retention-policy.md), a purge
   for processed outbox events, off-site backups.
4. Independent penetration test.
5. Calibration and validation on real data: insight thresholds, identity precision, the risk
   questionnaire and suitability policy (currently illustrative), with compliance approval.
6. Adviser and legal approval gates before any real investment advice (wealth constraints).
7. LLM decision D18 (provider, base URL, prices, data residency) if the optional rewording is
   wanted; it stays off otherwise.
8. User acceptance with relationship managers, compliance and advisers.

## Running it

docs/runbooks/local-setup.md (sections 1 to 17). Owner's devices: Windows, PowerShell; the
work laptop uses the no-admin setup (section 2b).
