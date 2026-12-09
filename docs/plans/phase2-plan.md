# Phase 2 plan: identity and the living temporal graph (CORE-02, CORE-04, CORE-05, GOV-02)

Status: PLANNED (2026-12-09). The owner said "start phase 2" on 2026-12-09.
Sources: BUILD_ALL_PROMPTS_REVISED.md Phase 2; SOLUTION_HANDBOOK.md §4 (identity resolution),
§5 (living bitemporal graph), §6 (event pipeline), §11 (API sketch), §15 step 2; CLAUDE.md.

## Goal and exit criterion
Source identities resolve to canonical parties with no false merges, ambiguous matches wait for
a person, every fact can be read "as valid on date V, as known at time K", corrections keep
history, and the Neo4j projection can be replayed, rebuilt and reconciled with its lag visible.
Exit (handbook §15 step 2): duplicate, late correction, replay and reconciliation tests pass;
rebuild equals live projection; backup and restore drill passes.

## Not in Phase 2
- Snapshot comparison (`POST /customers/{id}/graph/compare`), Customer 360 totals and the graph
  explorer UI with time controls: Phase 4. Phase 2 gives the API and service underneath.
- Insights and their invalidation: Phase 3. Phase 2 records which parties a correction or merge
  touches, so Phase 3 can mark their insights stale.
- Policy-backed permissions (ADR-023 placeholder stays; one new permission is added in code).

## Slices (one commit each, one PR for the phase)
| Slice | What | Requirement |
|---|---|---|
| S1 | Identity model (PostgreSQL 0005): `identity_link` (source key to party, method, status, system-time history, who decided), `identity_review_case` (candidate, evidence, reason, decision), `party_merge` (survivor, merged, lineage, split). Ingestion links through `identity_link`; records waiting on an unverified or conflicting link are held, not dropped. | CORE-02 |
| S2 | Candidate matching on approved attributes (owner decision D1 below): exact keys only, conservative rules, never name-only; simulator adds labelled duplicate onboardings and look-alike different people; precision and recall reported on synthetic labels only. | CORE-02 |
| S3 | Review workflow: API to list cases and approve or reject (new permission `identity:review`, given to the compliance role; CSRF, audit). Approval creates the link, re-processes held records and sends party.changed; merge and split keep lineage and re-project the affected parties. | CORE-02, GOV-02 |
| S4 | Central temporal service: one module for "as of valid V, known K" reads and for corrections (close the old system version, insert corrected intervals, one lock per fact key). Ingestion writes through it. Handbook §5 salary example as a test, plus boundary and overlap tests. | CORE-05 |
| S5 | Versioned graph projection: holdings, RM assignments, profile facts and ownership assertions carry valid and system intervals in Neo4j; `GET /customers/{id}/graph?valid_at=&known_at=` returns a bounded snapshot; current access rules apply to historical reads. | CORE-04, CORE-05 |
| S6 | Replay, rebuild and graph reconciliation: `dev.py graph-rebuild` (one institution or all), canonical vs graph count checks; tests for duplicate and late events, crash replay, and rebuild equals live projection. | CORE-04 |
| S7 | Projection freshness: `GET /api/v1/admin/pipeline-health` (pending and quarantined events, oldest pending age, checkpoint, last applied time) and a measured lag report. | CORE-04 |
| S8 | `dev.py backup` and `dev.py restore`: pg_dump/pg_restore plus `neo4j-admin database dump/load` (Community needs Neo4j stopped for both), PowerShell and Ubuntu, restore drill in CI. | GOV-02 |
| S9 | Runbook, status, ADRs, phase report, PR. | |

## Owner decision needed
**D1. Which attributes may be used to match a source customer to an existing party?** Today the
synthetic sources carry only the customer number, the name and (for organizations) a
registration number. Matching on names alone is forbidden (handbook §4).
- Option A (recommended): add synthetic identifiers to the customer-master and cross-system
  feeds: a synthetic national ID token, date of birth and mobile number. Only keyed hashes of the
  normalized values are stored for matching (secret in `.env`), so raw values never reach the
  graph, logs or prompts. Auto-link only on an exact national ID match plus date of birth;
  partial matches (for example date of birth plus mobile) go to review; names are supporting
  evidence only. Date of birth is used for matching only, never for ranking or risk.
- Option B: no new attributes. Every link that is not a customer number or verified
  cross-reference goes to a person. Simpler and stores less, but step 2 of the handbook's
  identity process (candidate matching) is not built.
- Option C: like A but store the values in plain text (synthetic). Simpler, but sets a pattern
  that would not survive real data.

## Choices made in this plan (flag any you disagree with)
- Reviewers: the compliance role gets `identity:review`; relationship managers cannot approve
  identity links for their own customers (separation of duties).
- A merge never deletes the merged party: it is closed with a pointer to the survivor, and a
  split restores it from lineage.
- Backups go to `var\backups\<timestamp>\` (git-ignored); the script stops and restarts Neo4j
  around the dump and refuses to restore over a database that is not synthetic.
