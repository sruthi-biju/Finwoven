"""Source data contracts (CORE-01): every contract has a valid example and rejects bad input."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from app.devtools import contracts as contracts_tool
from app.ingestion.contracts import (
    CONTRACTS,
    EventType,
    SourceEnvelope,
    SourceSystem,
    contract_for,
    validate_payload,
)

S = SourceSystem
NOW = "2026-01-15T10:00:00+00:00"

VALID: dict[tuple[SourceSystem, str], dict[str, Any]] = {
    (S.CORE_BANKING, "party"): {
        "party_key": "CIF-000001",
        "party_kind": "person",
        "display_name": "Asha Rao (synthetic)",
        "synthetic": True,
        "customer_since": "2019-04-01",
        "segment": "mass",
        "status": "active",
    },
    **{
        (system, "source_customer"): {
            "source_party_key": "LNC-0001",
            "display_name": "Asha Rao (synthetic)",
            "synthetic": True,
            "identity_tokens": {"national_id": "a" * 64, "date_of_birth": "b" * 64},
        }
        for system in (S.LOANS, S.CARDS, S.WEALTH, S.INSURANCE, S.COMPLAINTS)
    },
    (S.REGISTRY, "party"): {
        "party_key": "CIF-900001",
        "party_kind": "organization",
        "display_name": "Lotus Textiles Pvt Ltd (synthetic)",
        "synthetic": True,
        "segment": "sme",
        "status": "active",
        "registration_number": "REG-0001",
    },
    (S.CORE_BANKING, "relationship_manager"): {
        "rm_key": "RM-01",
        "display_name": "RM One (synthetic)",
        "branch_code": "BR-001",
        "synthetic": True,
    },
    (S.CORE_BANKING, "rm_assignment"): {
        "rm_key": "RM-01",
        "party_key": "CIF-000001",
        "valid_from": "2020-01-01",
    },
    (S.CORE_BANKING, "profile_fact"): {
        "fact_key": "F-1",
        "party_key": "CIF-000001",
        "fact_type": "annual_income",
        "amount_minor": 120_000_000,
        "currency": "INR",
        "verification_status": "declared",
        "valid_from": "2026-01-01",
        "valid_to": "2026-06-01",
    },
    (S.REGISTRY, "ownership_assertion"): {
        "assertion_key": "OA-1",
        "subject_party_key": "CIF-000001",
        "object_party_key": "CIF-900001",
        "relation": "OWNS",
        "share_bps": 5100,
        "verification_status": "verified",
        "valid_from": "2021-03-01",
    },
    (S.CORE_BANKING, "account"): {
        "account_key": "ACC-1",
        "product_code": "SAV-STD",
        "account_type": "savings_account",
        "currency": "INR",
        "opened_on": "2019-04-01",
        "status": "active",
        "opening_balance_minor": 500_000,
    },
    (S.CORE_BANKING, "account_holder"): {
        "account_key": "ACC-1",
        "party_key": "CIF-000001",
        "role": "primary",
        "valid_from": "2019-04-01",
    },
    (S.CORE_BANKING, "deposit_terms"): {
        "account_key": "ACC-2",
        "principal_minor": 10_000_000,
        "currency": "INR",
        "rate_bps": 700,
        "start_date": "2025-01-01",
        "maturity_date": "2026-01-01",
        "compounding": "quarterly",
    },
    (S.CORE_BANKING, "transaction"): {
        "txn_key": "T-1",
        "account_key": "ACC-1",
        "posted_at": NOW,
        "value_date": "2026-01-15",
        "amount_minor": -25_000,
        "currency": "INR",
        "channel": "upi",
        "category": "bill_payment",
    },
    (S.CORE_BANKING, "balance_snapshot"): {
        "account_key": "ACC-1",
        "as_of": "2026-01-31",
        "ledger_balance_minor": -1_500,
        "currency": "INR",
    },
    (S.XREF, "cross_reference"): {
        "source_system": "cards",
        "source_party_key": "CC-77",
        "party_key": "CIF-000001",
        "verified": True,
    },
    (S.LOANS, "loan"): {
        "loan_key": "L-1",
        "borrower_source_key": "LB-5",
        "product_code": "PL-STD",
        "loan_type": "personal",
        "principal_minor": 50_000_000,
        "currency": "INR",
        "rate_bps": 1150,
        "tenor_months": 36,
        "disbursed_on": "2024-02-01",
        "installment_minor": 1_650_000,
        "status": "active",
    },
    (S.LOANS, "loan_schedule_item"): {
        "loan_key": "L-1",
        "installment_no": 1,
        "due_date": "2024-03-01",
        "principal_minor": 1_170_000,
        "interest_minor": 480_000,
        "currency": "INR",
    },
    (S.LOANS, "loan_repayment"): {
        "repayment_key": "R-1",
        "loan_key": "L-1",
        "installment_no": 1,
        "paid_on": "2024-03-01",
        "principal_minor": 1_170_000,
        "interest_minor": 480_000,
        "currency": "INR",
    },
    (S.CARDS, "card"): {
        "card_key": "C-1",
        "cardholder_source_key": "CC-77",
        "product_code": "CC-GOLD",
        "card_type": "credit",
        "last4": "4321",
        "currency": "INR",
        "issued_on": "2022-05-01",
        "status": "active",
    },
    (S.CARDS, "card_limit"): {
        "card_key": "C-1",
        "limit_minor": 20_000_000,
        "currency": "INR",
        "valid_from": "2022-05-01",
    },
    (S.CARDS, "card_statement"): {
        "statement_key": "CS-1",
        "card_key": "C-1",
        "period_end": "2026-01-10",
        "spend_minor": 1_200_000,
        "payments_minor": 1_000_000,
        "closing_balance_minor": 200_000,
        "minimum_due_minor": 10_000,
        "paid_in_full": False,
        "currency": "INR",
    },
    (S.WEALTH, "wealth_holding"): {
        "holding_key": "W-1",
        "investor_source_key": "WI-9",
        "instrument_type": "mutual_fund",
        "instrument_ref": "SYN-MF-0001",
        "units": "125.50000000",
        "cost_basis_minor": 2_500_000,
        "currency": "INR",
        "valid_from": "2025-06-01",
    },
    (S.INSURANCE, "insurance_policy"): {
        "policy_key": "P-1",
        "policyholder_source_key": "IN-3",
        "policy_type": "health",
        "sum_assured_minor": 50_000_000,
        "premium_minor": 1_800_000,
        "premium_frequency": "annual",
        "currency": "INR",
        "start_date": "2025-04-01",
        "end_date": "2026-04-01",
        "status": "in_force",
    },
    (S.CRM, "interaction"): {
        "interaction_key": "I-1",
        "party_key": "CIF-000001",
        "rm_key": "RM-01",
        "occurred_at": NOW,
        "channel": "phone",
        "topic": "review_meeting",
        "outcome": "follow_up",
    },
    (S.CRM, "crm_opportunity"): {
        "opportunity_key": "O-1",
        "party_key": "CIF-000001",
        "product_code": "CC-GOLD",
        "stage": "proposed",
        "opened_at": NOW,
    },
    (S.CRM, "marketing_consent"): {
        "consent_key": "MC-1",
        "party_key": "CIF-000001",
        "channel": "email",
        "purpose": "product_marketing",
        "status": "granted",
        "valid_from": "2026-01-01",
    },
    (S.COMPLAINTS, "complaint"): {
        "complaint_key": "CP-1",
        "complainant_source_key": "CM-4",
        "opened_at": NOW,
        "category": "fees",
        "severity": "medium",
        "channel": "app",
    },
    (S.COMPLAINTS, "complaint_status"): {
        "complaint_key": "CP-1",
        "status": "resolved",
        "at": NOW,
    },
}


def test_every_contract_has_a_valid_example() -> None:
    assert set(VALID) == set(CONTRACTS)


@pytest.mark.parametrize("key", sorted(VALID), ids=lambda k: f"{k[0].value}.{k[1]}")
def test_valid_examples_pass_and_unknown_fields_fail(key: tuple[SourceSystem, str]) -> None:
    model = contract_for(*key)
    model.model_validate(VALID[key])
    with pytest.raises(ValidationError):
        model.model_validate({**VALID[key], "unexpected_field": 1})


def _with(key: tuple[SourceSystem, str], **changes: Any) -> dict[str, Any]:
    return {**VALID[key], **changes}


@pytest.mark.parametrize(
    ("key", "changes"),
    [
        # money: integers only (no floats, no numeric strings), ISO currency
        ((S.CORE_BANKING, "transaction"), {"amount_minor": 10.5}),
        ((S.CORE_BANKING, "transaction"), {"amount_minor": 1000.0}),
        ((S.CORE_BANKING, "transaction"), {"amount_minor": "1000"}),
        ((S.CORE_BANKING, "transaction"), {"amount_minor": 0}),
        ((S.CORE_BANKING, "transaction"), {"currency": "inr"}),
        ((S.CORE_BANKING, "transaction"), {"currency": "RUPEES"}),
        ((S.CORE_BANKING, "transaction"), {"posted_at": "2026-01-15T10:00:00"}),  # naive
        ((S.WEALTH, "wealth_holding"), {"units": 1.1}),  # binary float
        ((S.WEALTH, "wealth_holding"), {"units": "-1"}),
        # half-open intervals: end strictly after start
        ((S.CORE_BANKING, "profile_fact"), {"valid_to": "2026-01-01"}),
        ((S.CORE_BANKING, "account_holder"), {"valid_to": "2019-03-01"}),
        # synthetic-only and kind rules
        ((S.CORE_BANKING, "party"), {"synthetic": False}),
        ((S.CORE_BANKING, "party"), {"display_name": "Asha Rao"}),
        ((S.CORE_BANKING, "party"), {"registration_number": "REG-9"}),
        # identity: hashes only, never raw attributes; organizations carry none
        ((S.CORE_BANKING, "party"), {"identity": {"national_id": "SYN000000001"}}),
        ((S.CORE_BANKING, "party"), {"identity_tokens": {"national_id": "SYN000000001"}}),
        ((S.REGISTRY, "party"), {"identity_tokens": {"mobile": "c" * 64}}),
        ((S.LOANS, "source_customer"), {"display_name": "Asha Rao"}),
        ((S.CORE_BANKING, "relationship_manager"), {"synthetic": False}),
        # corporate relationships
        ((S.REGISTRY, "ownership_assertion"), {"relation": "DIRECTOR_OF"}),  # share on non-OWNS
        ((S.REGISTRY, "ownership_assertion"), {"object_party_key": "CIF-000001"}),
        # account and product rules
        ((S.CORE_BANKING, "account"), {"status": "closed"}),  # closed without closed_on
        ((S.CORE_BANKING, "account"), {"closed_on": "2018-01-01", "status": "closed"}),
        ((S.CORE_BANKING, "deposit_terms"), {"maturity_date": "2024-12-31"}),
        ((S.INSURANCE, "insurance_policy"), {"end_date": "2025-04-01"}),
        ((S.CARDS, "card"), {"last4": "4321567812345678"}),  # never a card number
        ((S.LOANS, "loan"), {"tenor_months": 0}),
    ],
    ids=lambda v: str(v) if not isinstance(v, tuple) else f"{v[0].value}.{v[1]}",
)
def test_contract_rejects(key: tuple[SourceSystem, str], changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        contract_for(*key).model_validate(_with(key, **changes))


def _envelope(**changes: Any) -> dict[str, Any]:
    base = {
        "source_system": "core_banking",
        "source_record_id": "core_banking:T-1",
        "source_version": 1,
        "entity_type": "transaction",
        "entity_key": "T-1",
        "event_type": "event",
        "effective_at": NOW,
        "source_emitted_at": NOW,
        "payload": VALID[(S.CORE_BANKING, "transaction")],
    }
    return {**base, **changes}


def test_envelope_routes_payload_to_its_contract() -> None:
    env = SourceEnvelope.model_validate(_envelope())
    assert env.event_type is EventType.EVENT
    record = validate_payload(env)
    assert type(record).__name__ == "TransactionRecord"


@pytest.mark.parametrize(
    "changes",
    [
        {"entity_type": "spaceship"},  # no such contract
        {"source_system": "loans"},  # transaction is not a loans-system record
        {"source_version": 0},
        {"schema_version": 2},
        {"effective_at": "2026-01-15T10:00:00"},
    ],
)
def test_envelope_rejects(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SourceEnvelope.model_validate(_envelope(**changes))


def test_payload_errors_surface_from_validate_payload() -> None:
    env = SourceEnvelope.model_validate(
        _envelope(payload={**VALID[(S.CORE_BANKING, "transaction")], "amount_minor": 1.5})
    )
    with pytest.raises(ValidationError):
        validate_payload(env)


def test_lookup_of_unknown_contract_fails() -> None:
    with pytest.raises(LookupError):
        contract_for(S.CRM, "transaction")


def test_committed_json_schemas_are_current() -> None:
    committed = json.loads(contracts_tool.DEFAULT_OUT.read_text(encoding="utf-8"))
    assert committed == json.loads(contracts_tool.render()), "run: python scripts/dev.py contracts"
    assert len(committed) == len(CONTRACTS) + 1  # + envelope


def test_timestamps_parse_as_utc_aware() -> None:
    env = SourceEnvelope.model_validate(_envelope())
    assert env.effective_at == datetime(2026, 1, 15, 10, tzinfo=UTC)
