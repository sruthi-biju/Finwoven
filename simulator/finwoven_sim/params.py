"""Simulator parameters and where each value comes from.

Every value is either `hand-set` (a documented engineering assumption, not a measurement) or
`derived` from an approved public dataset (owner decision 2026-12-09: UCI Bank Marketing and IBM
AML only; docs/data-sources/reference-datasets.md). Derived values are produced by
`python -m finwoven_sim derive` into derived_params.json next to this file, with source, licence
and date; only aggregate numbers are kept, never records.

Nothing here maps age, gender, education, occupation or any demographic to risk, capacity or
product propensity. Segment-dependent rates are product-ownership shapes for synthetic data only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

DERIVED_FILE = Path(__file__).with_name("derived_params.json")

SEGMENTS = ("mass", "affluent", "private")


@dataclass(frozen=True)
class Scale:
    name: str
    retail: int
    corporate: int
    months: int


SCALES = {
    "tiny": Scale("tiny", retail=24, corporate=3, months=4),
    "standard": Scale("standard", retail=1_000, corporate=100, months=12),  # handbook §7
    "benchmark": Scale("benchmark", retail=10_000, corporate=1_000, months=36),  # not run in CI
}


def _by_segment(mass: float, affluent: float, private: float) -> dict[str, float]:
    return {"mass": mass, "affluent": affluent, "private": private}


@dataclass(frozen=True)
class SimParams:
    # ------------------------------------------------------------ population (hand-set)
    segment_weights: dict[str, float] = field(default_factory=lambda: _by_segment(0.70, 0.25, 0.05))
    new_customer_share: float = 0.10  # onboarded inside the window
    usd_account_share: float = 0.03  # small share so multi-currency handling is exercised
    # Annual income medians in INR minor units, log-normal spread.
    income_median_minor: dict[str, float] = field(
        default_factory=lambda: _by_segment(4_00_000_00, 18_00_000_00, 75_00_000_00)
    )
    income_log_sigma: float = 0.45
    p_salary_hike: float = 0.30  # an income change inside the window

    # ------------------------------------------------------------ product ownership (hand-set)
    p_current_account: dict[str, float] = field(default_factory=lambda: _by_segment(0.2, 0.5, 0.8))
    p_joint_holder: float = 0.08
    p_term_deposit: dict[str, float] = field(default_factory=lambda: _by_segment(0.15, 0.35, 0.5))
    p_loan: dict[str, float] = field(default_factory=lambda: _by_segment(0.20, 0.30, 0.25))
    p_credit_card: dict[str, float] = field(default_factory=lambda: _by_segment(0.35, 0.7, 0.9))
    p_wealth: dict[str, float] = field(default_factory=lambda: _by_segment(0.05, 0.4, 0.8))
    p_insurance: dict[str, float] = field(default_factory=lambda: _by_segment(0.25, 0.5, 0.7))

    # ------------------------------------------------------------ transactions
    # Monthly counts (Poisson means) and INR medians per discretionary category (hand-set).
    monthly_counts: dict[str, float] = field(
        default_factory=lambda: {"upi": 8.0, "bill_payment": 3.0, "cash": 1.5, "transfer": 1.0}
    )
    amount_median_minor: dict[str, int] = field(
        default_factory=lambda: {
            "upi": 450_00,
            "bill_payment": 2_200_00,
            "cash": 3_000_00,
            "transfer": 8_000_00,
        }
    )
    # Log-normal spread of payment amounts. Candidate for derivation from IBM AML (shape only;
    # the INR medians above stay hand-set because IBM AML amounts are not INR).
    txn_log_sigma: float = 0.9
    card_spend_monthly_count: float = 6.0
    card_spend_median_minor: int = 1_500_00
    p_card_paid_in_full: float = 0.70

    # ------------------------------------------------------------ CRM, service (hand-set)
    interactions_per_month: float = 0.3
    opportunities_per_year: float = 0.6
    p_opportunity_before_new_product: float = 0.5
    # Share of campaign-style opportunities that convert. Candidate for derivation from UCI
    # Bank Marketing (subscription rate of contacted clients).
    p_opportunity_won: float = 0.10
    complaints_per_year: float = 0.08
    p_complaint_escalated: float = 0.10
    p_complaint_rejected: float = 0.20
    # Marketing consent (CRM, owner decision 2026-12-09, Phase 3 D1; hand-set). Per person and
    # channel: granted with these probabilities at onboarding; some people have no consent
    # record at all (must read as unknown, never as yes), some ask not to be contacted at all,
    # some withdraw one channel later. Persons only; organizations get no consent records.
    p_consent_by_channel: dict[str, float] = field(
        default_factory=lambda: {"email": 0.6, "phone": 0.5, "sms": 0.4, "app": 0.7}
    )
    p_no_consent_records: float = 0.10
    p_do_not_contact: float = 0.04
    p_consent_withdrawn: float = 0.10
    customers_per_rm: int = 50
    p_rm_reassignment: float = 0.10

    # ------------------------------------------------------------ loans, deposits, cards
    p_missed_installment: float = 0.03
    late_fee_minor: int = 500_00
    deposit_rate_bps: tuple[int, int] = (650, 760)

    # ------------------------------------------------------------ injected data-quality defects
    defect_rates: dict[str, float] = field(
        default_factory=lambda: {
            "late_arrival": 0.02,  # events only
            "duplicate_delivery": 0.01,
            "conflicting_duplicate": 0.002,  # transactions only
            "missing_field": 0.002,  # leaf records only
            "orphan_reference": 0.002,  # transactions only
            "unknown_currency": 0.001,  # transactions only
            "unverified_xref": 0.03,
            "xref_conflict": 0.005,
            "backdated_correction": 0.05,  # income facts
            # Identity (Phase 2): product-system customers with no cross-reference at all, but
            # full identity attributes (the match rules should link them) or no national ID
            # (a person should review them); a person onboarded twice under two CIFs.
            "missing_xref": 0.03,
            "partial_identity": 0.02,
            "duplicate_onboarding": 0.01,
        }
    )
    # A person sharing the previous person's name and date of birth (different ID and mobile):
    # a trap for name-based matching, which must never link them. Not a defect.
    p_lookalike: float = 0.02

    provenance: dict[str, str] = field(default_factory=dict)


def hand_set_provenance() -> dict[str, str]:
    return {f.name: "hand-set" for f in fields(SimParams) if f.name != "provenance"}


def load_params(derived_file: Path = DERIVED_FILE) -> SimParams:
    """Hand-set defaults, overridden by derived values when derived_params.json exists."""
    params = SimParams(provenance=hand_set_provenance())
    if not derived_file.exists():
        return params
    data: dict[str, Any] = json.loads(derived_file.read_text(encoding="utf-8"))
    overrides: dict[str, Any] = {}
    provenance = dict(params.provenance)
    known = {f.name for f in fields(SimParams)}
    for name, entry in data.get("parameters", {}).items():
        if name not in known or name == "provenance":
            raise ValueError(f"derived_params.json: unknown parameter {name!r}")
        overrides[name] = entry["value"]
        provenance[name] = f"derived: {entry['source']}"
    return replace(params, **overrides, provenance=provenance)
