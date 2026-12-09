# Phase 3 plan: core intelligence (CORE-06, CORE-07, CORE-08)

Status: PLANNED (2026-12-09). The owner asked "can we start with phase 3" on 2026-12-09 after
merging Phase 2 (PR 4).
Sources: BUILD_ALL_PROMPTS_REVISED.md Phase 3; SOLUTION_HANDBOOK.md §8 (intelligence engines),
§9 (tools that will read these outputs), §11 (`GET /customers/{id}/insights`, `GET /evidence/{id}`),
§5 (both time axes); REQUIREMENTS_AND_GATES.md CORE-06..08; CLAUDE.md.

## Goal and exit criterion
Deterministic, rule-based engines that, for one customer at a stated "valid on V, known at K"
cutoff, produce: product candidates with evidence and eligibility (CORE-06); churn attention
flags with the features that triggered them, unknowns and alternative explanations (CORE-07);
explicit, inferred and unknown needs kept apart and reviewable (CORE-08); and a ranked list of
service or sales actions that always includes "no action". Every output has an evidence record
and a decision snapshot that can be reproduced later from the same cutoff.
Exit (handbook phase exit 3): deterministic core intelligence and policy tests pass, including
positive, negative, blocked, missing and stale cases.

## Ground rules (handbook §8, project instructions)
- No LLM anywhere in Phase 3. SQL and Python rules only.
- Rule thresholds are illustrative until calibrated with a bank. Outputs are "flags" and
  "candidates", never probabilities or predictions. Nothing claims accuracy from synthetic data;
  simulator labels only check that the rules do what they say.
- Missing data gives `unknown`, never `false` or zero. Stale inputs block the affected output.
- Not used, ever: gender, age, date of birth, education, occupation, names, social media. Date of
  birth stays a matching key only (Phase 2). A test checks that changing these leaves every output
  the same.
- Customers showing financial stress (missed loan repayments) never get credit products
  suggested. Unresolved serious complaints defer sales suggestions; service actions come first.
- No sale, credit decision, customer contact or money movement. Phase 3 suggests; Phase 4 adds the
  action queue with human approval.

## Not in Phase 3
- Action proposals, review and feedback (`POST /actions`, `/actions/{id}/review`): Phase 4.
- UI for insights and evidence, copilot and machine tools: Phase 4.
- Wealth suitability, risk profiling and investment candidates: Phase 5 (wealth stays off).
- Calibrated models, ML, acceptance labels: future, after real data (handbook §8 "Future ML").

## Slices (one commit each, one PR for the phase)
| Slice | What | Requirement |
|---|---|---|
| S1 | Rule registry (PostgreSQL 0007): `rule_set` with version, JSON thresholds, status (draft, approved, retired) and who approved it; only an approved version runs; new permission `rules:approve` for the compliance role; seed loads v1 marked "illustrative, uncalibrated". | CORE-06..08 |
| S2 | Point-in-time features: one module reads everything a rule needs through the Phase 2 temporal service at (V, K): holdings, maturities, balance and activity trends over stated windows, complaints and their status, CRM interest, loan arrears, salary facts, consent. Each feature carries value or `unknown`, its window and its source records. | CORE-05..08 |
| S3 | Opportunity engine: candidate product families with reasons, evidence and eligibility status (eligible, blocked with reason, unknown). Already-held, consent missing, stress and complaint blocks. | CORE-06 |
| S4 | Churn attention flags: activity decline, balance outflow, product closures, unresolved or repeated complaints; tier (none, watch, attention) with triggering features, unknowns and alternative explanations (for example salary moved but no complaint). | CORE-07 |
| S5 | Needs: explicit (CRM opportunity, "interested" interactions, product enquiries) and inferred (deposit maturing soon, verified salary change, loan close to payoff) stored separately with their source; unknown where inputs are missing; review status (open, confirmed, dismissed) with who and when. | CORE-08 |
| S6 | Next best action: deterministic policies (consent, complaints, stress, service first) then ranking by fixed priorities; "no action" always present; every exclusion recorded with its reason. | CORE-06..08 |
| S7 | Evidence and snapshots (PostgreSQL 0008): `insight`, `insight_evidence` (source record ids, feature values, rule version, cutoff V and K), `decision_snapshot`. Worker recomputes a party on `party.changed` and once a day for time-based rules; corrections and merges mark earlier insights stale instead of deleting them. API: `GET /customers/{id}/insights?valid_at=&known_at=`, `GET /evidence/{id}`, both under current authorization. | CORE-05..08, GOV-01 |
| S8 | Simulator scenarios with labels (maturity plus interest, stress plus loan interest, open serious complaint, declining activity, missing consent, stale input) and the test matrix: positive, negative, blocked, missing, stale, replay from snapshot, demographic invariance. | CORE-06..08 |
| S9 | Runbook, status, ADRs, phase report, PR. | |

## Owner decision needed
**D1. Where does marketing consent come from?** Sales suggestions need to know whether the
customer agreed to be contacted about products, and on which channels. The synthetic sources have
no consent data today.
- Option A (recommended): add a synthetic consent feed to the CRM source: per customer, marketing
  consent yes or no per channel and a do-not-contact flag, with valid-from dates and later
  withdrawals. Missing consent means blocked, never assumed yes.
- Option B: no consent data. Every sales candidate shows "blocked: consent unknown" and only
  service actions are ranked. Simpler, but the opportunity engine can never show an eligible
  candidate, so CORE-06 is only half demonstrated.

## Choices made in this plan (flag any you disagree with)
- Rule versions are approved by the compliance role (`rules:approve`), not by relationship
  managers. The seed's v1 is labelled illustrative and uncalibrated, not owner-approved.
- Insights are computed by the worker and stored (with snapshots), not computed on each page
  view, so the same answer can be shown again later and audited.
- Thresholds in v1 (illustrative): deposit maturity within 30 days; activity decline means the
  last 90 days' transaction count is under 50% of the previous 90 days; a "serious" complaint
  is high severity or escalated and not resolved; stress means one or more missed loan
  repayments in the last 90 days. All are configuration, not code.
