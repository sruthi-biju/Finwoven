# Phase 4 plan: core application and governed AI (CORE-03, CORE-09, CORE-10, GOV-01)

Status: PLANNED (2026-12-09). The owner approved starting Phase 4 on 2026-12-09 ("start phase 4
once done with the checks"), after Phase 3 (PR 6).
Sources: BUILD_ALL_PROMPTS_REVISED.md Phase 4; SOLUTION_HANDBOOK.md §9 (governed AI), §10 (user
experience), §11 (API contract), §12 (security); REQUIREMENTS_AND_GATES.md CORE-03, CORE-09,
CORE-10, GOV-01; CLAUDE.md; the owner's UI feedback of 2026-12-09.

## Goal and exit criterion
A relationship manager signs in, sees their own portfolio and a prioritised action queue, finds a
customer by search, opens a Customer 360 whose totals reconcile (joint holdings, currencies),
explores the customer's graph at any valid/known time with a table equivalent, drills from any
insight to its evidence, proposes a follow-up, and a manager approves or rejects it with an audit
trail. Machine clients and the assistant use the same typed, authorised tools and abstain when
evidence is missing. Everything works with wealth and the LLM disabled.
Exit: every P0 requirement (CORE-01..10, GOV-01..02) passes with FINWOVEN_FEATURE_WEALTH off and
no LLM provider configured.

## Owner feedback this phase must fix (2026-12-09)
- The customer list is one long unpaged list: add search, filters, server-side paging, sorting.
- Graph labels overlap nodes and each other, and the graph floats in an empty card: proper
  layout, label placement and truncation, legend, inspector panel, fit-to-view.
- Overall the UI "seems pretty bad": a consistent design system (app shell with sidebar, spacing,
  typography, light and dark themes, empty, loading and error states) is a requirement here, not
  polish for later. Screens are checked with screenshots before the PR.

## Ground rules
- No LLM provider is enabled. The adapter exists, is disabled by default and is tested with a
  test double only. Choosing a provider, model and budget is the owner's open decision D18; it
  is asked before anything is switched on. Without a provider the assistant answers from the
  deterministic evidence bundle (handbook §9 "deterministic UI fallback").
- No model-generated SQL or Cypher. Tools are fixed, typed, parameterised templates with limits
  on rows, depth, calls and time.
- Authorization is checked on the server for every SQL read, graph read, tool call, export,
  live update and historical query, with today's permissions.
- No action leaves the system: proposals and approvals only. No customer contact, trade, loan or
  money movement.
- Synthetic data only; screens show "Synthetic data only".

## Plan choices (owner may flag)
- C1 RM scope: an RM sees only customers currently assigned to them (rm_assignment), including
  for history. Demo users are linked to a synthetic RM record. Managers see their branch;
  compliance sees all customers of the institution but must state a purpose (complaint review,
  identity review, audit), which is audited. Admin sees no customer data.
- C2 Approvals: service follow-ups proposed by an RM need no approval to enter the queue; any
  sales follow-up (discuss_product) needs manager approval, and nobody approves their own.
- C3 Live updates: polling first (handbook §10). One SSE endpoint for the action queue only,
  with the same authorization on every event.
- C4 Exports: CSV export of the RM's own portfolio list only, audited, with the same scope.

## Slices (one commit each, one PR for the phase)
| Slice | What | Requirement |
|---|---|---|
| S1 | Scope: link users to RM records (migration 0010), assignment-based customer scope and purpose in one server-side policy used by every customer read; audit of history reads. | GOV-01 |
| S2 | `GET /customers` search (name, key), filters (flag tier, has open actions, RM), sort, cursor paging; `GET /portfolio` summary for the signed-in RM. | CORE-09 |
| S3 | `GET /customers/{id}/overview`: holdings by family, totals per currency (no cross-currency sums), joint holdings counted once with ownership shown, reconciliation against source totals, freshness per source. | CORE-03 |
| S4 | Web foundation redesign: app shell with sidebar, light/dark themes, design tokens, shared table (TanStack) with search, filters and paging; empty, loading and error states. | CORE-09 |
| S5 | Customer 360 page: profile, holdings, balance and activity trends, complaints, insights (candidates, flag, needs, actions) with evidence drawer and need review. | CORE-03, CORE-09 |
| S6 | Graph explorer: valid-time and known-time controls, readable layout and labels, legend, inspector, risk and opportunity lenses, freshness badge, table equivalent, `POST /customers/{id}/graph/compare` snapshot diff; caps 300 nodes / 600 edges. | CORE-04, CORE-09 |
| S7 | Action queue (migration 0011): `POST /actions` with idempotency key, `POST /actions/{id}/review`, feedback and outcome; queue page; SSE for queue updates. | CORE-09, GOV-02 |
| S8 | Typed tools (`/api/v1/tools/*` for scoped machine clients and the assistant): get_customer_360, get_graph_snapshot, compare_snapshots, get_transactions_summary, get_risk_indicators, get_opportunities, get_needs, get_evidence, search_authorized_notes, propose_followup. Bounds and audit per call. | CORE-10, GOV-01 |
| S9 | Assistant: `POST /assistant/query`; deterministic routing to tools; evidence bundle; answer schema (summary, facts, inferences, evidence_ids, cutoff, freshness, limitations, suggested_action); citation check; abstention; LLM adapter interface disabled by default; assistant panel in the UI. | CORE-10 |
| S10 | Manager and compliance screens: team workload and action outcomes, identity review queue, rule set review, pipeline health. | CORE-09, GOV-01 |
| S11 | Security and accessibility suite: scope on SQL, graph, tools, exports, SSE and history; prompt injection in notes; tool bounds; no arbitrary SQL/Cypher; axe on every page; Playwright flows; screenshots reviewed. | GOV-01, CORE-10 |
| S12 | Runbook, status, ADRs, PR. | |

## Decision needed from the owner (asked when it matters, not blocking the build)
- D18: LLM provider, model and monthly budget for the assistant's wording step. Until decided,
  the assistant runs without an LLM.

## Not in Phase 4
- Wealth (Phase 5), benchmark and hardening (Phase 6), real data, OIDC with a real identity
  provider, any external communication.
