# Phase 5 plan: Behavioral Wealth Intelligence (WEALTH-01..07)

Status: PLANNED (2026-12-09). The owner gave the go on 2026-12-09 ("start the next phase"),
after Phase 4 (PR 7, merge b684546).
Sources: BUILD_ALL_PROMPTS_REVISED.md Phase 5; SOLUTION_HANDBOOK.md §18 (18.1-18.12);
REQUIREMENTS_AND_GATES.md WEALTH-01..07; CLAUDE.md; project instructions "Wealth constraints".

## Shape
Five sub-phases in the handbook's order (§18.11), **one PR each, owner approval after each**:

| Sub-phase | Scope | Requirements |
|---|---|---|
| 5A | Investor profile, goals, questionnaire, risk willingness / capacity / knowledge, liquidity, readiness, horizons, suitability gates | WEALTH-01 |
| 5B | Sector catalog, dated source evidence, policy/technology/news events, forecasts apart from facts, aggregate sentiment, corrections, stale blocking | WEALTH-02 |
| 5C | Explicit interest feedback, instrument comparison (stocks, IPO, MF, ETF; pre-IPO research-only), constrained allocation scenarios | WEALTH-03, 04 |
| 5D | Neutral education, pre/post measurement, voluntary no-action counted, no causal claim | WEALTH-05 |
| 5E | RM game plan with adviser review, wealth graph lens, source-dated UI, typed tools, outcomes, demographic invariance | WEALTH-06, 07 |

Rules for every sub-phase:
- Everything sits behind `FINWOVEN_FEATURE_WEALTH` (default false). With the flag off, the wealth
  routes answer 404, the worker skips wealth jobs, the UI hides the Wealth tab, and the **full core
  suite is re-run with the flag off** before each PR (and CI runs it both ways).
- Core never imports `app.wealth`, `app.suitability`, `app.education`, `app.market_intelligence`
  (existing import-linter contract). Wealth may read core tables.
- Synthetic data only. No live market feeds, no scraping, no prices or news that look real: 5B
  uses clearly labelled synthetic research fixtures with recorded source rights.
- Never infer risk, capacity or horizon from gender, age, education, occupation or social media.
  Demographic counterfactual tests (gender/education labels changed, identical finances) must
  give identical gates, rankings and scenarios. The personal social connector stays disabled.
- No real advice: outputs are discussion material for an RM, gated by an adviser review; no
  orders, no customer contact, no push to invest; "no action" and "keep cash / pay debt" are
  valid outcomes.
- Deterministic, exact: money in minor units with currency; percentages as basis points or
  Decimal; half-open horizon bands; missing input means REVIEW_REQUIRED, never a default.

## 5A in detail (this PR)

### Goal and exit criterion
An RM opens a customer's Wealth tab, records a consented fact-find (goals with dates and amounts,
essential expenses, emergency reserve, debts, dependants, investable surplus, product knowledge
and experience) and a risk questionnaire; the system shows separate axes (willingness, capacity,
knowledge, liquidity need, horizon per goal) and a readiness result READY / REVIEW_REQUIRED /
NOT_READY with reason codes per product family. Missing or stale facts abstain. Everything is
versioned on both time axes and replayable.
Exit: WEALTH-01 acceptance rows (§18.12 "Wealth": capacity below willingness blocks; missing data
abstains; short-term liquidity need excludes illiquid products; pre-IPO research-only) pass, and
the core suite passes with the flag off.

### Data (migration 0013, all institution-scoped, RLS forced, bitemporal where it is a fact)
- `wealth_consent` - purpose-specific consent receipts for the wealth fact-find (granted,
  withdrawn, expiry, source, scope). Withdrawal stops processing and blocks gates.
- `investor_fact` - declared/verified financial facts per party: essential_expenses_monthly,
  emergency_reserve, debt_service_monthly, dependants, investable_surplus, external_holdings
  (known/unknown), each with amount + currency or count, verification_status, valid/system time.
- `investor_goal` - goal versions: kind (emergency_fund, home, education, retirement, wealth
  creation, other), target amount + currency, target date, priority, liquidity schedule; horizon
  derived from target date at evaluation time (immediate <6m, short 6m-<3y, medium 3-<10y, long
  10-25y, extended >25y; half-open).
- `questionnaire_version` + `questionnaire_response` - versioned questionnaire (status
  illustrative until validated and approved), answers per question, completion, customer
  confirmation, review date.
- `knowledge_assessment` - product-family knowledge and experience (declared, from the
  questionnaire), never from education or occupation.
- `suitability_policy` - versioned thresholds (reserve months, max debt-service ratio, product
  families' liquidity and knowledge requirements), four-eyes approval by compliance like rule
  sets; seed v1 labelled illustrative and uncalibrated.
- `suitability_result` - snapshot per evaluation: inputs and their versions, cutoff (valid_at,
  known_at), per-axis results, per-family READY / REVIEW_REQUIRED / NOT_READY with reasons.

### Engine (`app/suitability`, pure Python over loaded facts)
- Willingness from the questionnaire's balanced loss scenarios (10/20/35% loss, need for funds in
  a downturn); output is a band only while the questionnaire is illustrative, marked unvalidated.
- Capacity from verified finances: reserve coverage vs policy, debt-service ratio, investable
  surplus, near-term goal funding; loss budget in money.
- Effective risk = the lower of willingness and capacity; capacity lower than willingness is
  reported as a gap and blocks higher-risk families.
- Liquidity: any goal or schedule inside 6 months excludes illiquid families (pre-IPO, lock-ins).
- Readiness per family (deposits, debt funds, hybrid/equity funds, ETFs, direct equity, IPO,
  pre-IPO): hard gates first (consent, verified facts present and fresh, reserve, debt, legal
  eligibility, knowledge, liquidity); pre-IPO is always research-only in this phase.
- Financial stress (missed repayment from core, reserve shortfall) puts service and planning
  first: NOT_READY with reason, never an escalation.
- Inputs allowlist enforced in code and by test: no gender, age, birth date, education,
  occupation, name, segment or social data.

### API (flagged; scope as Phase 4: RM own customers, manager branch, compliance with purpose)
- `GET/POST /api/v1/customers/{id}/wealth/profile` (facts), `/goals`, `/questionnaire`,
  `/consent`; writes need an Idempotency-Key, are audited and keep history (new versions, never
  overwrite).
- `GET /api/v1/customers/{id}/wealth/readiness?valid_at=&known_at=` - computes and stores a
  snapshot, returns axes, gates and reasons.
- `GET /api/v1/wealth/questionnaires/current`, `GET/POST /api/v1/wealth/policies` (+ approve).

### Simulator
Extend the synthetic generator with coherent fact-finds for a share of retail customers: goals,
expenses, reserves, debts, questionnaire answers, some missing or stale facts, a few corrections
and consent withdrawals. No demographic-to-risk mapping; ground truth kept in `sim_truth`.

### UI
Customer 360 gets a Wealth tab (only when the flag is on): consent state, goal timeline with
horizon bands, fact-find table with verification and dates, questionnaire form, readiness axes
and per-family gates with reasons, "illustrative questionnaire" and "not advice" labels.

### Tests
Unit: horizon band boundaries; every gate's positive / negative / missing / stale case; capacity
below willingness; liquidity exclusion; pre-IPO research-only; stress -> NOT_READY; demographic
invariance (gender/education labels changed). Integration: scope and purpose on every route,
idempotency, history and replay at a past known_at, consent withdrawal, flag off -> 404 and core
suite green. e2e + axe for the Wealth tab.

## 5B-5E outline (planned in detail at the start of each)
- 5B: sector -> subsector -> issuer -> instrument catalog; synthetic, labelled research fixtures
  with source rights; metric versions (historical, forecast, assumption, unknown kept apart);
  policy/technology events with status (proposed .. withdrawn) and publication/effective/ingest
  dates; aggregate sentiment with minimum sample (illustrative 50) and coverage; dossier versions
  replayable; stale or unverified data blocks dependent outputs. Worker refresh per sector.
- 5C: explicit interest (interested / unsure / not interested) updates the graph, not
  suitability; instrument comparison table with fees, liquidity, look-through exposure; allocation
  scenarios per goal with NumPy/Decimal, weights sum exactly to the investable amount, caps,
  reserve separation, fees, stress loss; infeasible -> no plan with reasons; "no new investment"
  always shown.
- 5D: neutral content versions, pre/post knowledge (100 x correct / answered, paired N,
  missing not zero), interest transitions, informed-choice rate counting no-action, opt-out
  respected; dashboard with associations only.
- 5E: RM game plan builder, adviser role and review queue (adviser permission separate from RM),
  plan snapshots that go stale on evidence/profile/policy change, wealth graph lens, wealth typed
  tools (get_investor_profile, get_goal_constraints, get_sector_dossier, compare_instruments,
  check_suitability, simulate_allocation, get_education_progress, propose_wealth_discussion),
  outcomes, full demographic counterfactual suite.

## Plan choices (owner may flag)
- P1 Questionnaire: I write an illustrative questionnaire from §18.4 (balanced loss scenarios),
  stored as version 1 with status "illustrative, not validated"; willingness is shown as an
  unvalidated band until a validated questionnaire is approved.
- P2 Suitability policy thresholds (e.g. reserve = 6 months of essential expenses, debt-service
  ratio cap 40%) are seeded as version 1 "illustrative, uncalibrated" and approved by compliance
  with four eyes, like rule sets.
- P3 Fact-find source: the simulator generates synthetic fact-finds and RMs can enter or correct
  facts in the UI (recorded as declared until verified). No customer-facing portal.
- P4 Age: the platform stores only a keyed hash of birth date (ADR-032), so age is unknown; it is
  not needed - horizons come from goal dates, and legal-age eligibility is a recorded verified
  flag rather than a computed age.
- P5 Adviser: a new role `adviser` with `wealth:review` arrives in 5E; 5A has no approvals beyond
  compliance approving the suitability policy.
- P6 Consent: the wealth fact-find needs a recorded wealth consent; without it the profile is
  read-only empty and every gate answers REVIEW_REQUIRED (consent_missing).
