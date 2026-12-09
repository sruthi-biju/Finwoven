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

## 5A in detail (merged: PR 9, 2026-12-09)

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

## 5B in detail (merged: PR 10, 2026-12-09, merge e9880b7)

### Goal and exit criterion
An RM or compliance user opens the Sector Research hub, picks a sector and sees a dossier as of
any (business date, knowledge time): historical metrics with definition, period, geography, unit,
source and release date; third-party forecasts and analyst assumptions kept apart with their
issue date, target period and assumptions; policy and technology events on a timeline with
their stage (proposed .. withdrawn; announcement .. commercial deployment), publication,
effective and ingestion dates and a reviewed impact hypothesis; aggregate sentiment per window
with sample size and coverage, suppressed when too small. Stale or unverified inputs are flagged
and block the dependent section. A correction recorded later reproduces the earlier dossier when
replayed at the earlier knowledge time.
Exit: §18.12 "Market" rows pass: stale/unverified flagged; corrections reproduce historical
dossier; proposed policy not treated as enacted; fabricated source or return rejected; public
sentiment never linked to a named customer. Core suite passes with the flag off.

### Data (migration 0015, institution-scoped, RLS forced)
- `research_source` - registered sources: kind (regulator, statistics_agency, exchange_filing,
  licensed_data, news, sentiment_aggregate), rights note, whether excerpts may be stored,
  `synthetic` flag, verified by whom. Records from unregistered or unverified sources are
  rejected.
- `research_record` - every landed record (source, source record id, content hash, ingested_at,
  structured payload, optional short excerpt only where rights allow); unique (source, id,
  version) and hash dedup. No article bodies.
- `sector` (sector -> subsector), `issuer`, `instrument` with classification versions
  (`issuer_sector` valid/system time) - the catalog 5C builds on. Instruments carry family
  (direct_equity, ipo, mutual_fund, etf, pre_ipo) only; fees and exposures come in 5C.
- `sector_metric_version` - kind historical | forecast | assumption; metric key and
  definition, value (Decimal as text) with unit/currency, geography; historical: period
  start/end and release date; forecast: issued_at, target period, horizon, range low/high,
  assumptions, model/source; bitemporal (valid = release/publication date onward, system time);
  corrections supersede, never overwrite.
- `market_event_version` - event key, sector, optional issuer, type (policy, technology,
  corporate, macro), stage, published_at, effective_on, ingested record, impact hypothesis
  (direction positive/negative/mixed/unknown, mechanism, horizon, confidence, counterevidence),
  materiality, review status (unreviewed, approved, rejected, by whom); bitemporal versions.
- `sentiment_window` - sector, window, positive/neutral/negative/unclassified counts, distinct
  sources, spam removed, language coverage; index in basis points only when the classified
  count reaches the minimum, else suppressed. Aggregate only: no person, account or customer
  column exists.
- `sector_dossier_version` - the worker's cached dossier per sector (content, cutoff, inputs,
  stale flags); replays compute the same way at the requested point.

### Pipeline (`app/market_intelligence`, deterministic)
Fixture feed -> source check (registered, verified, rights) -> dedup by id/version and hash ->
deterministic sector/issuer mapping (unmapped -> data-quality issue, not a guess) -> validate
numbers (units, period order, positive values for growth maths, forecast needs issued_at and
target period) -> stage rules (a proposed policy is never shown as enacted; withdrawal ends an
event) -> material events wait for review (compliance, `research:review`, four eyes against the
loader) -> versions written -> dossier refresh queued for the sector.

### Calculations
CAGR = (end/start)^(1/years) - 1 only for comparable positive values of the same metric,
geography and unit; otherwise "not comparable" with the reason. Sector growth is labelled as
sector revenue/output growth, never investor return; no return forecast is derived. Sentiment
index = (positive - negative) / classified, shown in basis points, suppressed under the minimum.
Freshness per section from policy thresholds; a stale or unverified section is flagged and its
values are excluded from any downstream use (5C reads only non-blocked sections).

### API (flagged; any signed-in RM, manager, compliance; research is not customer data)
`GET /api/v1/sectors`, `GET /api/v1/sectors/{key}/dossier?valid_at=&known_at=`,
`GET /api/v1/sectors/{key}/events`, `GET /api/v1/research/review` and
`POST /api/v1/research/events/{id}/review` (research:review), `GET /api/v1/research/sources`.
Machine clients 403 until 5E tools. Reads of research are not audited per view (public
research), reviews are.

### Synthetic fixtures and simulator
A labelled synthetic research feed for 6-8 sectors from the handbook's example taxonomy
(AI/semiconductors, renewable energy, energy storage, healthcare/biotech, cybersecurity,
robotics/automation, infrastructure): sources marked synthetic, invented values clearly labelled
"synthetic fixture", including a correction, a withdrawn proposed policy, a stale metric, an
unverified source (rejected), a duplicate delivery, a small sentiment sample (suppressed) and a
forecast revision. No real prices, returns, news or citations.

### UI
Sector Research hub (only when the flag is on): sector list with freshness; dossier page with
as-of controls, metric table split into historical / forecasts / assumptions with source and
release dates, event timeline with stage and review state, sentiment card with sample and
coverage, stale/blocked banners, "synthetic research fixture, not advice" labels. Review queue
for compliance.

### Tests
Unit: CAGR rules, sentiment suppression, stage transitions, freshness, validation (fabricated
source, negative growth base, missing forecast assumptions). Integration: dedup and duplicate
delivery, correction replay at an earlier known_at, proposed vs enacted, review four eyes,
sentiment has no customer link (schema test), flag off -> 404. e2e + axe for the hub.

### 5B plan choices (owner may flag)
- Q1 Research is stored per institution (RLS like everything else), not as a shared cross-tenant
  cache yet; a shared cache needs its own ADR.
- Q2 Material events are reviewed by compliance (`research:review`, not the person who loaded
  them) until an analyst role exists.
- Q3 Illustrative thresholds: sentiment minimum sample 50; historical metric stale 400 days after
  release; forecast stale 180 days after issue; sentiment window stale after 14 days.
- Q4 The feed is a file of synthetic fixtures loaded by a dev command; no live feed or LLM
  extraction in 5B (D18 still open).

## 5C in detail (owner go 2026-12-09: "start phase 5C")

### Goal and exit criterion
With a customer's consent and a current readiness result, an RM records the customer's explicit
reaction to sectors (interested / unsure / not interested, optional aspect and question), sees a
comparison of catalog instruments (family, fees, liquidity and lockup, look-through sector
exposure, overlap with what the customer already holds) with suitability gates applied, and runs
a per-goal allocation scenario: exact weights that sum to the modelled investable amount,
policy caps, reserve kept separate, fees, downside / base / upside assumptions and a stress loss.
"No new investment" is always shown as an alternative. Infeasible constraints return no plan
with reasons. Nothing is sent to the customer and nothing is ordered.
Exit: §18.12 "Wealth" rows for 5C pass: explicit interest changes update the graph, not
suitability; capacity below willingness blocks unsuitable scenarios; missing data abstains;
short-term liquidity need excludes illiquid products; pre-IPO research-only; weights sum exactly,
limits and fees honoured, infeasible returns no plan. Core suite passes with the flag off.

### Data (migration 0016, institution-scoped, RLS forced)
- `interest_feedback` - insert-only declared reactions per party and sector (or instrument):
  response, optional aspect (growth story, policy support, technology, diversification, other),
  optional question text (redacted like the gap log), recorded_by, recorded_at, consent version.
  Current view = latest per party and subject. Views and clicks are not stored as interest.
- `instrument_terms_version` - bitemporal per instrument, loaded by the research loader from a
  registered source: ongoing fee (bps), entry/exit fee (bps), redemption or settlement days,
  lockup end, minimum investment (minor units), liquidity class (daily, weekly, monthly,
  locked), distribution approved flag. Stale or unverified terms block the instrument.
- `instrument_exposure_version` - bitemporal look-through weights per instrument by sector
  (basis points, sum to 10000 per instrument version) and top issuer weights for overlap.
- `allocation_policy` - versioned, four-eyes like rule sets: ranking weights, per-family asset
  shocks for stress loss, downside/base/upside annual growth assumptions per family (labelled
  assumptions, not forecasts), caps per instrument / issuer / sector (bps), minimum number of
  holdings, max lockup per horizon band. Seed v1 "illustrative, uncalibrated".
- `allocation_scenario` - stored result: party, goal version, readiness result id, policy
  version, input versions (facts, terms, exposures, dossier inputs), amount + currency, lines
  (instrument, weight bps, amount minor), fees, projections, stress loss, status (feasible /
  infeasible / review_required) with reasons, created_by. Insert-only.

### Engine (`app/wealth/matching.py`, `app/wealth/allocation.py`, deterministic, Decimal)
1. Gates first: the readiness result for each family (5A) decides eligibility; pre-IPO and IPO
   are research-only in 5C (listed, never allocated); a goal's horizon band excludes instruments
   whose liquidity or lockup outlasts it; stale/blocked research or terms exclude with reasons.
2. Rank eligible candidates for discussion only: goal fit, declared interest, diversification fit
   (lower overlap with current holdings and other lines), evidence quality; each in [0,1],
   missing values flagged, weights from the policy version, reasons shown. No demographics.
3. Allocate per goal: start from the goal's share of the modelled investable amount (investable
   surplus after reserve and obligations, from 5A facts), deposit/cash line for immediate needs,
   then equal weights across the top-N ranked candidates, capped per instrument / issuer /
   look-through sector, excess redistributed (water-filling); integer minor units with the
   largest-remainder rule so amounts sum exactly. If caps or the minimum-holdings rule cannot be
   met, or no candidate is eligible, the result is infeasible with reasons and no lines.
4. Report fees (one-year and over the horizon), downside / base / upside values from policy
   assumptions net of fees, stress loss = sum(weight x family shock), goal funding gap, and the
   "no new investment" alternative. Every number names its assumption and policy version.

### Graph
Interest feedback writes an outbox event; the worker projects `(:Customer)-[:INTERESTED_IN
{response, since}]->(:Sector)` (current response only, unsure and not interested kept as
properties) via parameterised Cypher in queries.py. Suitability never reads the graph.

### API (flagged; wealth:write for writes; compliance reads with purpose; machine clients 403)
`POST/GET /api/v1/customers/{id}/wealth/interests`, `GET /api/v1/customers/{id}/wealth/candidates`
(comparison and ranking), `POST/GET /api/v1/customers/{id}/wealth/scenarios`,
`GET /api/v1/wealth/allocation-policies` + draft/approve (rules:write / rules:approve).

### Synthetic fixtures
The research feed adds instrument terms and exposures for the 5B catalog (labelled synthetic),
including a stale term sheet, an unverified distribution, overlapping funds and a locked
pre-IPO instrument; the wealth simulator adds a few interest responses.

### UI
Wealth tab sections: sector interest cards (explicit buttons, no pressure wording), instrument
comparison table, scenario simulator per goal with lines, caps hit, fees, downside/base/upside,
stress loss, "no new investment", infeasible reasons; all labelled "illustrative scenario, not
advice; adviser review needed" (review comes in 5E).

### Tests
Unit: sum-exact allocation, caps and water-filling, infeasible cases, horizon/lockup exclusion,
pre-IPO/IPO never allocated, capacity < willingness blocks, fees and stress maths, ranking with
missing values flagged. Integration: interest changes graph (outbox) not readiness; stale terms
block; scenario replay uses stored versions; demographic invariance of candidates and
scenarios; flag off 404. e2e + axe.

### 5C plan choices (owner may flag)
- R1 Interest is recorded by the RM as the customer's own stated reaction in a conversation
  (declared evidence); there is no customer-facing portal in 5C.
- R2 Allocation policy v1 is illustrative and uncalibrated, like 5A: ranking weights 30/25/25/20
  (handbook example), caps 20% per instrument, 10% per issuer, 35% per look-through sector,
  at least 3 holdings, and per-family shocks and growth assumptions labelled as assumptions.
  Compliance approves new versions (four eyes).
- R3 IPO and pre-IPO are shown in the comparison but never allocated in 5C.
- R4 No optimizer: equal weights with caps (water-filling) over the top ranked candidates, so the
  result is explainable and stable; no return maximization.

## 5D in detail (owner standing approval 2026-12-09: build, test and merge 5C, 5D, 5E in turn)
Requirement WEALTH-05; handbook §18.7 steps 2-5 and §18.8; acceptance §18.12 "Education".

Scope:
- Migration 0017: `education_content` (neutral topic cards, versioned, four-eyes approval like
  the policies, seed v1 `seed_illustrative`), `knowledge_form` (two equivalent illustrative forms
  A and B, one question per topic: inflation, compounding, diversification, volatility,
  liquidity, fees, loss), `knowledge_attempt` (pre or post, answers, answered / correct / total,
  scored server-side), `education_session` (which approved content versions were covered),
  `wealth_choice` (the customer's documented voluntary choice, no-action included),
  `education_preference` (opt-out / opt-in, newest wins), `sim_truth.education_truth`.
  All insert-only except the content governance columns.
- `app/education/` (pure metrics + API): knowledge score = 100 x correct / answered, null when
  nothing was answered (missing is never zero) and flagged incomplete when answered < total;
  awareness gain = post minus pre in percentage points over **paired** customers only, with
  paired N, pre-only and post-only counts; interest transitions first -> latest per customer and
  sector (not interested 0, unsure 1, interested 2) from 5C feedback; informed-choice rate =
  customers with a complete understanding check before a documented voluntary choice / customers
  with education and a recorded choice, where no action, keep saving, defer and decline all
  count. Choice mix is descriptive; nothing targets more investment.
- Opt-out: no new sessions or attempts while opted out (409), offered content is empty, and the
  customer still can record a choice. Opting back in is a new row. No automated contact exists.
- API: `GET /customers/{id}/wealth/education`, `POST .../education/sessions`,
  `POST .../education/attempts`, `POST .../education/preference`, `POST/GET .../wealth/choices`,
  `GET /wealth/education/content`, drafts and four-eyes approval, `GET /wealth/awareness`
  (aggregate over the caller's own scope: RM their customers, manager their branch, compliance
  all with a stated purpose; cells under 5 customers suppressed; labelled "associations in
  synthetic data, not evidence that education caused any change").
- Simulator `dev.py sim education`: sessions, pre/post attempts (some incomplete, some with no
  post), opt-outs, choices with no-action; ground truth kept apart.
- Web: Wealth tab "Education and choices" (opt-out banner, record session, record pre/post
  check, record choice); "Awareness" page with metrics and suppression.

Plan choices (owner may flag):
- E1 Forms A/B and topic cards are written by me, plain language, labelled illustrative and not
  validated; equivalence of A and B is asserted, not tested on people.
- E2 Investment itself is not a 5D choice: "discuss with an adviser" is recorded, and any
  investment goes through the 5E plan and adviser review.
- E3 Minimum cell size 5 for the dashboard (illustrative), RM-level aggregates allowed because
  they only cover the RM's own customers.
- E4 No causal analysis: no experiments or randomisation in 5D; the dashboard says so.

## 5E in detail (owner standing approval 2026-12-09: build, test and merge without waiting)
Requirements WEALTH-06, WEALTH-07; handbook §18.7 steps 6-7, §18.9-18.10, §18.12.

Scope:
- Migration 0018: `wealth_plan` (insert-only rows; a change is a new plan that supersedes the
  old one), `plan_review` (insert-only adviser decisions with the four checks), `plan_outcome`
  (insert-only customer outcomes). New role `adviser` with `wealth:review` (separate from the
  RM's `wealth:write`); adviser reads customers institution-wide with the fixed purpose
  `adviser_review`, audited like compliance.
- Plan builder (`app/wealth/plans.py`, pure): from a stored feasible 5C scenario, the latest
  readiness result and the 5D education state it builds the RM meeting plan: discussion
  objective, evidence (scenario, readiness result, policy, terms and research versions),
  questions to ask, fixed disclosures (illustrative, fees, loss, liquidity, not advice, adviser
  review needed), blocked products with reasons, follow-up only with recorded permission, and a
  snapshot fingerprint. Staleness = the fingerprint recomputed now differs (profile facts,
  goals, consent, readiness inputs, allocation or suitability policy, terms, research flags) or
  the plan is older than 30 days; a stale plan cannot be approved or accepted.
- API: create from a scenario (RM), list / read with live staleness, submit, adviser review
  queue, review (approve needs every check true and a different person from the author; stale
  -> 409), withdraw, outcomes (accepted only for an approved, current plan; declined, no action,
  cancelled, complaint any time after submit). Nothing is executed, ordered or sent.
- Typed wealth tools behind the flag, same governance as the core tools (scope, bounded, rate
  limited, audited, refusals audited): get_investor_profile, get_goal_constraints,
  get_sector_dossier, compare_instruments, check_suitability, simulate_allocation (computes,
  stores nothing), get_education_progress, propose_wealth_discussion (returns a draft, writes
  nothing). Users only; machine clients stay refused (no wealth scope exists).
- Graph lens: the worker projects Goal (HAS_GOAL) and WealthPlan (HAS_PLAN, ADDRESSES_GOAL,
  status) for the customer; the graph explorer gets a "Wealth" lens highlighting customer ->
  goal / interest -> sector and plan.
- Outcomes on the Awareness page: suitable plan uptake = accepted / approved plans offered,
  with denominator and window; complaints and cancellations shown; no target.
- Demographic counterfactual suite (`tests/security/test_wealth_invariance.py`): change gender,
  education, occupation, name and birth-date hash with identical finances -> identical readiness,
  comparison, scenario, plan and tool outputs.
- Web: Plan builder on the Wealth tab (create from a scenario, submit, outcomes, staleness
  shown), Adviser review queue page, Awareness outcomes.

Plan choices (owner may flag):
- F1 Adviser role institution-wide with a fixed audited purpose (no branch scoping yet).
- F2 Plans expire after 30 days even if nothing changed (illustrative).
- F3 Tools are for signed-in users only; no machine client gets wealth data.
- F4 "Accepted" records the customer's decision only; no order, trade or contact is created.

## 5D-5E outline (planned in detail at the start of each)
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
