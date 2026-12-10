# Retention policy

Generated from `backend/app/audit/retention.py` (do not edit by hand; a unit test
checks this file matches). Plan choice H3, GOV-02. Backups hold whatever the database
held when they were taken: a backup made before an erasure keeps the erased rows until
it is pruned (`dev.py backup --prune-days N`, runbook section 17).

## record

Kept. The legal period is set with the institution before a pilot.

| Table | Rule |
| --- | --- |
| `account` | Accounts. |
| `account_balance_snapshot` | Dated balances. |
| `account_holder` | Account holders, bitemporal. |
| `action_task` | Follow-up tasks; no external contact is ever made. |
| `app_user` | Users; disabled, not deleted, so audit actors stay resolvable. |
| `broker_coverage` | Authorised broker coverage and when it ended. |
| `broker_income` | Dividends and interest reported by the broker. |
| `broker_record` | Broker feed records as received, with outcome and reason. |
| `broker_statement` | Broker holding statements. |
| `broker_trade` | Broker trades, versioned by source version. |
| `card` | Cards. |
| `card_limit` | Card limits, versioned. |
| `card_statement` | Card statements. |
| `complaint` | Complaints. |
| `complaint_status_event` | Complaint status history. |
| `crm_opportunity` | CRM opportunities. |
| `data_quality_issue` | Rejected or conflicting source records. |
| `deposit_terms` | Deposit terms, versioned. |
| `financial_profile_fact` | Core financial profile facts, versioned. |
| `identity_review_case` | Identity cases awaiting or after review. |
| `insight` | Needs, opportunities and churn indicators with their state. |
| `insight_evidence` | Evidence ids behind each insight. |
| `institution` | Tenants. |
| `insurance_policy` | Insurance policies. |
| `interaction` | Interactions. |
| `loan` | Loans. |
| `loan_repayment` | Repayments. |
| `loan_schedule_item` | Repayment schedules. |
| `loan_terms` | Loan terms, versioned. |
| `marketing_consent` | Per-channel marketing consent and do-not-contact, versioned. |
| `match_key` | Keyed matching hashes (HMAC); no raw identifiers. |
| `ownership_assertion` | Who owns or controls what, bitemporal. |
| `party` | Customers and organisations; merges close rows, never delete them. |
| `party_identifier` | Keyed identifier hashes, versioned. |
| `party_merge` | Identity merges and splits, kept for reversal. |
| `relationship_manager` | Relationship managers. |
| `rm_assignment` | Customer to RM assignments, bitemporal. |
| `source_record` | Raw source records as received (immutable). |
| `txn` | Transactions (detail stays in PostgreSQL). |
| `wealth_holding` | Investments held at the bank (core product data, not the fact-find). |

## audit

Kept, including after an erasure.

| Table | Rule |
| --- | --- |
| `action_event` | Every transition of a follow-up task. |
| `audit_event` | Insert-only; UPDATE, DELETE and TRUNCATE are refused. |
| `decision_snapshot` | Inputs and outputs of each insight decision. |
| `erasure_request` | Who asked for an erasure, who decided, and row counts. |
| `identity_case_record` | Decisions on identity cases. |
| `llm_usage` | Model calls: tokens and cost only, no prompt or answer text. |
| `record_correction` | Correction requests for bank records: who asked, who decided, what changed. |

## erase_on_request

Erased after compliance four-eyes approval (ADR-069).

| Table | Rule |
| --- | --- |
| `allocation_scenario` | Stored allocation scenarios with their inputs. |
| `customer_price_target` | Price targets the customer told the RM. |
| `education_preference` | Education opt-out. |
| `education_session` | Education sessions. |
| `interest_feedback` | Declared sector interest. |
| `investor_fact` | Fact-find: income, expenses, assets, reserves. |
| `investor_goal` | Goals, versioned. |
| `knowledge_attempt` | Knowledge checks. |
| `plan_outcome` | Customer outcomes of those plans. |
| `plan_review` | Adviser reviews of those plans. |
| `questionnaire_response` | Risk questionnaire answers. |
| `suitability_result` | Stored readiness results with their inputs. |
| `wealth_choice` | Customer choices (no action, keep saving, ...). |
| `wealth_consent` | Wealth processing consent, versioned. |
| `wealth_monthly_review` | Recorded monthly portfolio reviews. |
| `wealth_plan` | Meeting plans. |
| `wealth_review_case` | Tracking review cases for the customer. |
| `wealth_review_event` | Transitions of those review cases. |

## purge

Deleted automatically.

| Table | Rule |
| --- | --- |
| `assistant_gap` | Redacted unanswered assistant questions. After 180 day(s) (FINWOVEN_ASSISTANT_GAP_RETENTION_DAYS). |
| `insight_refresh` | Queue of customers whose insights need a refresh; deleted when done. |
| `user_session` | Sessions: deleted at logout and after idle or absolute expiry. |
| `wealth_request` | Idempotency keys and stored responses of wealth writes. After 30 day(s). |

## reference

Kept, versioned; not personal data.

| Table | Rule |
| --- | --- |
| `allocation_policy` | Allocation policy versions with approvals. |
| `currency` | ISO currencies. |
| `education_content` | Neutral education cards. |
| `fx_rate` | Dated FX rates. |
| `instrument` | Instruments. |
| `instrument_exposure_version` | Look-through exposures, versioned. |
| `instrument_terms_version` | Instrument terms, versioned. |
| `issuer` | Issuers. |
| `issuer_sector` | Issuer to sector mapping. |
| `knowledge_form` | Knowledge check forms. |
| `market_event_review` | Compliance reviews of material events. |
| `market_event_version` | Research events by stage. |
| `price_observation` | Dated closing prices and NAVs with source and freshness. |
| `product_offering` | Products. |
| `questionnaire_version` | Questionnaire versions. |
| `research_record` | Research records as received. |
| `research_source` | Registered research sources and their rights. |
| `rule_set` | Intelligence rule versions with approvals. |
| `sector` | Sectors. |
| `sector_dossier_version` | Sector dossier versions. |
| `sector_metric_version` | Dated sector metrics with source rights. |
| `sentiment_window` | Aggregate sentiment counts; no customer link. |
| `suitability_policy` | Suitability policy versions with approvals. |

## operational

Machinery.

| Table | Rule |
| --- | --- |
| `alembic_version` | Migration marker. |
| `job_lease` | Worker leases; one row per job name. |
| `outbox_event` | Projection events (ids only). Kept for replay and lag checks; no purge job yet (open). |
| `projection_checkpoint` | Projection positions. |
| `schema_info` | Schema information. |

## synthetic_truth

Dev and test only; removed by `dev.py reset-dev`.

| Table | Rule |
| --- | --- |
| `sim_truth.education_truth` | True education outcomes. |
| `sim_truth.generation_run` | Simulator runs. |
| `sim_truth.record_truth` | True identity of each synthetic record. |
| `sim_truth.wealth_truth` | True fact-find of each synthetic customer. |

