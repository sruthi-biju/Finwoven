"""Retention policy (Phase 6 S5, GOV-02, handbook §12 and §104): one rule for every table.

This is the single list of what happens to each table's rows. tests/unit/test_retention_policy.py
checks that every table in the database has a rule, that the erase-on-request tables match the
erasure function (migration 0019, extended by 0021), that the purge windows match the worker,
and that docs/governance/retention-policy.md is this list rendered (`render_markdown`).

Rules:
- record: canonical banking and customer records. Kept; the legal retention period is set with
  the institution before a pilot, so this build deletes nothing automatically.
- audit: evidence of who did what and why (insert-only). Kept, including after an erasure.
- erase_on_request: a customer's optional wealth data, erased after a compliance four-eyes
  approval (ADR-069).
- purge: deleted automatically after `days` (worker retention job or session expiry).
- reference: versioned configuration, policies, research and product terms; not personal.
- operational: machinery (outbox, leases, checkpoints, migration markers). `note` says how long.
- synthetic_truth: the simulator's ground truth for tests and evaluation; dev and test only,
  removed by `dev.py reset-dev`, never present with real data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

Category = Literal[
    "record", "audit", "erase_on_request", "purge", "reference", "operational", "synthetic_truth"
]

WEALTH_REQUEST_DAYS = 30  # mirrors worker.retention.WEALTH_REQUEST_RETENTION_DAYS


@dataclass(frozen=True)
class Rule:
    category: Category
    note: str
    days: int | None = None  # purge after N days (None: purged by an event, see note)
    setting: str | None = None  # the .env setting that overrides `days`, if any


def _r(note: str) -> Rule:
    return Rule("record", note)


def _ref(note: str) -> Rule:
    return Rule("reference", note)


def _erase(note: str) -> Rule:
    return Rule("erase_on_request", note)


RETENTION: Final[dict[str, Rule]] = {
    # Core banking records (CORE-01..05).
    "party": _r("Customers and organisations; merges close rows, never delete them."),
    "party_identifier": _r("Keyed identifier hashes, versioned."),
    "party_merge": _r("Identity merges and splits, kept for reversal."),
    "match_key": _r("Keyed matching hashes (HMAC); no raw identifiers."),
    "identity_review_case": _r("Identity cases awaiting or after review."),
    "ownership_assertion": _r("Who owns or controls what, bitemporal."),
    "account": _r("Accounts."),
    "account_holder": _r("Account holders, bitemporal."),
    "account_balance_snapshot": _r("Dated balances."),
    "txn": _r("Transactions (detail stays in PostgreSQL)."),
    "loan": _r("Loans."),
    "loan_terms": _r("Loan terms, versioned."),
    "loan_schedule_item": _r("Repayment schedules."),
    "loan_repayment": _r("Repayments."),
    "deposit_terms": _r("Deposit terms, versioned."),
    "card": _r("Cards."),
    "card_limit": _r("Card limits, versioned."),
    "card_statement": _r("Card statements."),
    "insurance_policy": _r("Insurance policies."),
    "wealth_holding": _r("Investments held at the bank (core product data, not the fact-find)."),
    "complaint": _r("Complaints."),
    "complaint_status_event": _r("Complaint status history."),
    "interaction": _r("Interactions."),
    "crm_opportunity": _r("CRM opportunities."),
    "marketing_consent": _r("Per-channel marketing consent and do-not-contact, versioned."),
    "financial_profile_fact": _r("Core financial profile facts, versioned."),
    "relationship_manager": _r("Relationship managers."),
    "rm_assignment": _r("Customer to RM assignments, bitemporal."),
    "source_record": _r("Raw source records as received (immutable)."),
    "data_quality_issue": _r("Rejected or conflicting source records."),
    "insight": _r("Needs, opportunities and churn indicators with their state."),
    "insight_evidence": _r("Evidence ids behind each insight."),
    "action_task": _r("Follow-up tasks; no external contact is ever made."),
    "institution": _r("Tenants."),
    "app_user": _r("Users; disabled, not deleted, so audit actors stay resolvable."),
    # Audit and decision evidence (handbook §104).
    "audit_event": Rule("audit", "Insert-only; UPDATE, DELETE and TRUNCATE are refused."),
    "decision_snapshot": Rule("audit", "Inputs and outputs of each insight decision."),
    "action_event": Rule("audit", "Every transition of a follow-up task."),
    "identity_case_record": Rule("audit", "Decisions on identity cases."),
    "erasure_request": Rule("audit", "Who asked for an erasure, who decided, and row counts."),
    "record_correction": Rule(
        "audit", "Correction requests for bank records: who asked, who decided, what changed."
    ),
    "llm_usage": Rule("audit", "Model calls: tokens and cost only, no prompt or answer text."),
    # Optional wealth data (Behavioral Wealth Intelligence), erased on request.
    "wealth_consent": _erase("Wealth processing consent, versioned."),
    "investor_fact": _erase("Fact-find: income, expenses, assets, reserves."),
    "investor_goal": _erase("Goals, versioned."),
    "questionnaire_response": _erase("Risk questionnaire answers."),
    "suitability_result": _erase("Stored readiness results with their inputs."),
    "interest_feedback": _erase("Declared sector interest."),
    "allocation_scenario": _erase("Stored allocation scenarios with their inputs."),
    "knowledge_attempt": _erase("Knowledge checks."),
    "education_session": _erase("Education sessions."),
    "education_preference": _erase("Education opt-out."),
    "wealth_choice": _erase("Customer choices (no action, keep saving, ...)."),
    "wealth_plan": _erase("Meeting plans."),
    "plan_review": _erase("Adviser reviews of those plans."),
    "plan_outcome": _erase("Customer outcomes of those plans."),
    "customer_price_target": _erase("Price targets the customer told the RM."),
    "wealth_monthly_review": _erase("Recorded monthly portfolio reviews."),
    "wealth_review_case": _erase("Tracking review cases for the customer."),
    "wealth_review_event": _erase("Transitions of those review cases."),
    # Broker feed (migration 0021): kept like other customer records, versioned.
    "broker_coverage": _r("Authorised broker coverage and when it ended."),
    "broker_record": _r("Broker feed records as received, with outcome and reason."),
    "broker_trade": _r("Broker trades, versioned by source version."),
    "broker_income": _r("Dividends and interest reported by the broker."),
    "broker_statement": _r("Broker holding statements."),
    # Automatic purges.
    "assistant_gap": Rule(
        "purge",
        "Redacted unanswered assistant questions.",
        days=180,
        setting="FINWOVEN_ASSISTANT_GAP_RETENTION_DAYS",
    ),
    "wealth_request": Rule(
        "purge", "Idempotency keys and stored responses of wealth writes.", days=WEALTH_REQUEST_DAYS
    ),
    "user_session": Rule("purge", "Sessions: deleted at logout and after idle or absolute expiry."),
    "insight_refresh": Rule(
        "purge", "Queue of customers whose insights need a refresh; deleted when done."
    ),
    # Reference and configuration (versioned, not personal).
    "currency": _ref("ISO currencies."),
    "fx_rate": _ref("Dated FX rates."),
    "product_offering": _ref("Products."),
    "rule_set": _ref("Intelligence rule versions with approvals."),
    "questionnaire_version": _ref("Questionnaire versions."),
    "suitability_policy": _ref("Suitability policy versions with approvals."),
    "allocation_policy": _ref("Allocation policy versions with approvals."),
    "instrument": _ref("Instruments."),
    "instrument_terms_version": _ref("Instrument terms, versioned."),
    "instrument_exposure_version": _ref("Look-through exposures, versioned."),
    "issuer": _ref("Issuers."),
    "issuer_sector": _ref("Issuer to sector mapping."),
    "sector": _ref("Sectors."),
    "sector_metric_version": _ref("Dated sector metrics with source rights."),
    "sector_dossier_version": _ref("Sector dossier versions."),
    "market_event_version": _ref("Research events by stage."),
    "market_event_review": _ref("Compliance reviews of material events."),
    "research_source": _ref("Registered research sources and their rights."),
    "research_record": _ref("Research records as received."),
    "price_observation": _ref("Dated closing prices and NAVs with source and freshness."),
    "sentiment_window": _ref("Aggregate sentiment counts; no customer link."),
    "education_content": _ref("Neutral education cards."),
    "knowledge_form": _ref("Knowledge check forms."),
    # Machinery.
    "outbox_event": Rule(
        "operational",
        "Projection events (ids only). Kept for replay and lag checks; no purge job yet (open).",
    ),
    "job_lease": Rule("operational", "Worker leases; one row per job name."),
    "projection_checkpoint": Rule("operational", "Projection positions."),
    "alembic_version": Rule("operational", "Migration marker."),
    "schema_info": Rule("operational", "Schema information."),
    # Simulator ground truth.
    "sim_truth.generation_run": Rule("synthetic_truth", "Simulator runs."),
    "sim_truth.record_truth": Rule("synthetic_truth", "True identity of each synthetic record."),
    "sim_truth.wealth_truth": Rule("synthetic_truth", "True fact-find of each synthetic customer."),
    "sim_truth.education_truth": Rule("synthetic_truth", "True education outcomes."),
}

CATEGORY_TEXT: Final[dict[str, str]] = {
    "record": "Kept. The legal period is set with the institution before a pilot.",
    "audit": "Kept, including after an erasure.",
    "erase_on_request": "Erased after compliance four-eyes approval (ADR-069).",
    "purge": "Deleted automatically.",
    "reference": "Kept, versioned; not personal data.",
    "operational": "Machinery.",
    "synthetic_truth": "Dev and test only; removed by `dev.py reset-dev`.",
}


def erase_tables() -> set[str]:
    return {t for t, r in RETENTION.items() if r.category == "erase_on_request"}


def render_markdown() -> str:
    lines = [
        "# Retention policy",
        "",
        "Generated from `backend/app/audit/retention.py` (do not edit by hand; a unit test",
        "checks this file matches). Plan choice H3, GOV-02. Backups hold whatever the database",
        "held when they were taken: a backup made before an erasure keeps the erased rows until",
        "it is pruned (`dev.py backup --prune-days N`, runbook section 17).",
        "",
    ]
    order = list(CATEGORY_TEXT)
    for category in order:
        rows = sorted((t, r) for t, r in RETENTION.items() if r.category == category)
        lines += [f"## {category}", "", CATEGORY_TEXT[category], ""]
        lines += ["| Table | Rule |", "| --- | --- |"]
        for table, rule in rows:
            rule_text = rule.note
            if rule.days is not None:
                rule_text += f" After {rule.days} day(s)"
                rule_text += f" ({rule.setting})." if rule.setting else "."
            lines.append(f"| `{table}` | {rule_text} |")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    print(render_markdown())
