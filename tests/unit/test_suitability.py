"""Phase 5A readiness gates (WEALTH-01, handbook §18.4, §18.12 "Wealth")."""

from __future__ import annotations

import inspect
from dataclasses import replace
from datetime import date

import pytest

from app.suitability import engine
from app.suitability.engine import (
    SEED_POLICY,
    Consent,
    Fact,
    Goal,
    Policy,
    Questionnaire,
    assess,
    horizon,
)
from app.suitability.questionnaire import definition_v1

AS_OF = date(2026, 12, 9)
POLICY = Policy.from_thresholds(SEED_POLICY)


def _fact(t: str, amount: int | None = None, **kw: object) -> Fact:
    base: dict[str, object] = {
        "fact_type": t,
        "verification_status": "verified",
        "valid_from": date(2026, 6, 1),
    }
    if amount is not None:
        base |= {"amount_minor": amount, "currency": "INR"}
    return Fact(**(base | kw))  # type: ignore[arg-type]


def _facts(**overrides: Fact | None) -> dict[str, Fact]:
    facts = {
        "essential_expenses_monthly": _fact("essential_expenses_monthly", 50_000_00),
        "emergency_reserve": _fact("emergency_reserve", 700_000_00),  # 14 months
        "debt_service_monthly": _fact("debt_service_monthly", 10_000_00),
        "net_income_monthly": _fact("net_income_monthly", 150_000_00),  # 6.67%
        "investable_surplus": _fact("investable_surplus", 1_000_000_00),
        "legal_age_verified": _fact("legal_age_verified", flag_value=True),
        "external_holdings_known": _fact("external_holdings_known", flag_value=True),
    }
    for k, v in overrides.items():
        if v is None:
            facts.pop(k, None)
        else:
            facts[k] = v
    return facts


def _answers(reaction: str = "add_more", know: str = "good", **extra: str) -> dict[str, str]:
    a = {
        "loss_10": reaction,
        "loss_20": reaction,
        "loss_35": reaction,
        "funds_needed_in_downturn": "no",
        "gain_vs_loss": "yes",
    }
    a |= {f"knowledge_{f}": know for f in engine.FAMILIES}
    return a | extra


def _q(answers: dict[str, str] | None = None, **kw: object) -> Questionnaire:
    base: dict[str, object] = {
        "definition": definition_v1(),
        "status": "illustrative",
        "answers": answers or _answers(),
        "customer_confirmed": True,
        "review_due": date(2027, 12, 1),
    }
    return Questionnaire(**(base | kw))  # type: ignore[arg-type]


GOAL = Goal("g1", "retirement", "Retirement", 5_000_000_00, "INR", date(2045, 1, 1), 1, "active")


def _run(**kw: object) -> engine.Assessment:
    args: dict[str, object] = {
        "as_of": AS_OF,
        "policy": POLICY,
        "consent": Consent("granted", date(2026, 1, 1), None),
        "facts": _facts(),
        "goals": [GOAL],
        "questionnaire": _q(),
        "financial_stress": False,
    }
    return assess(**(args | kw))  # type: ignore[arg-type]


def test_complete_profile_is_ready_except_research_only_pre_ipo() -> None:
    a = _run()
    assert a.overall == "READY"
    assert a.capacity["band"] == "high" and a.willingness["band"] == "high"
    assert a.willingness["validated"] is False  # illustrative questionnaire
    assert {f: r.status for f, r in a.families.items() if f != "pre_ipo"} == dict.fromkeys(
        [f for f in engine.FAMILIES if f != "pre_ipo"], "READY"
    )
    assert a.families["pre_ipo"].status == "NOT_READY"
    assert a.families["pre_ipo"].reasons == ["research_only"]
    assert a.capacity["loss_budget_minor"] == 1_000_000_00 * 3000 // 10000


@pytest.mark.parametrize(
    ("target", "band"),
    [
        (date(2026, 12, 8), "past_due"),
        (date(2026, 12, 9), "immediate"),
        (date(2027, 6, 8), "immediate"),
        (date(2027, 6, 9), "short"),  # exactly 6 months: short (half-open)
        (date(2029, 12, 8), "short"),
        (date(2029, 12, 9), "medium"),  # exactly 3 years
        (date(2036, 12, 8), "medium"),
        (date(2036, 12, 9), "long"),  # exactly 10 years
        (date(2051, 12, 9), "long"),  # exactly 25 years: still long ("10 through 25")
        (date(2051, 12, 10), "extended"),
    ],
)
def test_horizon_bands_are_half_open(target: date, band: str) -> None:
    assert horizon(AS_OF, target) == band


def test_month_end_arithmetic() -> None:
    assert engine.add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)


def test_capacity_lower_than_willingness_blocks_and_explains() -> None:
    # 7 months of reserve, 30% debt service: capacity moderate; willingness high.
    a = _run(
        facts=_facts(
            emergency_reserve=_fact("emergency_reserve", 350_000_00),
            debt_service_monthly=_fact("debt_service_monthly", 45_000_00),
        )
    )
    assert a.capacity["band"] == "moderate" and a.willingness["band"] == "high"
    assert a.willingness["effective_band"] == "moderate"
    assert a.willingness["capacity_below_willingness"] is True
    for fam in ("direct_equity", "ipo"):
        assert a.families[fam].status == "NOT_READY"
        assert "capacity_below_requirement" in a.families[fam].reasons
    assert a.families["equity_funds"].status == "READY"


def test_low_willingness_blocks_higher_risk_families() -> None:
    a = _run(
        questionnaire=_q(_answers("sell_all", funds_needed_in_downturn="yes", gain_vs_loss="no"))
    )
    assert a.willingness["band"] == "low"
    assert "willingness_below_requirement" in a.families["equity_funds"].reasons
    assert a.families["debt_funds"].status == "READY"


@pytest.mark.parametrize("missing", engine.REQUIRED_FACTS)
def test_missing_fact_abstains(missing: str) -> None:
    a = _run(facts=_facts(**{missing: None}))
    assert a.overall == "REVIEW_REQUIRED"
    assert all(f"missing_{missing}" in r.reasons for r in a.families.values())
    assert all(r.status != "READY" for r in a.families.values())
    assert missing in a.unknowns


def test_stale_unverified_and_disputed_facts_abstain() -> None:
    a = _run(
        facts=_facts(
            emergency_reserve=_fact("emergency_reserve", 700_000_00, valid_from=date(2025, 1, 1)),
            investable_surplus=_fact("investable_surplus", 1, verification_status="declared"),
            net_income_monthly=_fact(
                "net_income_monthly", 150_000_00, verification_status="disputed"
            ),
        )
    )
    reasons = a.families["deposits"].reasons
    assert {
        "stale_emergency_reserve",
        "unverified_investable_surplus",
        "disputed_net_income_monthly",
    } <= set(reasons)
    assert a.overall == "REVIEW_REQUIRED"


@pytest.mark.parametrize(
    ("consent", "reason"),
    [
        (None, "consent_missing"),
        (Consent("withdrawn", date(2026, 1, 1), None), "consent_withdrawn"),
        (Consent("granted", date(2026, 1, 1), date(2026, 12, 9)), "consent_expired"),
    ],
)
def test_consent_gates_everything(consent: Consent | None, reason: str) -> None:
    a = _run(consent=consent)
    assert a.overall == "REVIEW_REQUIRED"
    assert all(reason in r.reasons and r.status != "READY" for r in a.families.values())


def test_short_term_liquidity_need_excludes_illiquid_products() -> None:
    soon = replace(GOAL, goal_key="g2", target_date=date(2027, 3, 1))
    a = _run(goals=[GOAL, soon])
    assert a.liquidity["immediate_need"] is True
    assert "liquidity_need" in a.families["pre_ipo"].reasons
    assert a.families["equity_funds"].status == "READY"  # liquid families unaffected


def test_reserve_shortfall_debt_and_stress_block_investments_not_deposits() -> None:
    a = _run(
        facts=_facts(emergency_reserve=_fact("emergency_reserve", 100_000_00)),
        financial_stress=True,
    )
    assert a.families["deposits"].status == "READY"
    for fam in ("debt_funds", "equity_funds", "etfs"):
        assert {"reserve_shortfall", "financial_stress"} <= set(a.families[fam].reasons)
        assert a.families[fam].status == "NOT_READY"
    assert a.capacity["reserve_shortfall_minor"] == 6 * 50_000_00 - 100_000_00
    assert a.capacity["band"] == "low"
    b = _run(facts=_facts(debt_service_monthly=_fact("debt_service_monthly", 70_000_00)))
    assert "debt_service_high" in b.families["equity_funds"].reasons


def test_knowledge_gap_and_legal_eligibility() -> None:
    a = _run(questionnaire=_q(_answers(know="none")))
    assert "knowledge_gap" in a.families["equity_funds"].reasons
    assert a.families["deposits"].status == "READY"  # no knowledge needed
    b = _run(facts=_facts(legal_age_verified=_fact("legal_age_verified", flag_value=False)))
    assert all(r.status == "NOT_READY" for r in b.families.values())
    c = _run(facts=_facts(legal_age_verified=None))
    assert "legal_age_unverified" in c.families["deposits"].reasons


def test_questionnaire_missing_unconfirmed_or_due() -> None:
    assert "questionnaire_missing" in _run(questionnaire=None).families["etfs"].reasons
    assert (
        "questionnaire_unconfirmed"
        in _run(questionnaire=_q(customer_confirmed=False)).families["etfs"].reasons
    )
    assert (
        "questionnaire_review_due"
        in _run(questionnaire=_q(review_due=AS_OF)).families["etfs"].reasons
    )


def test_mixed_currencies_are_not_converted() -> None:
    a = _run(facts=_facts(investable_surplus=_fact("investable_surplus", 100, currency="USD")))
    assert "mixed_currencies" in a.families["deposits"].reasons


def test_no_policy_abstains() -> None:
    a = _run(policy=None)
    assert a.overall == "REVIEW_REQUIRED"
    assert all(r.reasons == ["policy_missing"] for r in a.families.values())


def test_inputs_allowlist_has_no_demographic_parameters() -> None:
    params = set(inspect.signature(assess).parameters)
    assert params == {
        "as_of",
        "policy",
        "consent",
        "facts",
        "goals",
        "questionnaire",
        "financial_stress",
    }
    forbidden = {
        "gender",
        "age",
        "birth",
        "dob",
        "education",
        "occupation",
        "name",
        "segment",
        "social",
    }
    for cls in (Fact, Goal, Consent, Questionnaire):
        fields = set(inspect.signature(cls).parameters)
        assert not {f for f in fields if any(w in f for w in forbidden) and f != "label"}


def test_policy_thresholds_validation() -> None:
    import copy

    from pydantic import ValidationError

    from app.suitability.policy import seed_thresholds, validate_thresholds

    seed = seed_thresholds()
    assert Policy.from_thresholds(seed).families["pre_ipo"].research_only
    cases = []
    missing = copy.deepcopy(SEED_POLICY)
    del missing["families"]["ipo"]
    cases.append(missing)
    pre = copy.deepcopy(SEED_POLICY)
    pre["families"]["pre_ipo"]["research_only"] = False
    cases.append(pre)
    inverted = copy.deepcopy(SEED_POLICY)
    inverted["capacity_high_reserve_months"] = "3"
    cases.append(inverted)
    budget = copy.deepcopy(SEED_POLICY)
    budget["loss_budget_share_bps"]["high"] = 100
    cases.append(budget)
    extra = copy.deepcopy(SEED_POLICY)
    extra["gender_weight"] = 1
    cases.append(extra)
    for bad in cases:
        with pytest.raises((ValidationError, ValueError)):
            validate_thresholds(bad)
