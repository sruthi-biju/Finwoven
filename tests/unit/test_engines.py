"""Core intelligence engines on hand-built feature sets (Phase 3 S3-S6, CORE-06..08): positive,
negative, blocked, missing and stale cases. Synthetic inputs; these tests check that the rules do
what they say, not that they predict anything."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

from app.core.temporal import AsOf
from app.intelligence import engines as e
from app.intelligence.features import Feature, FeatureParams, FeatureSet
from app.intelligence.rules import ChurnRules, NeedsRules, NextBestActionRules, OpportunityRules

V = date(2026, 11, 30)
CONSENTED = {"do_not_contact": False, "permitted_channels": ["email", "app"]}


def fs(**overrides: Any) -> FeatureSet:
    """A customer with one savings account, steady activity, consent, nothing else."""
    base: dict[str, Feature] = {
        "held_families": Feature(
            "held_families", "known", frozenset({"savings_account"}), sources=("account:A1",)
        ),
        "maturing_deposits": Feature("maturing_deposits", "known", []),
        "core_banking_freshness": Feature("core_banking_freshness", "known", V),
        "activity": Feature(
            "activity", "known", {"recent": 40, "prior": 42}, sources=("account:A1",)
        ),
        "balances": Feature(
            "balances",
            "known",
            {"INR": {"start_minor": 100_000, "end_minor": 95_000}},
            sources=("account:A1",),
        ),
        "closed_accounts": Feature("closed_accounts", "known", []),
        "complaints": Feature("complaints", "known", []),
        "missed_repayments": Feature("missed_repayments", "known", []),
        "loan_remaining_instalments": Feature("loan_remaining_instalments", "known", []),
        "crm_interest": Feature(
            "crm_interest", "known", {"open_opportunities": [], "interest_interactions": []}
        ),
        "salary_change": Feature("salary_change", "known", None),
        "marketing_consent": Feature(
            "marketing_consent", "known", CONSENTED, sources=("marketing_consent:MC1",)
        ),
    }
    for name, value in overrides.items():
        base[name] = value if isinstance(value, Feature) else Feature(name, "known", value)
    return FeatureSet(
        uuid.uuid4(), AsOf(V, datetime(2026, 12, 1, tzinfo=UTC)), FeatureParams(), base
    )


def interest(family: str, code: str = "X-1") -> Feature:
    return Feature(
        "crm_interest",
        "known",
        {
            "open_opportunities": [
                {"opportunity": "OP1", "product_code": code, "family": family, "opened_on": V}
            ],
            "interest_interactions": [],
        },
        sources=("crm_opportunity:OP1",),
    )


SERIOUS = [
    {
        "complaint": "CM1", "severity": "high", "category": "fees", "opened_on": V,
        "status": "open", "unresolved": True, "serious": True,
    }
]  # fmt: skip
MISSED = Feature(
    "missed_repayments",
    "known",
    [{"loan": "L1", "installment_no": 3, "due_date": V}],
    sources=("loan:L1",),
)


# --------------------------------------------------------------------------- opportunity
def test_explicit_interest_with_consent_is_eligible() -> None:
    r = e.opportunity(fs(crm_interest=interest("insurance", "INS-HEALTH")), OpportunityRules())
    assert [(c.family, c.eligibility) for c in r.candidates] == [("insurance", "eligible")]
    assert r.candidates[0].reasons[0].evidence == ("crm_opportunity:OP1",)


def test_no_signal_no_candidate() -> None:
    assert e.opportunity(fs(), OpportunityRules()).candidates == ()


def test_already_held_is_excluded() -> None:
    r = e.opportunity(fs(crm_interest=interest("savings_account")), OpportunityRules())
    assert r.candidates == () and r.excluded[0].code == "already_held"


def test_missing_consent_blocks() -> None:
    r = e.opportunity(
        fs(
            crm_interest=interest("wealth"),
            marketing_consent=Feature("marketing_consent", "unknown"),
        ),
        OpportunityRules(),
    )
    assert r.candidates[0].eligibility == "blocked"
    assert [b.code for b in r.candidates[0].blocks] == ["consent_unknown"]


def test_do_not_contact_and_no_channel_block() -> None:
    dnc = fs(
        crm_interest=interest("wealth"),
        marketing_consent={"do_not_contact": True, "permitted_channels": []},
    )
    none = fs(
        crm_interest=interest("wealth"),
        marketing_consent={"do_not_contact": False, "permitted_channels": []},
    )
    assert e.opportunity(dnc, OpportunityRules()).candidates[0].blocks[0].code == "do_not_contact"
    assert e.opportunity(none, OpportunityRules()).candidates[0].blocks[0].code == (
        "no_permitted_channel"
    )


def test_serious_complaint_defers_sales() -> None:
    r = e.opportunity(fs(crm_interest=interest("wealth"), complaints=SERIOUS), OpportunityRules())
    assert [b.code for b in r.candidates[0].blocks] == ["serious_complaint"]
    off = OpportunityRules(defer_sales_on_serious_complaint=False)
    assert (
        e.opportunity(fs(crm_interest=interest("wealth"), complaints=SERIOUS), off)
        .candidates[0]
        .eligibility
        == "eligible"
    )


def test_stress_blocks_credit_only() -> None:
    loan = e.opportunity(
        fs(crm_interest=interest("loan"), missed_repayments=MISSED), OpportunityRules()
    )
    assert [b.code for b in loan.candidates[0].blocks] == ["financial_stress"]
    ins = e.opportunity(
        fs(crm_interest=interest("insurance"), missed_repayments=MISSED), OpportunityRules()
    )
    assert ins.candidates[0].eligibility == "eligible"


def test_maturing_deposit_is_a_renewal_candidate_even_when_held() -> None:
    held = Feature("held_families", "known", frozenset({"term_deposit"}))
    mat = Feature(
        "maturing_deposits", "known",
        [{"account": "TD1", "maturity_date": V, "principal_minor": 5, "currency": "INR"}],
        sources=("deposit_terms:TD1",),
    )  # fmt: skip
    r = e.opportunity(fs(held_families=held, maturing_deposits=mat), OpportunityRules())
    assert [(c.family, c.reasons[0].code) for c in r.candidates] == [
        ("term_deposit", "deposit_maturing")
    ]


# --------------------------------------------------------------------------- churn
def test_steady_customer_has_no_flag() -> None:
    r = e.churn(fs(), ChurnRules())
    assert (r.tier, r.signals, r.unknowns) == ("none", (), ())


def test_two_signals_attention_with_alternatives() -> None:
    r = e.churn(
        fs(
            activity={"recent": 10, "prior": 40},
            balances={"INR": {"start_minor": 100_000, "end_minor": 20_000}},
            salary_change={
                "previous_minor": 100,
                "current_minor": 50,
                "currency": "INR",
                "changed_on": V,
            },
        ),
        ChurnRules(),
    )
    assert r.tier == "attention"
    assert [s.code for s in r.signals] == ["activity_decline", "balance_outflow"]
    assert "income_change" in {a.code for a in r.alternatives}
    assert "not a probability" in r.note


def test_boundary_exactly_at_ratio_is_not_a_decline() -> None:
    assert e.churn(fs(activity={"recent": 20, "prior": 40}), ChurnRules()).tier == "none"
    assert e.churn(fs(activity={"recent": 19, "prior": 40}), ChurnRules()).tier == "watch"


def test_missing_and_stale_inputs_are_unknown_not_safe() -> None:
    r = e.churn(
        fs(
            activity=Feature("activity", "unknown", note="too little history"),
            balances=Feature("balances", "stale", note="stale"),
        ),
        ChurnRules(),
    )
    assert r.tier == "unknown"
    assert [u.code for u in r.unknowns] == ["activity_unknown", "balances_stale"]


def test_serious_complaint_and_closure() -> None:
    closed = Feature(
        "closed_accounts",
        "known",
        [{"account": "A9", "type": "savings_account", "closed_on": V}],
        sources=("account:A9",),
    )
    r = e.churn(fs(complaints=SERIOUS, closed_accounts=closed), ChurnRules())
    assert r.tier == "attention"
    assert {a.code for a in r.alternatives} == {"consolidation"}


def test_flag_always_has_an_alternative_explanation() -> None:
    closed = Feature(
        "closed_accounts",
        "known",
        [{"account": "A9", "type": "credit_card", "closed_on": V}],
        sources=("account:A9",),
    )
    r = e.churn(fs(closed_accounts=closed), ChurnRules(watch_signals=1))
    assert r.tier == "watch"
    assert [a.code for a in r.alternatives] == ["cause_not_established"]


# --------------------------------------------------------------------------- needs
def test_explicit_and_inferred_needs_stay_separate() -> None:
    mat = Feature(
        "maturing_deposits", "known",
        [{"account": "TD1", "maturity_date": V, "principal_minor": 5, "currency": "INR"}],
    )  # fmt: skip
    loans = Feature(
        "loan_remaining_instalments", "known", [{"loan": "L1", "loan_type": "auto", "remaining": 2}]
    )
    found = e.needs(
        fs(
            crm_interest=interest("wealth"),
            maturing_deposits=mat,
            loan_remaining_instalments=loans,
            salary_change=Feature(
                "salary_change",
                "known",
                {
                    "previous_minor": 100_000,
                    "current_minor": 130_000,
                    "currency": "INR",
                    "changed_on": V,
                },
                sources=("financial_profile_fact:F1", "financial_profile_fact:F2"),
            ),
        ),
        NeedsRules(),
    )
    kinds = [(n.kind, n.topic) for n in found]
    assert kinds == [
        ("explicit", "product_interest"),
        ("inferred", "reinvestment_decision"),
        ("inferred", "surplus_planning"),
        ("inferred", "post_loan_planning"),
    ]
    assert all(n.reason.evidence for n in found)


def test_unknown_income_is_an_unknown_need() -> None:
    found = e.needs(
        fs(salary_change=Feature("salary_change", "unknown", note="none")), NeedsRules()
    )
    assert [(n.kind, n.topic) for n in found] == [("unknown", "income_related")]


def test_small_salary_change_infers_nothing() -> None:
    found = e.needs(
        fs(
            salary_change={
                "previous_minor": 100_000,
                "current_minor": 110_000,
                "currency": "INR",
                "changed_on": V,
            }
        ),
        NeedsRules(),
    )
    assert found == ()


# --------------------------------------------------------------------------- next best action
def _nba(features: FeatureSet, rules: NextBestActionRules | None = None) -> e.ActionResult:
    o = e.opportunity(features, OpportunityRules())
    c = e.churn(features, ChurnRules())
    n = e.needs(features, NeedsRules())
    return e.next_best_action(features, o, c, n, rules or NextBestActionRules())


def test_no_action_always_present() -> None:
    assert [a.kind for a in _nba(fs()).actions] == ["no_action"]


def test_service_before_sales_and_blocked_sales_listed() -> None:
    r = _nba(fs(crm_interest=interest("wealth"), complaints=SERIOUS))
    kinds = [a.kind for a in r.actions]
    assert kinds[0] == "resolve_complaint" and kinds[-1] == "no_action"
    assert "discuss_product" not in kinds  # deferred by the complaint
    assert "serious_complaint" in {x.code for x in r.excluded}


def test_eligible_sale_carries_permitted_channels_only() -> None:
    r = _nba(fs(crm_interest=interest("insurance")))
    sale = next(a for a in r.actions if a.kind == "discuss_product")
    assert sale.purpose == "sales" and sale.channels == ("email", "app")


def test_cut_keeps_no_action() -> None:
    r = _nba(
        fs(
            crm_interest=interest("wealth"),
            complaints=SERIOUS,
            missed_repayments=MISSED,
            activity={"recent": 1, "prior": 40},
        ),
        NextBestActionRules(max_actions=2),
    )
    assert [a.kind for a in r.actions] == ["resolve_complaint", "no_action"]
    assert any(x.code == "below_cut" for x in r.excluded)


def test_results_serialise() -> None:
    features = fs(crm_interest=interest("wealth"))
    o = e.opportunity(features, OpportunityRules())
    assert e.to_json(o)["candidates"][0]["family"] == "wealth"
