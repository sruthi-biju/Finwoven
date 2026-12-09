"""Phase 5C engine: gates, discussion ranking and allocation scenarios (WEALTH-03/04)."""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from pydantic import ValidationError

from app.suitability.engine import FAMILIES, Goal
from app.wealth import allocation as al
from app.wealth.allocation_policy import SEED_SETTINGS, seed_settings, validate_settings

AS_OF = date(2026, 12, 1)
SETTINGS = seed_settings()


def _terms(**kw: Any) -> al.Terms:
    base: dict[str, Any] = {
        "asset_class": "equity",
        "ongoing_fee_bps": 100,
        "entry_fee_bps": 0,
        "exit_fee_bps": 0,
        "settlement_days": 3,
        "liquidity_class": "daily",
        "lockup_until": None,
        "min_investment_minor": 500_00,
        "distribution_approved": True,
        "valid_from": date(2026, 6, 1),
    }
    return al.Terms(**{**base, **kw})


def _fund(key: str, sectors: dict[str, int], **terms: Any) -> al.Instrument:
    return al.Instrument(
        key,
        f"Fund {key}",
        "mutual_fund",
        None,
        "INR",
        _terms(**terms),
        al.Exposure(sectors, {f"{key}-i{i}": 2500 for i in range(4)}),
    )


def _equity(key: str, sector: str) -> al.Instrument:
    return al.Instrument(
        key,
        f"Shares {key}",
        "direct_equity",
        key,
        "INR",
        _terms(),
        al.Exposure({sector: 10000}, {key: 10000}),
    )


FUNDS = [
    _fund("f1", {"s1": 10000}),
    _fund("f2", {"s2": 10000}),
    _fund("f3", {"s3": 10000}),
    _fund("f4", {"s4": 10000}),
    _fund("f5", {"s5": 10000}),
    _fund("f6", {"s6": 6000, "s1": 4000}),
]


def _goal(target: date = date(2040, 1, 1), amount: int = 50_00_000_00) -> Goal:
    return Goal("g1", "retirement", "Retirement", amount, "INR", target, 1, "active")


def _ctx(**kw: Any) -> al.Context:
    base: dict[str, Any] = {
        "as_of": AS_OF,
        "goal": _goal(),
        "families": dict.fromkeys(FAMILIES, "READY"),
        "interests": {},
        "sector_flags": {},
        "existing_sectors": {},
        "unmapped_holdings_minor": 0,
        "settings": SETTINGS,
    }
    return al.Context(**{**base, **kw})


def _run(
    ctx: al.Context,
    instruments: list[al.Instrument],
    amount: int = 10_00_000_00,
    budget: int | None = 10_00_000_00,
) -> dict[str, Any]:
    cands = al.compare(instruments, ctx)
    return al.scenario(
        ctx=ctx,
        candidates=cands,
        amount_minor=amount,
        investable_surplus_minor=20_00_000_00,
        loss_budget_minor=budget,
    )


def test_weights_and_amounts_sum_exactly_and_caps_hold() -> None:
    out = _run(_ctx(), FUNDS, amount=10_00_000_01)
    assert out["status"] == "feasible"
    assert sum(ln["weight_bps"] for ln in out["lines"]) == 10000
    assert sum(ln["amount_minor"] for ln in out["lines"]) == 10_00_000_01
    caps = SETTINGS["caps_bps"]
    risky = [ln for ln in out["lines"] if ln["family"] != "deposits"]
    assert all(ln["weight_bps"] <= caps["instrument"] for ln in risky)
    assert all(v <= caps["sector"] for v in out["sector_exposure_bps"].values())
    assert "No new investment" in out["no_new_investment"]["label"]


def test_look_through_sector_cap_binds_overlapping_funds() -> None:
    # s1 appears in f1 and (40%) in f6; together they may not pass the sector cap.
    out = _run(_ctx(), FUNDS)
    assert out["sector_exposure_bps"]["s1"] <= SETTINGS["caps_bps"]["sector"]


def test_caps_that_cannot_be_met_give_no_plan() -> None:
    # Six funds all in one sector: the 35% sector cap cannot reach a 100% risky share.
    same = [_fund(f"x{i}", {"s1": 10000}) for i in range(6)]
    out = _run(_ctx(), same)
    assert out["status"] == "infeasible" and out["lines"] == []
    assert out["reasons"] == ["caps_prevent_allocation"]


def test_too_few_eligible_instruments_is_infeasible() -> None:
    out = _run(_ctx(), FUNDS[:2])
    assert out["status"] == "infeasible"
    assert out["reasons"] == ["too_few_eligible_instruments"]


def test_immediate_need_stays_in_deposits() -> None:
    ctx = _ctx(goal=_goal(target=date(2027, 3, 1)))
    out = _run(ctx, FUNDS)
    assert out["status"] == "feasible"
    assert [ln["family"] for ln in out["lines"]] == ["deposits"]
    assert out["horizon"] == "immediate"


def test_short_horizon_caps_risky_share_and_excludes_illiquid() -> None:
    funds = [*FUNDS, _fund("slow", {"s7": 10000}, liquidity_class="monthly")]
    ctx = _ctx(goal=_goal(target=date(2028, 12, 1)))
    cands = {c.instrument.instrument_key: c for c in al.compare(funds, ctx)}
    assert "liquidity_horizon_mismatch" in cands["slow"].reasons
    out = _run(ctx, funds)
    risky = sum(ln["weight_bps"] for ln in out["lines"] if ln["family"] != "deposits")
    assert risky <= SETTINGS["risky_share_max_bps"]["short"]


def test_ipo_and_pre_ipo_are_never_allocated() -> None:
    ipo = al.Instrument(
        "ipo1", "IPO", "ipo", "c1", "INR", _terms(), al.Exposure({"s1": 10000}, {"c1": 10000})
    )
    pre = al.Instrument(
        "pre1",
        "Unlisted",
        "pre_ipo",
        "c2",
        "INR",
        _terms(liquidity_class="locked", lockup_until=date(2030, 1, 1)),
        al.Exposure({"s2": 10000}, {"c2": 10000}),
    )
    cands = {c.instrument.instrument_key: c for c in al.compare([*FUNDS, ipo, pre], _ctx())}
    assert "research_only" in cands["ipo1"].reasons and not cands["ipo1"].eligible
    assert "research_only" in cands["pre1"].reasons
    out = _run(_ctx(), [*FUNDS, ipo, pre])
    assert {ln["instrument_key"] for ln in out["lines"]}.isdisjoint({"ipo1", "pre1"})


def test_family_not_ready_blocks_and_review_abstains() -> None:
    fams = dict.fromkeys(FAMILIES, "READY") | {"equity_funds": "NOT_READY"}
    cands = al.compare(FUNDS, _ctx(families=fams))
    assert all(not c.eligible and "family_not_ready" in c.reasons for c in cands)
    fams = dict.fromkeys(FAMILIES, "REVIEW_REQUIRED")
    out = _run(_ctx(families=fams), FUNDS)
    assert out["status"] == "review_required" and "deposits_not_ready" in out["reasons"]


def test_missing_inputs_abstain() -> None:
    ctx = _ctx()
    cands = al.compare(FUNDS, ctx)
    out = al.scenario(
        ctx=ctx,
        candidates=cands,
        amount_minor=100,
        investable_surplus_minor=None,
        loss_budget_minor=None,
    )
    assert out["status"] == "review_required"
    assert set(out["reasons"]) == {"investable_surplus_unknown", "loss_budget_unknown"}


def test_amount_above_surplus_is_refused() -> None:
    ctx = _ctx()
    out = al.scenario(
        ctx=ctx,
        candidates=al.compare(FUNDS, ctx),
        amount_minor=30_00_000_00,
        investable_surplus_minor=20_00_000_00,
        loss_budget_minor=1,
    )
    assert out["reasons"] == ["amount_above_investable_surplus"]


def test_loss_budget_scales_risky_share_down() -> None:
    amount = 10_00_000_00
    out = _run(_ctx(), FUNDS, amount=amount, budget=amount * 1000 // 10000)
    assert out["status"] == "feasible" and "loss_budget_applied" in out["reasons"]
    assert out["stress_loss_minor"] <= out["loss_budget_minor"]
    assert sum(ln["amount_minor"] for ln in out["lines"]) == amount


def test_stale_or_blocked_research_and_terms_gate() -> None:
    ctx = _ctx(sector_flags={"s1": ["historical_stale"], "s2": ["sentiment_suppressed"]})
    cands = {c.instrument.instrument_key: c for c in al.compare(FUNDS, ctx)}
    assert "research_stale:s1" in cands["f1"].reasons
    assert "research_stale:s1" in cands["f6"].reasons
    assert cands["f2"].eligible  # sentiment alone does not block
    old = _fund("old", {"s9": 10000}, valid_from=date(2024, 1, 1))
    cand = al.compare([old], _ctx())[0]
    assert "terms_stale" in cand.reasons


def test_lockup_and_settlement_must_end_before_goal() -> None:
    locked = _fund("lk", {"s1": 10000}, lockup_until=date(2041, 1, 1))
    cand = al.compare([locked], _ctx())[0]
    assert "lockup_outlasts_goal" in cand.reasons


def test_ranking_uses_declared_interest_and_flags_missing() -> None:
    ctx = _ctx(interests={"s3": "interested", "s1": "not_interested"})
    cands = al.compare(FUNDS, ctx)
    assert cands[0].instrument.instrument_key == "f3"
    f2 = next(c for c in cands if c.instrument.instrument_key == "f2")
    assert "interest" in f2.missing and f2.components["interest"] is None
    # Interest never changes eligibility.
    assert {c.eligible for c in cands} == {True}


def test_fees_and_projections_are_net_and_ordered() -> None:
    out = _run(_ctx(), FUNDS)
    p = out["projections"]
    assert p["downside"]["value_minor"] <= p["base"]["value_minor"] <= p["upside"]["value_minor"]
    assert out["fees"]["ongoing_annual_minor"] > 0
    assert "not advice" in out["label"]


def test_split_exact_largest_remainder() -> None:
    assert al.split_exact(100, {"a": 1, "b": 1, "c": 1}) == {"a": 34, "b": 33, "c": 33}
    assert sum(al.split_exact(7, {"a": 3333, "b": 3333, "c": 3334}).values()) == 7


def test_below_minimum_investment_is_infeasible() -> None:
    funds = [replace(f, terms=replace(f.terms, min_investment_minor=10**12)) for f in FUNDS]  # type: ignore[arg-type]
    out = _run(_ctx(), funds)
    assert out["status"] == "infeasible"
    assert out["reasons"][0].startswith("below_minimum_investment:")


def test_one_instrument_below_its_minimum_is_dropped_and_the_rest_refill() -> None:
    big = _fund("f7", {"s7": 10000}, min_investment_minor=10**12)
    out = _run(_ctx(interests={"s7": "interested"}), [*FUNDS, big])
    assert out["status"] == "feasible"
    assert "below_minimum_dropped" in out["reasons"]
    assert "f7" not in {ln["instrument_key"] for ln in out["lines"]}
    assert sum(ln["weight_bps"] for ln in out["lines"]) == 10000


def test_policy_validation_refuses_unsafe_settings() -> None:
    bad = copy.deepcopy(SEED_SETTINGS)
    bad["liquidity_allowed"]["long"].append("locked")
    with pytest.raises(ValidationError):
        validate_settings(bad)
    bad = copy.deepcopy(SEED_SETTINGS)
    bad["risky_share_max_bps"]["immediate"] = 1000
    with pytest.raises(ValidationError):
        validate_settings(bad)
    bad = copy.deepcopy(SEED_SETTINGS)
    bad["ranking_weights_bps"]["goal_fit"] = 1
    with pytest.raises(ValidationError):
        validate_settings(bad)
    bad = copy.deepcopy(SEED_SETTINGS)
    bad["suited_horizons"]["pre_ipo"] = ["long"]
    with pytest.raises(ValidationError):
        validate_settings(bad)
