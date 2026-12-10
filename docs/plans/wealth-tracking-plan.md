# Wealth tracking layer plan (owner request 2026-12-10)

Status: IMPLEMENTED (2026-12-10), PR to main. Owner decisions: card 1 "Securities catalogue +
test cases"; card 2 "Synthetic stand-ins" (the importer loads fictional tickers and scaled
prices only, ADR-078). Changes from this plan: broker data is a wealth-owned feed
(app/wealth/broker_feed.py, tables broker_*), not core ingestion (ADR-075), so core never depends
on the wealth flag. Deferred follow-ups: graph HOLDS edge, goal-progress panel, review cases in
the Actions page, corporate actions other than transfers.
Planned Branch `claude/project-thread-9ce45s` from main c293f9a.
Sources: owner's "Finwoven Wealth Intelligence" guide (4 pages, "Bank + investment agency
operating model", called **the guide** below) and the owner's workbook `Finwoven.xlsx` (called
**the workbook**). Baseline: SOLUTION_HANDBOOK.md v0.2.2 §18, REQUIREMENTS_AND_GATES.md
WEALTH-01..07, docs/plans/phase5-plan.md, CLAUDE.md. The guide says it *extends* the December
2026 handoff; the handbook is not changed without an approved ADR, so new requirement IDs are
**proposed** here (ADR-074) and only become baseline when the owner accepts it.

## 1. What the guide asks for, and what already exists

| Guide section | Ask | Already on main (Phase 5) | Gap this plan fills |
|---|---|---|---|
| p1 Track investments | Reconciled trade, holdings, dividend history from authorised providers; coverage per account and "complete through" date | `wealth_holding` (units + cost, bitemporal, WEALTH source); no trades, no income, no coverage | Broker trades, income and statement positions as source contracts; coverage per provider account; ledger-derived positions |
| p1 Maintain a watchlist | Holdings list from verified positions; separate customer-confirmed interests; possible interests only as RM questions | `interest_feedback` (5C, declared sector interest) | Holdings watchlist derived from verified positions; "possible interest" shown only as an RM question, never stored as an interest |
| p1 Follow companies | Research covered once; each approved update linked to holdings, fund exposures, confirmed interests, with the reason | 5B research, `market_event_review`, 5C exposures | Event-to-customer matching with stored reason and as-of evidence |
| p1 Review a plan | Purpose, amount, horizon, review date; revisit on goal change, liquidity change or evidence expiry | 5E `wealth_plan` (fingerprint, 30-day staleness) | Review date on plans; reopen triggers from tracking (position correction, stale evidence) |
| p1 Deliver the result | Dated portfolio, income history, watchlist, goal progress, open questions in Customer 360; RM gets only material changes; Excel snapshot on request | Wealth tab (5A-5E) | New Wealth tab sections; material-change filter; `.xlsx` snapshot export (stdlib writer, no new dependency) |
| p1 No spreadsheet | Opening a profile creates the record; unknown stays unknown; bank-only customer gets a cash-flow summary | Fact-find abstains on missing input | Empty record state; cash-flow summary from core `txn`; external holdings "unconfirmed" |
| p2 01 Identify | Confirm customer, agency assignment, purpose, authorised accounts; quarantine ambiguous matches; on access end stop retrieval and recheck history access | Identity resolution (Phase 2), wealth consent (5A) | `broker_coverage` with authorisation and end; ingestion refuses activity for ended or unknown coverage (quarantine) |
| p2 02 Reconcile | Match transactions to positions, income, corporate actions; broker dividend + bank credit counted once; transfers apart from income; joint ownership | None | Pure reconciliation engine (W2) |
| p2 03 Update 360 | Wealth view and graph; position -> issuer, sector, dated value, source; valid and known time | Graph has InvestorGoal/WealthPlan/Sector | Position valuation with price date and source; graph HOLDS edge to Instrument/Issuer (W6) |
| p2 04 Confirm needs | Ask goals, liquidity, experience, risk, capacity, horizon in an RM conversation; declared vs inferred; "education only" decision | 5A fact-find, 5D choices (education only exists) | Reuse; declared/inferred label shown on watchlist questions |
| p2 05 Check readiness | Missing inputs -> specific question; compare fees, restrictions, overlap, reserves; no fit -> show why, no plan | 5A gates, 5C allocation, 5E plans | Reuse; open-questions list feeds from gate reasons |
| p2 06 Route and learn | One RM task per material issue; review / deferral / correction / dismissal / no action; reopen only on new evidence or scheduled review | Action queue (core, insight-bound) | `wealth_review_case` with evidence fingerprint dedup, same outcome and feedback vocabulary, listed in the RM's Actions page |
| p2 Sales signals separate | Balance, maturity, churn never establish intent, surplus or consent | Core insights are separate | Invariant test: cases never created from core insight codes |
| p3 On receipt | Import broker activity; reconcile; on mismatch keep last verified position with a warning and ask the reviewer | None | W2 + W4 |
| p3 At market close | Dated prices; recalc valuations; stale quote suppresses target alerts, totals marked partial | None (no prices anywhere, by design) | `price_observation` research record type, freshness limit per source, partial totals |
| p3 On material news | Analyst checks against original evidence; publish instruments, effective date, risks, review date; facts vs forecasts vs sentiment | 5B events with compliance review, facts/forecasts/sentiment separate | Add affected instruments and review date to approved events |
| p3 Match to customers | Direct holders -> exposure review; fund holders only where dated holdings establish exposure; interested -> education; unrelated -> nothing | None | W5 matcher, tested on exactly these four groups |
| p3 Monthly review | Income, value change, contributions, withdrawals, goal gaps, discrepancies; performance apart from deposits; change since prior | None | Pure monthly summary + stored snapshot |
| p3 On correction | Late sale -> recalc periods, withdraw obsolete alerts, flag proposals relying on old quantity; keep original decision for audit | Source corrections exist (bitemporal), plans have fingerprints | Correction handler: cases `withdrawn_by_correction`, plans flagged stale; history kept |
| p3 Research owner | Investment Analyst permission if the agency writes research; otherwise existing reviewer | compliance has `research:review` | Plan choice T3 below |
| p4 ATGL case | Ledger + holding are one position; quote above a recorded target -> "confirm still held and target still applies", not a sell alert; evidence dates; missing coverage | None | Target-crossing case kind, worked as an end-to-end test from the guide's own figures |
| p4 Use AI selectively | RAG over approved passages, filtered by customer, purpose, date before retrieval; cited; unsupported claims withheld | Assistant + LLM adapter (D18), tools are read-only | Later slice (W8): two read-only tools for tracking; AI off shows the same figures |
| p4 Protect decisions | Verified calculations for money and policy; raw statements never to public AI; adviser reviews personal proposals | Deterministic engines; 5E adviser review | Raw statement fields never passed to tools (test) |
| p4 Close and monitor | RM records response; compliance exceptions; manager tracks unresolved, stale quotes, false alerts; admin permissions | Manager dashboards | Tracking health panel for managers |
| p4 Judge success | Time saved per review, unresolved discrepancies, repeated alerts, share of valuations on current evidence; no action counts as complete | Awareness report (5D/5E) | Measured metrics only (no claims of time saved without timestamps: we report case open-to-close time) |

## 2. The workbook: what it holds and its problems

Ten sheets. Structured: **Securities** (161 rows: ticker, company, industry, owner's risk/size/
dividend/tag/type labels, one dated price, preferred buy/qty/sell, monitoring, sector), **Trades**
(1 row: ATGL buy, ticket T000025), **Dividends** (19 rows: ticker, date, amount), **Holdings** (1
row: ATGL 50 shares), **Plans** (31 rows: personal buy/sell price plans). Unstructured: **Research**
(1,049 notes), **Links** (1,170 URLs), **Sources** (32 source files), **Review** (15 rows missing a
ticker), **Reference** (1,173 raw cells).

Data quality found (checked with a script, 2026-12-10):
1. Duplicate ids: stock_id 1091 is both PRESTIGE and BIRLACORP; 1108 both UFLEX and JUBLINGREA.
2. Duplicate ticker: TATASTEEL twice (ids 1031 and 1044, prices 174.85 on 2024-05-24 and 105.8 on
   2023-05-31).
3. Mixed date types: Plans FIEMIND price_date is the text "30/5/2024"; Plans CONCOR has price 0
   and a time value instead of a date; Securities CONCOR has no price.
4. Staleness: every price is dated 2023-05-25 to 2024-05-30. Under the freshness rule they are
   all stale today, so they can show history but must block any recommendation that uses them.
5. Inconsistent sector labels (METAL, Banks, real estate, AUTOMOBILE, INSURANCE); 86 securities
   without a sector; 109 without a risk label.
6. Personal opinions mixed with facts: risk_profile, tag (Favorite, Sentimental, Stuck),
   preferred buy/sell and Plans targets are the investor's own views, not security attributes.
7. Units and currency are implicit (INR major units; no currency column). Trades has float noise
   (commission 102.0000000000039).
8. Dividends have no quantity, record date, gross/tax split or bank-credit link, so the
   "count once" rule cannot be checked from the workbook alone.
9. Research, Links, Reference and the OCR rows contain about 30 named third-party social media
   accounts, YouTube and Twitter content, and source files whose usage rights are not recorded.
   **Never loaded** (project rules: no personal social data, no real PII, rights unknown).
10. Source rights for prices: the workbook does not say where prices came from or under what
   terms. They are recorded as "owner-provided, unverified, internal demonstration only".

How it is used depends on the owner's choice (decision card, 2026-12-10). Recommended: securities
catalogue + dated prices through the import path below, labelled owner-provided and stale; the
guide's ATGL figures and the quality problems above become test cases; trades, dividends,
holdings, plans, labels and opinions stay out of the database. The workbook file is never
committed; tests use a small generated workbook with fictional tickers.

## 3. Rules that apply (unchanged)
Flag `FINWOVEN_FEATURE_WEALTH`; core never imports wealth modules; synthetic customers only; no
fabricated prices, returns or news; stale data blocks affected recommendations and suppresses
target cases (shown as "quote stale"); historical, forecast, sentiment and expected return kept
apart; deterministic money and policy checks in minor units with ISO currency; never infer risk
from gender, age, education, occupation or social media; no pressure to invest, no-action is a
completed review; pre-IPO research-only; adviser review for any personal proposal; no orders,
no customer contact from the system.

**Conflicts with the guide, listed (none silently changed):**
- C1 "Customers can request an Excel snapshot": there is no customer login (guide p3 agrees). The
  RM downloads it on the customer's request; the download is audited. No conflict if read this way.
- C2 "A ₹913 quote exceeded a ₹720 target" uses real 2024 prices for a real company. Phase 5 rule
  "no prices that look real" conflicts with workbook option 1 or 3; resolved by the owner's card.
- C3 "RAG can draft a cited brief": allowed only over approved, rights-cleared passages; the
  workbook's research notes are not such passages.
- C4 Target alerts: the guide says suppress sell alerts and prompt review only. We never create
  buy/sell signals at all; a target crossing creates a review question. Same intent, stricter.

## 4. Plan choices (owner may change; not blocking)
- T1 Cost basis: weighted average per instrument per coverage account (common Indian broker
  statement practice); FIFO not needed for display. Realised gain shown only from the ledger.
- T2 Freshness limits per source, stored with the source (default 3 days for exchange close
  prices, 7 for fund NAVs, owner-provided workbook prices always stale for decisions).
- T3 Research publication: no new Investment Analyst role yet (no agency research feed exists);
  compliance keeps `research:review`. The permission name `research:publish` is reserved in the
  ADR for when an agency feed starts.
- T4 Material change: a case is created only for target crossing (with fresh quote), position
  discrepancy, research event matching a holding, evidence expiry on an active plan, coverage
  ended. Price moves alone never create a case.
- T5 Dividend vs bank credit: same customer, same amount in minor units, bank credit within 0..7
  days after payment date, narrative not required; one match only, otherwise "unmatched" shown.
- T6 Monthly summary uses calendar months in UTC with half-open intervals; investment change =
  closing value - opening value - net contributions; marked partial if any price is stale.

## 5. Slices (each: code + tests + docs; one PR; owner merges)

| Slice | What | Requirement IDs (proposed in ADR-074) |
|---|---|---|
| W1 | Migration 0021: `broker_coverage`; source contracts and canonical tables `wealth_trade`, `wealth_income`, `wealth_statement_position` (bitemporal, through normal ingestion); `price_observation` research record type; `customer_price_target`; `wealth_review_case` + `wealth_review_event`; `wealth_monthly_review`; source kind `owner_reference`; RLS forced on all | WEALTH-08, 09 |
| W2 | Pure engines `app/wealth/tracking/`: ledger -> positions (average cost, corporate actions, transfers, joint share), reconciliation vs statements, dividend/bank-credit matching, valuation with stale/partial, target crossing, monthly summary, correction impact | WEALTH-08, 09, 11 |
| W3 | Workbook importer `dev.py wealth-import <path>` (stdlib xlsx reader, size limits), converting only the chosen sheets into research envelopes through the existing loader; import report lists every rejected row and why | WEALTH-08 (data path) |
| W4 | Simulator `dev.py sim tracking`: synthetic coverage, trades, income, statements, prices, with planted failure cases (late sale correction, stale quote, broker dividend + bank credit, transfer, joint account, ended coverage, ambiguous match) and ground truth | test data |
| W5 | Worker job + API `/api/v1/wealth/customers/{id}/tracking` (portfolio, income, watchlist, goal progress, open questions, cases), case actions, event-to-customer matcher, `.xlsx` snapshot | WEALTH-09, 10, 11 |
| W6 | Web: Wealth tab sections (Portfolio record, Income, Watchlist, Goal progress, Open questions), review case cards in Actions, manager tracking health; InfoTips; graph HOLDS edge | WEALTH-10, 12 |
| W7 | Docs: PROJECT_STATUS, DECISIONS (ADR-074..078 proposed), runbook section 18, migration notes, full suite flag off + on, Ubuntu + Windows CI | gates |
| W8 (later, separate PR) | Two read-only assistant tools over tracking (cited, scope-filtered before retrieval); AI-off parity test | WEALTH-07 |

Proposed requirement IDs (ADR-074, P1, extend WEALTH-01..07): WEALTH-08 reconciled investment
record with coverage; WEALTH-09 dated valuation with freshness and partial totals; WEALTH-10
holdings watchlist apart from confirmed interests, research matching with reasons; WEALTH-11
material-change review cases with dedup, reopen rules and correction withdrawal; WEALTH-12
tracking health metrics and customer snapshot export.

## 6. ADRs to propose
- ADR-074 Wealth tracking layer scope and WEALTH-08..12 (handbook amendment proposal).
- ADR-075 Broker data as a wealth-owned feed (decided: not through core ingestion).
- ADR-076 Price observations as dated research records; freshness per source; partial totals.
- ADR-077 Wealth review cases beside the insight-bound action queue (same outcomes, feedback).
- ADR-078 Owner workbook import: what is loaded, labels, rights, what is excluded (after card).

## 7. Tests
Unit: every engine branch, incl. the guide's ATGL case (50 sh, cost ₹34,068, avg ₹681.36,
quote ₹913 dated 2024-05-18, target ₹720 -> one "confirm held and target" case, suppressed when
the quote is stale, no sell wording); the four matching groups; dividend counted once; transfer
not income; late sale withdraws the case and flags the plan. Integration: ingestion of the new
record types incl. correction versions; RLS; flag-off 404; route matrix; workbook import report
on a generated fixture with the real file's defects. Security: demographic invariance extended to
tracking; tools never see raw statements. e2e + axe on the new sections.
