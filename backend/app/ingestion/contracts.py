"""Data contracts for every CORE-01 source (handbook §4, §6; docs/ontology/ontology-v0.md).

Each source record arrives in a `SourceEnvelope` (handbook §6) whose payload must validate against
exactly one contract below, chosen by (source_system, entity_type). Contracts are strict: unknown
fields are rejected, money is integer minor units plus an ISO 4217 code, timestamps are
timezone-aware, intervals are half-open [from, to). Synthetic data only: every person or
organization record must say so.

The JSON Schemas in docs/contracts/ are generated from these models (`dev.py contracts`).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    model_validator,
)

SCHEMA_VERSION = 1

# ---------------------------------------------------------------------------- shared types

Key = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$", description="ISO 4217 alphabetic code")]


def _no_binary_float(value: object) -> object:
    """Exact quantities never come from binary floats (handbook §4: never binary float)."""
    if isinstance(value, float):
        raise ValueError("binary floats are not allowed; send a decimal string")
    return value


# Signed 64-bit range: the canonical columns are bigint. Strict: no floats, no numeric strings.
MinorUnits = Annotated[
    int, Strict(), Field(ge=-(2**63), le=2**63 - 1, description="Integer minor units")
]
NonNegMinor = Annotated[
    int, Strict(), Field(ge=0, le=2**63 - 1, description="Integer minor units, >= 0")
]
BasisPoints = Annotated[int, Strict(), Field(ge=0, le=100_000, description="1 bp = 0.01%")]
Units = Annotated[
    Decimal,
    BeforeValidator(_no_binary_float),
    Field(ge=0, max_digits=24, decimal_places=8, description="Exact decimal string"),
]
SyntheticFlag = Literal[True]


class SourceSystem(StrEnum):
    CORE_BANKING = "core_banking"
    CARDS = "cards"
    LOANS = "loans"
    WEALTH = "wealth"
    INSURANCE = "insurance"
    CRM = "crm"
    COMPLAINTS = "complaints"
    XREF = "xref"  # verified cross-reference feed (source key -> enterprise customer ID)
    REGISTRY = "registry"  # corporate registry: organizations, ownership, directorships


class EventType(StrEnum):
    SNAPSHOT = "snapshot"  # full current state of the entity as the source knows it
    EVENT = "event"  # an immutable business event (transaction, interaction, ...)
    CORRECTION = "correction"  # replaces an earlier version of the same source record


class VerificationStatus(StrEnum):
    DECLARED = "declared"
    VERIFIED = "verified"
    DISPUTED = "disputed"


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class _Interval(_Contract):
    """Half-open business-validity interval [valid_from, valid_to); None = open-ended."""

    valid_from: date
    valid_to: date | None = None

    @model_validator(mode="after")
    def _ordered(self) -> _Interval:
        if self.valid_to is not None and self.valid_to <= self.valid_from:
            raise ValueError("valid_to must be after valid_from (half-open interval)")
        return self


# ---------------------------------------------------------------------------- parties


class PartyKind(StrEnum):
    PERSON = "person"
    ORGANIZATION = "organization"


MatchToken = Annotated[
    str, Field(pattern=r"^[0-9a-f]{64}$", description="HMAC-SHA256 match key (hex)")
]


class IdentityTokens(_Contract):
    """Keyed hashes of identity attributes, made at landing from the source's raw `identity`
    object (app.identity.tokens). Raw values are never stored (owner decision D1)."""

    national_id: MatchToken | None = None
    date_of_birth: MatchToken | None = None
    mobile: MatchToken | None = None


class PartyRecord(_Contract):
    """Customer master (core banking CIF) or registry organization."""

    party_key: Key
    party_kind: PartyKind
    display_name: Annotated[str, Field(min_length=1, max_length=200)]
    synthetic: SyntheticFlag
    customer_since: date | None = None
    segment: Literal["mass", "affluent", "private", "sme", "corporate"] | None = None
    status: Literal["active", "dormant", "closed"]
    registration_number: Key | None = None  # organizations only (synthetic)
    identity_tokens: IdentityTokens | None = None  # persons only

    @model_validator(mode="after")
    def _kind_rules(self) -> PartyRecord:
        if self.party_kind is PartyKind.PERSON and self.registration_number is not None:
            raise ValueError("registration_number is only for organizations")
        if self.party_kind is PartyKind.ORGANIZATION and self.identity_tokens is not None:
            raise ValueError("identity_tokens are only for persons")
        if not self.display_name.endswith("(synthetic)"):
            raise ValueError("display_name must end with '(synthetic)'")
        return self


class CrossReference(_Contract):
    """A source system's own customer key mapped to the enterprise customer ID (CIF)."""

    source_system: SourceSystem
    source_party_key: Key
    party_key: Key
    verified: bool


class SourceCustomer(_Contract):
    """A product system's own customer record (loans, cards, wealth, insurance, complaints),
    keyed by that system's customer key. It links to a party only through a verified
    cross-reference, an approved match rule or a reviewer's decision (handbook §4)."""

    source_party_key: Key
    display_name: Annotated[str, Field(min_length=1, max_length=200)]
    synthetic: SyntheticFlag
    identity_tokens: IdentityTokens

    @model_validator(mode="after")
    def _synthetic_name(self) -> SourceCustomer:
        if not self.display_name.endswith("(synthetic)"):
            raise ValueError("display_name must end with '(synthetic)'")
        return self


class RelationshipManagerRecord(_Contract):
    rm_key: Key
    display_name: Annotated[str, Field(min_length=1, max_length=200)]
    branch_code: Key
    synthetic: SyntheticFlag


class RmAssignment(_Interval):
    rm_key: Key
    party_key: Key


class FinancialProfileFact(_Interval):
    """A versioned fact about a party, e.g. declared or verified annual income (bitemporal)."""

    fact_key: Key
    party_key: Key
    fact_type: Literal["annual_income", "monthly_salary_credit"]
    amount_minor: NonNegMinor
    currency: Currency
    verification_status: VerificationStatus


class OwnershipAssertion(_Interval):
    """Corporate relationships (handbook §4): reified so provenance and versions have identity."""

    assertion_key: Key
    subject_party_key: Key
    object_party_key: Key
    relation: Literal["OWNS", "DIRECTOR_OF", "EMPLOYED_BY"]
    share_bps: BasisPoints | None = None  # OWNS only
    verification_status: VerificationStatus

    @model_validator(mode="after")
    def _share_rules(self) -> OwnershipAssertion:
        if self.relation != "OWNS" and self.share_bps is not None:
            raise ValueError("share_bps is only for OWNS")
        if self.subject_party_key == self.object_party_key:
            raise ValueError("a party cannot relate to itself")
        return self


# ---------------------------------------------------------------------------- accounts


class AccountType(StrEnum):
    CURRENT = "current_account"
    SAVINGS = "savings_account"
    TERM_DEPOSIT = "term_deposit"


class AccountRecord(_Contract):
    account_key: Key
    product_code: Key
    account_type: AccountType
    currency: Currency
    opened_on: date
    closed_on: date | None = None
    status: Literal["active", "dormant", "closed"]
    opening_balance_minor: MinorUnits = 0

    @model_validator(mode="after")
    def _dates(self) -> AccountRecord:
        if self.closed_on is not None and self.closed_on < self.opened_on:
            raise ValueError("closed_on before opened_on")
        if (self.status == "closed") != (self.closed_on is not None):
            raise ValueError("closed accounts need closed_on, and only closed ones")
        return self


class AccountHolder(_Interval):
    """Joint holdings are one account with several holders (no double counting)."""

    account_key: Key
    party_key: Key
    role: Literal["primary", "joint", "authorized_signatory"]


class DepositTerms(_Contract):
    account_key: Key
    principal_minor: NonNegMinor
    currency: Currency
    rate_bps: BasisPoints
    start_date: date
    maturity_date: date
    compounding: Literal["simple", "quarterly"]

    @model_validator(mode="after")
    def _dates(self) -> DepositTerms:
        if self.maturity_date <= self.start_date:
            raise ValueError("maturity_date must be after start_date")
        return self


class TransactionRecord(_Contract):
    """Posted transaction (event history). Corrections reference the original, never edit it."""

    txn_key: Key
    account_key: Key
    posted_at: AwareDatetime
    value_date: date
    amount_minor: MinorUnits  # signed: credit > 0, debit < 0
    currency: Currency
    channel: Literal["branch", "atm", "upi", "neft", "imps", "card", "standing_order", "internal"]
    category: Literal[
        "salary",
        "transfer",
        "bill_payment",
        "card_spend",
        "cash",
        "interest",
        "fee",
        "loan_repayment",
        "deposit_open",
        "deposit_maturity",
        "investment",
        "insurance_premium",
        "refund",
        "other",
    ]
    reverses_txn_key: Key | None = None

    @model_validator(mode="after")
    def _non_zero(self) -> TransactionRecord:
        if self.amount_minor == 0:
            raise ValueError("amount_minor must not be zero")
        return self


class AccountBalanceSnapshot(_Contract):
    """End-of-day ledger balance as the core banking system reports it (for reconciliation)."""

    account_key: Key
    as_of: date
    ledger_balance_minor: MinorUnits
    currency: Currency


# ---------------------------------------------------------------------------- loans


class LoanRecord(_Contract):
    loan_key: Key
    borrower_source_key: Key  # loans system's own customer key, mapped via xref
    product_code: Key
    loan_type: Literal["home", "personal", "auto", "education", "business"]
    principal_minor: NonNegMinor
    currency: Currency
    rate_bps: BasisPoints
    tenor_months: Annotated[int, Field(ge=1, le=480)]
    disbursed_on: date
    installment_minor: NonNegMinor
    status: Literal["active", "closed", "written_off"]


class LoanScheduleItem(_Contract):
    loan_key: Key
    installment_no: Annotated[int, Field(ge=1, le=480)]
    due_date: date
    principal_minor: NonNegMinor
    interest_minor: NonNegMinor
    currency: Currency


class LoanRepayment(_Contract):
    repayment_key: Key
    loan_key: Key
    installment_no: Annotated[int, Field(ge=1, le=480)]
    paid_on: date
    principal_minor: NonNegMinor
    interest_minor: NonNegMinor
    late_fee_minor: NonNegMinor = 0
    currency: Currency


# ---------------------------------------------------------------------------- cards


class CardRecord(_Contract):
    """No card numbers: only the last four digits of a synthetic number."""

    card_key: Key
    cardholder_source_key: Key  # cards system's own customer key, mapped via xref
    product_code: Key
    card_type: Literal["credit", "debit"]
    last4: Annotated[str, Field(pattern=r"^[0-9]{4}$")]
    currency: Currency
    issued_on: date
    status: Literal["active", "blocked", "closed"]


class CardLimit(_Interval):
    card_key: Key
    limit_minor: NonNegMinor
    currency: Currency


class CardStatementRecord(_Contract):
    statement_key: Key
    card_key: Key
    period_end: date
    spend_minor: NonNegMinor
    payments_minor: NonNegMinor
    closing_balance_minor: MinorUnits
    minimum_due_minor: NonNegMinor
    paid_in_full: bool
    currency: Currency


# ---------------------------------------------------------------------------- wealth, insurance


class WealthHolding(_Interval):
    """Units and cost basis only. No market prices or values (no fabricated prices)."""

    holding_key: Key
    investor_source_key: Key  # wealth platform's own customer key, mapped via xref
    instrument_type: Literal["mutual_fund", "equity", "bond", "etf"]
    instrument_ref: Key  # synthetic instrument identifier, not a real ticker or ISIN
    units: Units
    cost_basis_minor: NonNegMinor
    currency: Currency


class InsurancePolicy(_Contract):
    policy_key: Key
    policyholder_source_key: Key  # insurer's own customer key, mapped via xref
    policy_type: Literal["life", "health", "motor", "home"]
    sum_assured_minor: NonNegMinor
    premium_minor: NonNegMinor
    premium_frequency: Literal["monthly", "quarterly", "annual"]
    currency: Currency
    start_date: date
    end_date: date
    status: Literal["in_force", "lapsed", "matured", "cancelled"]

    @model_validator(mode="after")
    def _dates(self) -> InsurancePolicy:
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date")
        return self


# ---------------------------------------------------------------------------- CRM, complaints


class InteractionRecord(_Contract):
    """Structured interaction log. No free-text notes in Phase 1."""

    interaction_key: Key
    party_key: Key
    rm_key: Key | None = None
    occurred_at: AwareDatetime
    channel: Literal["branch", "phone", "email", "app", "video"]
    topic: Literal["service", "product_enquiry", "review_meeting", "complaint_follow_up", "kyc"]
    outcome: Literal["resolved", "follow_up", "no_contact", "declined", "interested"]


class CrmOpportunity(_Contract):
    opportunity_key: Key
    party_key: Key
    rm_key: Key | None = None
    product_code: Key
    stage: Literal["identified", "contacted", "proposed", "won", "lost"]
    opened_at: AwareDatetime
    closed_at: AwareDatetime | None = None


class MarketingConsent(_Interval):
    """Consent to be contacted about products, per channel (owner decision 2026-12-09).
    `channel="all"` with status `withdrawn` is a do-not-contact request that overrides every
    channel. A later record for the same party and channel replaces the earlier one from its
    valid_from on. No record means unknown, which blocks marketing."""

    consent_key: Key
    party_key: Key
    channel: Literal["email", "phone", "sms", "app", "all"]
    purpose: Literal["product_marketing"]
    status: Literal["granted", "withdrawn"]


class ComplaintRecord(_Contract):
    complaint_key: Key
    complainant_source_key: Key  # complaints system's own key, mapped via xref
    opened_at: AwareDatetime
    category: Literal["fees", "service", "fraud", "card", "loan", "digital", "other"]
    severity: Literal["low", "medium", "high"]
    channel: Literal["branch", "phone", "email", "app", "regulator"]
    product_code: Key | None = None


class ComplaintStatusEvent(_Contract):
    complaint_key: Key
    status: Literal["open", "in_progress", "resolved", "rejected", "escalated", "reopened"]
    at: AwareDatetime


# ---------------------------------------------------------------------------- envelope + registry

CONTRACTS: dict[tuple[SourceSystem, str], type[_Contract]] = {
    (SourceSystem.CORE_BANKING, "party"): PartyRecord,
    (SourceSystem.CORE_BANKING, "relationship_manager"): RelationshipManagerRecord,
    (SourceSystem.CORE_BANKING, "rm_assignment"): RmAssignment,
    (SourceSystem.CORE_BANKING, "profile_fact"): FinancialProfileFact,
    (SourceSystem.CORE_BANKING, "account"): AccountRecord,
    (SourceSystem.CORE_BANKING, "account_holder"): AccountHolder,
    (SourceSystem.CORE_BANKING, "deposit_terms"): DepositTerms,
    (SourceSystem.CORE_BANKING, "transaction"): TransactionRecord,
    (SourceSystem.CORE_BANKING, "balance_snapshot"): AccountBalanceSnapshot,
    (SourceSystem.XREF, "cross_reference"): CrossReference,
    (SourceSystem.REGISTRY, "party"): PartyRecord,
    (SourceSystem.REGISTRY, "ownership_assertion"): OwnershipAssertion,
    (SourceSystem.LOANS, "source_customer"): SourceCustomer,
    (SourceSystem.CARDS, "source_customer"): SourceCustomer,
    (SourceSystem.WEALTH, "source_customer"): SourceCustomer,
    (SourceSystem.INSURANCE, "source_customer"): SourceCustomer,
    (SourceSystem.COMPLAINTS, "source_customer"): SourceCustomer,
    (SourceSystem.LOANS, "loan"): LoanRecord,
    (SourceSystem.LOANS, "loan_schedule_item"): LoanScheduleItem,
    (SourceSystem.LOANS, "loan_repayment"): LoanRepayment,
    (SourceSystem.CARDS, "card"): CardRecord,
    (SourceSystem.CARDS, "card_limit"): CardLimit,
    (SourceSystem.CARDS, "card_statement"): CardStatementRecord,
    (SourceSystem.WEALTH, "wealth_holding"): WealthHolding,
    (SourceSystem.INSURANCE, "insurance_policy"): InsurancePolicy,
    (SourceSystem.CRM, "interaction"): InteractionRecord,
    (SourceSystem.CRM, "crm_opportunity"): CrmOpportunity,
    (SourceSystem.CRM, "marketing_consent"): MarketingConsent,
    (SourceSystem.COMPLAINTS, "complaint"): ComplaintRecord,
    (SourceSystem.COMPLAINTS, "complaint_status"): ComplaintStatusEvent,
}


class SourceEnvelope(_Contract):
    """Handbook §6 event envelope. `payload` is validated separately against its contract."""

    source_system: SourceSystem
    source_record_id: Key
    source_version: Annotated[int, Field(ge=1)]
    entity_type: Annotated[str, Field(min_length=1, max_length=64)]
    entity_key: Key
    event_type: EventType
    schema_version: Literal[1] = 1
    effective_at: AwareDatetime
    source_emitted_at: AwareDatetime
    source_sequence: Annotated[int, Field(ge=0)] | None = None
    correlation_id: Key | None = None
    payload: dict[str, Any]

    @model_validator(mode="after")
    def _known_contract(self) -> SourceEnvelope:
        if (self.source_system, self.entity_type) not in CONTRACTS:
            raise ValueError(f"no contract for {self.source_system}/{self.entity_type}")
        return self


def contract_for(source_system: SourceSystem, entity_type: str) -> type[_Contract]:
    try:
        return CONTRACTS[(source_system, entity_type)]
    except KeyError:
        raise LookupError(f"no contract for {source_system}/{entity_type}") from None


def validate_payload(envelope: SourceEnvelope) -> _Contract:
    """Validate the payload against the envelope's contract (raises pydantic.ValidationError)."""
    return contract_for(envelope.source_system, envelope.entity_type).model_validate(
        envelope.payload
    )


def json_schemas() -> dict[str, dict[str, Any]]:
    """JSON Schema per contract, keyed '<source_system>.<entity_type>', plus the envelope."""
    schemas = {"envelope": SourceEnvelope.model_json_schema()}
    for (system, entity), model in sorted(CONTRACTS.items()):
        schemas[f"{system.value}.{entity}"] = model.model_json_schema()
    return schemas
