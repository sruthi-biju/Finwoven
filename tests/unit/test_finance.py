from __future__ import annotations

from datetime import date

import pytest

from app.core.finance import (
    add_months,
    amortization_schedule,
    deposit_maturity_minor,
    emi_minor,
    months_between,
)


def test_add_months_clamps_to_month_end() -> None:
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)


def test_months_between_counts_complete_months() -> None:
    assert months_between(date(2026, 1, 15), date(2026, 4, 14)) == 2
    assert months_between(date(2026, 1, 15), date(2026, 4, 15)) == 3


def test_emi_matches_textbook_value() -> None:
    # 10,00,000.00 INR at 9% for 120 months: EMI 12,667.58 INR (standard EMI tables).
    assert emi_minor(100_000_000, 900, 120) == 1_266_758


def test_zero_rate_emi_is_ceiling_split() -> None:
    assert emi_minor(1_000, 0, 3) == 334


@pytest.mark.parametrize(
    ("principal", "rate", "tenor"), [(100_000_000, 900, 120), (5_000_001, 1_450, 37), (999, 0, 7)]
)
def test_schedule_principal_sums_exactly(principal: int, rate: int, tenor: int) -> None:
    items = amortization_schedule(principal, rate, tenor, date(2026, 1, 10))
    assert len(items) == tenor
    assert sum(i.principal_minor for i in items) == principal
    assert all(i.principal_minor >= 0 and i.interest_minor >= 0 for i in items)
    assert items[0].due_date == date(2026, 2, 10)


def test_simple_deposit_one_year() -> None:
    # 1,00,000.00 at 7% simple for 365 days -> 1,07,000.00
    assert deposit_maturity_minor(
        10_000_000, 700, date(2025, 1, 1), date(2026, 1, 1), "simple"
    ) == (10_700_000)


def test_quarterly_deposit_one_year() -> None:
    # 4 whole quarters: 1,00,000 * (1.0175)^4 = 1,07,185.90
    value = deposit_maturity_minor(10_000_000, 700, date(2025, 1, 1), date(2026, 1, 1), "quarterly")
    assert value == 10_718_590


def test_bad_inputs_rejected() -> None:
    with pytest.raises(ValueError, match="maturity must be after start"):
        deposit_maturity_minor(1, 1, date(2026, 1, 1), date(2026, 1, 1), "simple")
    with pytest.raises(ValueError, match="unknown compounding"):
        deposit_maturity_minor(1, 1, date(2026, 1, 1), date(2026, 2, 1), "daily")
    with pytest.raises(ValueError, match="tenor >= 1"):
        emi_minor(1, 1, 0)
