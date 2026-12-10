"""Investment tracking engines (proposed WEALTH-08..11): the guide's ATGL case and each rule."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.wealth import tracking as t

INR = "INR"


def _trade(key: str, side: t.Side, day: date, qty: str, net: int, inst: str = "ATGL") -> t.Trade:
    return t.Trade(key, inst, side, day, Decimal(qty), net, INR)


def _price(day: date, minor: int, inst: str = "ATGL", fresh: int | None = 3) -> t.Price:
    return t.Price(inst, day, minor, INR, "exchange-close", fresh)


# The guide (p4) uses the workbook's figures: 50 shares costing ₹34,068, a ₹913 quote on
# 18 May 2024, a recorded ₹720 target. Ledger and holding are the same position.
ATGL_BUY = _trade("T000025", "buy", date(2023, 2, 28), "50", 3_406_800)
ATGL_QUOTE = _price(date(2024, 5, 18), 91_300)
ATGL_TARGET = t.Target(1, "ATGL", "above", 72_000, INR, date(2023, 2, 28))


def test_atgl_ledger_and_statement_are_one_position() -> None:
    pos = t.positions([ATGL_BUY], date(2024, 5, 18))["ATGL"]
    assert pos.quantity == 50 and pos.cost_minor == 3_406_800
    assert pos.unit_cost_minor == Decimal("68136.00")  # ₹681.36
    rec = t.reconcile(
        [ATGL_BUY], [t.Statement("ATGL", date(2024, 5, 18), Decimal(50))], date(2024, 5, 18)
    )
    assert [r.status for r in rec] == ["matched"]
    assert rec[0].last_verified_quantity == 50


def test_atgl_target_crossing_asks_to_confirm_and_never_signals() -> None:
    held = {"ATGL": Decimal(50)}
    [check] = t.target_checks([ATGL_TARGET], [ATGL_QUOTE], held, date(2024, 5, 20))
    assert check.state == "reached"
    spec = t.target_case(check, "ATGL", None, date(2024, 5, 18))
    assert spec is not None
    assert spec.question == (
        "Confirm whether ATGL is still held and whether the target still applies."
    )
    assert spec.evidence["quote_date"] == "2024-05-18"
    assert spec.evidence["missing_coverage"] is True
    text = (spec.title + spec.question).lower()
    assert "sell" not in text and "buy" not in text


def test_atgl_stale_quote_suppresses_the_review() -> None:
    held = {"ATGL": Decimal(50)}
    [check] = t.target_checks([ATGL_TARGET], [ATGL_QUOTE], held, date(2026, 12, 10))
    assert check.state == "suppressed_stale"
    assert t.target_case(check, "ATGL", None, None) is None


def test_owner_reference_prices_are_never_fresh() -> None:
    p = _price(date(2024, 5, 18), 91_300, fresh=None)
    assert t.is_stale(p, date(2024, 5, 18))


def test_valuation_marks_partial_and_keeps_last_observation() -> None:
    trades = [ATGL_BUY, _trade("B2", "buy", date(2024, 1, 2), "10", 100_000, "XYZ")]
    held = t.positions(trades, date(2024, 5, 20)).values()
    valued = t.value(held, [ATGL_QUOTE], date(2024, 6, 30), INR)
    tot = t.totals(valued)
    atgl = next(v for v in valued if v.instrument_key == "ATGL")
    assert atgl.value_minor == 4_565_000 and atgl.stale  # shown, dated, but stale
    assert atgl.gain_minor == 1_158_200
    assert tot.partial and tot.missing_prices == 1 and tot.stale_prices == 1
    assert tot.current_share_bps == 0


def test_price_in_another_currency_is_not_used() -> None:
    usd = t.Price("ATGL", date(2024, 5, 18), 1_100, "USD", "x", 3)
    [v] = t.value(
        t.positions([ATGL_BUY], date(2024, 5, 18)).values(), [usd], date(2024, 5, 18), INR
    )
    assert v.price is None and v.value_minor is None


def test_average_cost_sale_transfer_and_corporate_action() -> None:
    trades = [
        _trade("1", "buy", date(2024, 1, 1), "100", 100_000),
        _trade("2", "buy", date(2024, 1, 2), "100", 200_000),
        _trade("3", "sell", date(2024, 2, 1), "50", 90_000),
        _trade("4", "corporate_action", date(2024, 3, 1), "150", 0),
        _trade("5", "transfer_out", date(2024, 4, 1), "100", 0),
    ]
    p = t.positions(trades, date(2024, 12, 31))["ATGL"]
    # avg 1500/unit; sale removes 75,000 cost -> realised 15,000; bonus doubles units.
    assert p.realised_minor == 15_000
    assert p.quantity == 200
    assert p.cost_minor == 225_000 - 75_000  # transfer-out took 100 of 300 units' cost
    assert not p.gaps


def test_oversold_ledger_is_a_gap_not_a_negative_position() -> None:
    p = t.positions([ATGL_BUY, _trade("S", "sell", date(2024, 6, 1), "60", 1)], date(2024, 12, 1))[
        "ATGL"
    ]
    assert p.quantity == 50 and p.gaps


def test_late_sale_correction_makes_statement_differ_and_keeps_last_verified() -> None:
    stmts = [
        t.Statement("ATGL", date(2024, 5, 18), Decimal(50)),
        t.Statement("ATGL", date(2024, 7, 1), Decimal(0)),
    ]
    [r] = t.reconcile([ATGL_BUY], stmts, date(2024, 7, 2))
    assert r.status == "differs"
    assert (r.last_verified_quantity, r.last_verified_as_of) == (Decimal(50), date(2024, 5, 18))
    spec = t.discrepancy_case(r, "BRK1:ACC1", "ATGL")
    assert spec is not None and spec.kind == "position_discrepancy"
    # The late sale arrives: the ledger now agrees and no case is needed.
    sale = _trade("S1", "sell", date(2024, 6, 20), "50", 4_000_000)
    [r2] = t.reconcile([ATGL_BUY, sale], stmts, date(2024, 7, 2))
    assert r2.status == "matched" and t.discrepancy_case(r2, "x", "ATGL") is None


def test_broker_dividend_and_bank_credit_count_once() -> None:
    inc = [
        t.Income("D1", "ATGL", date(2024, 3, 5), 5_000, INR),
        t.Income("D2", "ATGL", date(2024, 9, 5), 5_000, INR),
    ]
    credits = [
        t.BankCredit("TX1", date(2024, 3, 7), 5_000, INR),
        t.BankCredit("TX2", date(2024, 3, 8), 5_000, INR),  # unrelated same amount
        t.BankCredit("TX3", date(2024, 9, 20), 5_000, INR),
    ]  # outside the window
    m = t.match_income(inc, credits)
    assert m.matched == [("D1", "TX1")]
    assert m.unmatched_income == ["D2"]
    assert m.total_income_minor == 10_000  # counted once, from the broker side


def test_joint_account_share() -> None:
    [v] = t.value(
        t.positions([ATGL_BUY], date(2024, 5, 18)).values(),
        [ATGL_QUOTE],
        date(2024, 5, 18),
        INR,
        ownership_bps=5000,
    )
    assert v.quantity == 25 and v.cost_minor == 1_703_400 and v.value_minor == 2_282_500


def test_monthly_summary_separates_new_money_from_market_change() -> None:
    trades = [
        _trade("1", "buy", date(2024, 4, 10), "10", 100_000),
        _trade("2", "buy", date(2024, 5, 10), "10", 120_000),
    ]
    prices = [_price(date(2024, 4, 30), 11_000), _price(date(2024, 5, 31), 13_000)]
    inc = [t.Income("D", "ATGL", date(2024, 5, 15), 700, INR)]
    s = t.monthly_summary(trades, inc, prices, date(2024, 5, 1), INR)
    assert s.opening_value_minor == 110_000 and s.closing_value_minor == 260_000
    assert s.contributions_minor == 120_000 and s.withdrawals_minor == 0
    assert s.market_change_minor == 30_000 and s.income_minor == 700
    assert not s.partial


def test_monthly_summary_partial_when_quote_stale() -> None:
    s = t.monthly_summary([ATGL_BUY], [], [ATGL_QUOTE], date(2024, 7, 1), INR)
    assert s.partial and s.notes


EVENT = t.EventRef("EV1", "Chip subsidy", "semis", "ISS-A", date(2025, 1, 1), date(2025, 1, 2))


def test_research_matching_four_groups() -> None:
    direct = [t.Holding("A", "ISS-A", "semis")]
    fund = [t.Holding("F", None, None, {"semis": 2000}, {"ISS-A": 300}, date(2024, 12, 31))]
    undated_fund = [t.Holding("F", None, None, {"semis": 2000}, {"ISS-A": 300}, None)]
    assert t.match_event(EVENT, direct, set()).group == "direct_holder"
    m = t.match_event(EVENT, fund, set())
    assert m.group == "fund_holder" and "3.00%" in m.reasons[0]
    assert t.match_event(EVENT, undated_fund, set()).group == "unrelated"
    assert t.match_event(EVENT, [], {"semis"}).group == "interested"
    assert t.match_event(EVENT, [], {"banks"}).group == "unrelated"
    spec = t.research_case(EVENT, t.match_event(EVENT, [], {"semis"}))
    assert spec is not None and spec.kind == "research_education"
    assert t.research_case(EVENT, t.match_event(EVENT, [], set())) is None


def test_case_evidence_hash_is_stable() -> None:
    a = t.CaseSpec("k", "d", "t", "q", {"b": 1, "a": 2})
    b = t.CaseSpec("k", "d", "t", "q", {"a": 2, "b": 1})
    assert a.evidence_hash == b.evidence_hash
