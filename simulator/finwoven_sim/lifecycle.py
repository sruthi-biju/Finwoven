"""Coherent multi-source lifecycle simulator (CORE-01, handbook §7). Synthetic data only.

Produces handbook §6 envelopes from several synthetic source systems, each with its own keys,
plus ground truth (which simulated person or organization each record belongs to, and which
defects were injected). Same seed and scale -> identical output on every OS. Each person and
organization has its own random stream, so person N looks the same at every scale.

Coherence rules: salary credits follow the income fact; loan repayments, card payments, premiums,
deposit openings/maturities and investment purchases appear as core-banking debits/credits on the
same dates; balance snapshots equal opening balance plus posted transactions; loan schedules
amortise exactly; matured deposits are paid out and closed. No market prices are generated.
"""

from __future__ import annotations

import math
import zlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import numpy as np
from faker import Faker

from app.core.finance import (
    add_months,
    amortization_schedule,
    deposit_maturity_minor,
    emi_minor,
)
from finwoven_sim.params import SCALES, Scale, SimParams, load_params

DEFAULT_WINDOW_END = date(2026, 12, 1)  # fixed, so output never depends on today's date

PRODUCT_CATALOGUE: tuple[tuple[str, str, str], ...] = (
    ("SB-STD", "savings_account", "Savings account"),
    ("CA-STD", "current_account", "Current account"),
    ("CA-BIZ", "current_account", "Business current account"),
    ("TD-STD", "term_deposit", "Term deposit"),
    ("LN-HOME", "loan", "Home loan"),
    ("LN-PERS", "loan", "Personal loan"),
    ("LN-AUTO", "loan", "Auto loan"),
    ("LN-EDU", "loan", "Education loan"),
    ("LN-BUS", "loan", "Business loan"),
    ("CC-CLASSIC", "card", "Classic credit card"),
    ("CC-GOLD", "card", "Gold credit card"),
    ("DC-STD", "card", "Debit card"),
    ("MF-ADVISORY", "wealth", "Mutual fund platform"),
    ("INS-LIFE", "insurance", "Life insurance"),
    ("INS-HEALTH", "insurance", "Health insurance"),
)

LOAN_TYPES = {
    # type: (product, rate bps range, tenor months choices, principal median INR minor)
    "home": ("LN-HOME", (800, 950), (180, 240), 45_00_000_00),
    "personal": ("LN-PERS", (1_100, 1_600), (24, 36, 60), 3_00_000_00),
    "auto": ("LN-AUTO", (850, 1_100), (36, 60, 84), 7_00_000_00),
    "education": ("LN-EDU", (900, 1_200), (60, 84, 120), 10_00_000_00),
}


@dataclass
class Emission:
    source_system: str
    source_record_id: str
    source_version: int
    entity_type: str
    entity_key: str
    event_type: str
    effective_at: datetime
    source_emitted_at: datetime
    payload: dict[str, Any]
    true_entity_ref: str | None
    correlation_id: str | None = None
    defect_kinds: list[str] = field(default_factory=list)
    source_sequence: int = 0
    # Records whose defects would cascade to every child must not get leaf-only defects.
    leaf: bool = False

    def envelope(self) -> dict[str, Any]:
        return {
            "source_system": self.source_system,
            "source_record_id": self.source_record_id,
            "source_version": self.source_version,
            "entity_type": self.entity_type,
            "entity_key": self.entity_key,
            "event_type": self.event_type,
            "schema_version": 1,
            "effective_at": self.effective_at.isoformat(),
            "source_emitted_at": self.source_emitted_at.isoformat(),
            "source_sequence": self.source_sequence,
            "correlation_id": self.correlation_id,
            "payload": self.payload,
        }


@dataclass
class SimulationResult:
    seed: int
    scale: Scale
    window_start: date
    window_end: date
    emissions: list[Emission]
    params: SimParams
    products: tuple[tuple[str, str, str], ...] = PRODUCT_CATALOGUE

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = defaultdict(int)
        for e in self.emissions:
            out[f"{e.source_system}.{e.entity_type}"] += 1
        return dict(sorted(out.items()))


def _at(day: date, hour: int = 10, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=UTC)


def _iso(day: date) -> str:
    return day.isoformat()


@dataclass
class _Flow:
    """A core-banking posting to schedule on an account."""

    day: date
    amount: int
    channel: str
    category: str
    mandatory: bool = True
    hint: str = ""


@dataclass
class _Account:
    key: str
    product: str
    account_type: str
    currency: str
    opened_on: date
    owner_ref: str
    opening_balance: int
    flows: list[_Flow] = field(default_factory=list)
    closed_on: date | None = None


@dataclass(frozen=True)
class _Who:
    n: int
    cif: str
    ref: str
    savings: _Account


class _Builder:
    def __init__(self, params: SimParams, seed: int, scale: Scale, window_end: date) -> None:
        self.params = params
        self.seed = seed
        self.scale = scale
        self.window_end = window_end
        self.window_start = add_months(window_end, -scale.months)
        self.out: list[Emission] = []
        self.accounts: list[_Account] = []
        self.faker = Faker("en_IN")
        self.faker.seed_instance(seed)
        self.rm_keys: list[str] = []
        self.party_emitted: dict[str, datetime] = {}
        self.last_xref_emitted = _at(self.window_start, 0)
        # Raw synthetic identity attributes per CIF (landing replaces them with match hashes).
        self.identities: dict[str, dict[str, str]] = {}
        self.names: dict[str, str] = {}
        self.source_customers: set[tuple[str, str]] = set()

    # -------------------------------------------------------------- helpers
    def named(self, stream: int, index: int) -> Faker:
        """Faker re-seeded per entity, so a name never depends on how many came before."""
        self.faker.seed_instance(self.seed * 100_000_000 + stream * 10_000_000 + index)
        return self.faker

    def emit(
        self,
        system: str,
        entity_type: str,
        record_id: str,
        entity_key: str,
        payload: dict[str, Any],
        *,
        effective: datetime,
        emitted: datetime | None = None,
        version: int = 1,
        event_type: str = "snapshot",
        truth: str | None,
        leaf: bool = False,
    ) -> Emission:
        if emitted is None:  # parents (parties, RMs) a minute before records that refer to them
            lag = 5 if entity_type in {"party", "relationship_manager"} else 6
            emitted = max(effective, _at(self.window_start, 0)) + timedelta(minutes=lag)
        e = Emission(
            source_system=system,
            source_record_id=record_id,
            source_version=version,
            entity_type=entity_type,
            entity_key=entity_key,
            event_type=event_type,
            effective_at=effective,
            source_emitted_at=emitted,
            payload=payload,
            true_entity_ref=truth,
            correlation_id=truth,
            leaf=leaf,
        )
        self.out.append(e)
        return e

    def lognormal_minor(self, rng: np.random.Generator, median: float, sigma: float) -> int:
        return max(100, round(float(median) * math.exp(sigma * float(rng.standard_normal()))))

    def day_in(self, rng: np.random.Generator, start: date, end: date) -> date:
        """Uniform day in [start, end)."""
        span = (end - start).days
        return start + timedelta(days=int(rng.integers(0, max(span, 1))))

    def months(self) -> list[date]:
        return [add_months(self.window_start, i) for i in range(self.scale.months)]

    def in_window(self, day: date) -> bool:
        return self.window_start <= day < self.window_end

    def identity(self, n: int) -> dict[str, str]:
        """Synthetic identity attributes of person n, independent of everything else. The
        national ID uses a reserved SYN prefix and the mobile the unassigned +999 country code,
        so neither can be a real person's."""
        rng = np.random.default_rng([self.seed, 60, n])
        dob = self.window_end - timedelta(days=int(rng.integers(18 * 365, 80 * 365)))
        return {
            # unique per person: 7919 is coprime with 10**9, so this is a bijection
            "national_id": f"SYN{(n * 7919 + 104_729) % 10**9:09d}",
            "date_of_birth": dob.isoformat(),
            "mobile": f"+999{int(rng.integers(0, 10**10)):010d}",
        }

    def xref(
        self, rng: np.random.Generator, system: str, source_key: str, cif: str, ref: str
    ) -> bool:
        """Emit the product system's customer record and, usually, a cross-reference; returns
        whether the customer is linked by a verified cross-reference."""
        verified = not rng.random() < self.params.defect_rates["unverified_xref"]
        rates = self.params.defect_rates
        scenario = np.random.default_rng(
            [self.seed, 62, zlib.crc32(f"{system}:{source_key}".encode())]
        )
        draw = float(scenario.random())
        if draw < rates["missing_xref"] + rates["partial_identity"]:
            partial = draw >= rates["missing_xref"]
            identity = dict(self.identities[cif])
            if partial:
                del identity["national_id"]
            self.source_customer(
                system,
                source_key,
                cif,
                ref,
                identity,
                emitted=max(_at(self.window_start, 0), self.party_emitted[cif])
                + timedelta(minutes=2),
                defect="partial_identity" if partial else "missing_xref",
            )
            return False
        e = self.emit(
            "xref",
            "cross_reference",
            f"xref.{system}.{source_key}",
            source_key,
            {
                "source_system": system,
                "source_party_key": source_key,
                "party_key": cif,
                "verified": verified,
            },
            effective=_at(self.window_start, 0),
            # never before the party it links to (new customers arrive inside the window)
            emitted=max(_at(self.window_start, 0), self.party_emitted[cif]) + timedelta(minutes=1),
            truth=ref,
        )
        self.last_xref_emitted = e.source_emitted_at
        if not verified:
            e.defect_kinds.append("unverified_xref")
        self.source_customer(
            system,
            source_key,
            cif,
            ref,
            dict(self.identities[cif]),
            emitted=e.source_emitted_at + timedelta(minutes=1),
        )
        return verified

    def source_customer(
        self,
        system: str,
        source_key: str,
        cif: str,
        ref: str,
        identity: dict[str, str],
        *,
        emitted: datetime,
        defect: str | None = None,
    ) -> None:
        if (system, source_key) in self.source_customers:
            return
        self.source_customers.add((system, source_key))
        e = self.emit(
            system,
            "source_customer",
            f"{system}.cust.{source_key}",
            source_key,
            {
                "source_party_key": source_key,
                "display_name": self.names[cif],
                "synthetic": True,
                "identity": identity,
            },
            effective=_at(self.window_start, 0),
            emitted=emitted,
            truth=ref,
        )
        if defect:
            e.defect_kinds.append(defect)

    # -------------------------------------------------------------- reference data
    def relationship_managers(self, n_assigned: int) -> None:
        count = max(2, math.ceil(n_assigned / self.params.customers_per_rm))
        for i in range(1, count + 1):
            key = f"RM{i:04d}"
            self.rm_keys.append(key)
            self.emit(
                "core_banking",
                "relationship_manager",
                f"cb.rm.{key}",
                key,
                {
                    "rm_key": key,
                    "display_name": f"{self.named(3, i).name()} (synthetic)",
                    "branch_code": f"BR{(i - 1) % 12 + 1:02d}",
                    "synthetic": True,
                },
                effective=_at(self.window_start, 0),
                truth=f"RM:{key}",
            )

    def assign_rm(self, rng: np.random.Generator, cif: str, ref: str, start: date) -> None:
        rm = self.rm_keys[int(rng.integers(0, len(self.rm_keys)))]
        reassign = rng.random() < self.params.p_rm_reassignment
        change = self.day_in(
            rng, max(start, self.window_start) + timedelta(days=1), self.window_end
        )
        base = f"cb.rma.{cif}"
        payload = {"rm_key": rm, "party_key": cif, "valid_from": _iso(start), "valid_to": None}
        self.emit(
            "core_banking",
            "rm_assignment",
            f"{base}.1",
            cif,
            payload,
            effective=_at(start),
            truth=ref,
        )
        if reassign and change > start:
            new_rm = self.rm_keys[(self.rm_keys.index(rm) + 1) % len(self.rm_keys)]
            self.emit(
                "core_banking",
                "rm_assignment",
                f"{base}.1",
                cif,
                {**payload, "valid_to": _iso(change)},
                effective=_at(change),
                emitted=_at(change, 11),
                version=2,
                truth=ref,
            )
            self.emit(
                "core_banking",
                "rm_assignment",
                f"{base}.2",
                cif,
                {"rm_key": new_rm, "party_key": cif, "valid_from": _iso(change), "valid_to": None},
                effective=_at(change),
                emitted=_at(change, 11, 1),
                truth=ref,
            )

    # -------------------------------------------------------------- people
    def person(self, n: int, total: int) -> None:
        p = self.params
        rng = np.random.default_rng([self.seed, 1, n])
        ref, cif = f"P{n:06d}", f"CIF{n:07d}"
        segment = str(rng.choice(list(p.segment_weights), p=list(p.segment_weights.values())))
        if rng.random() < p.new_customer_share:
            since = self.day_in(rng, self.window_start, add_months(self.window_end, -1))
        else:
            since = self.window_start - timedelta(days=int(rng.integers(30, 3650)))
        start = max(since, self.window_start)
        identity = self.identity(n)
        name = f"{self.named(1, n).name()} (synthetic)"
        twin = np.random.default_rng([self.seed, 61, n])
        if n > 1 and twin.random() < p.p_lookalike:  # same name and birth date, another person
            name = f"{self.named(1, n - 1).name()} (synthetic)"
            identity["date_of_birth"] = self.identity(n - 1)["date_of_birth"]
        self.identities[cif], self.names[cif] = identity, name
        party_payload = {
            "party_key": cif,
            "party_kind": "person",
            "display_name": name,
            "synthetic": True,
            "customer_since": _iso(since),
            "segment": segment,
            "status": "active",
            "identity": dict(identity),
        }
        party = self.emit(
            "core_banking",
            "party",
            f"cb.party.{cif}",
            cif,
            party_payload,
            effective=_at(since),
            truth=ref,
        )
        self.party_emitted[cif] = party.source_emitted_at
        if twin.random() < p.defect_rates["duplicate_onboarding"]:
            # The same person onboarded again under a second CIF (no products on it).
            dup_cif = f"CIFD{n:06d}"
            dup_since = max(since, self.window_start) + timedelta(days=int(twin.integers(1, 60)))
            if dup_since < self.window_end:
                dup = self.emit(
                    "core_banking",
                    "party",
                    f"cb.party.{dup_cif}",
                    dup_cif,
                    {**party_payload, "party_key": dup_cif, "customer_since": _iso(dup_since)},
                    effective=_at(dup_since),
                    truth=ref,
                )
                dup.defect_kinds.append("duplicate_onboarding")
        if segment != "mass":
            self.assign_rm(rng, cif, ref, start)

        currency = "USD" if rng.random() < p.usd_account_share else "INR"
        income = self.lognormal_minor(rng, p.income_median_minor[segment], p.income_log_sigma)
        if currency == "USD":
            income = max(100, income // 85)  # scale only; no FX rate is stored or implied
        income = income // 1200 * 1200  # whole monthly amounts
        incomes = self.income_facts(
            rng, cif=cif, ref=ref, since=since, start=start, income=income, currency=currency
        )

        savings = self.open_account(
            ref,
            f"SB{n:07d}01",
            "SB-STD",
            "savings_account",
            currency=currency,
            opened_on=since,
            opening=income // 12 * 2,
        )
        self.hold(savings, cif, ref, "primary", since)
        if n > 1 and rng.random() < p.p_joint_holder:  # an earlier person: no scale dependence
            self.hold(
                savings, f"CIF{n - 1:07d}", f"P{n - 1:06d}", "joint", max(since, self.window_start)
            )
        for month in self.months():
            pay_day = month
            if pay_day >= start:
                amount = next(
                    a for (f, t, a) in incomes if f <= pay_day and (t is None or pay_day < t)
                )
                savings.flows.append(_Flow(pay_day, amount // 12, "neft", "salary"))
        self.discretionary(rng, savings, start, income)
        if rng.random() < p.p_current_account[segment]:
            current = self.open_account(
                ref,
                f"CA{n:07d}01",
                "CA-STD",
                "current_account",
                currency=currency,
                opened_on=since,
                opening=income // 24,
            )
            self.hold(current, cif, ref, "primary", since)
            self.discretionary(rng, current, start, income // 3)

        who = _Who(n, cif, ref, savings)
        if currency == "INR":
            self.products(rng, who, segment, income)
        self.service(rng, who, start)

    def consent(self, who: _Who, start: date) -> None:
        """Marketing consent per channel (CRM). Own random stream, so adding consent leaves
        every other generated record unchanged. A withdrawal ends the channel's current record
        (version 2 with valid_to) and starts a new one, as a CRM would."""
        p = self.params
        rng = np.random.default_rng([self.seed, 61, who.n])
        if rng.random() < p.p_no_consent_records:
            return
        since = max(start, self.window_start)
        current: dict[str, tuple[str, dict[str, Any]]] = {}
        count = 0

        def record(channel: str, status: str, day: date) -> None:
            nonlocal count
            key = f"MC{who.n:07d}{count:02d}"
            count += 1
            payload: dict[str, Any] = {
                "consent_key": key,
                "party_key": who.cif,
                "channel": channel,
                "purpose": "product_marketing",
                "status": status,
                "valid_from": _iso(day),
                "valid_to": None,
            }
            previous = current.get(channel)
            if previous is not None:
                old_key, old_payload = previous
                self.emit(
                    "crm",
                    "marketing_consent",
                    f"crm.mc.{old_key}",
                    old_key,
                    {**old_payload, "valid_to": _iso(day)},
                    effective=_at(day, 9),
                    emitted=_at(day, 17),
                    version=2,
                    truth=who.ref,
                )
            self.emit(
                "crm",
                "marketing_consent",
                f"crm.mc.{key}",
                key,
                payload,
                effective=_at(day, 9),
                emitted=_at(day, 18),
                truth=who.ref,
            )
            current[channel] = (key, payload)

        for channel, share in p.p_consent_by_channel.items():
            record(channel, "granted" if rng.random() < share else "withdrawn", since)
        if rng.random() < p.p_do_not_contact:
            record("all", "withdrawn", self.day_in(rng, since, self.window_end))
        granted = [ch for ch, (_k, pl) in current.items() if pl["status"] == "granted"]
        if granted and rng.random() < p.p_consent_withdrawn:
            day = self.day_in(rng, since + timedelta(days=1), self.window_end)
            if day > since:
                record(granted[int(rng.integers(0, len(granted)))], "withdrawn", day)

    def products(self, rng: np.random.Generator, who: _Who, segment: str, income: int) -> None:
        p = self.params
        if rng.random() < p.p_term_deposit[segment]:
            self.term_deposit(rng, who, income)
        if rng.random() < p.p_loan[segment]:
            self.loan(rng, who)
        if rng.random() < p.p_credit_card[segment]:
            self.credit_card(rng, who, segment)
        if rng.random() < p.p_wealth[segment]:
            self.wealth(rng, who, income)
        if rng.random() < p.p_insurance[segment]:
            self.insurance(rng, who, income)

    def income_facts(
        self,
        rng: np.random.Generator,
        *,
        cif: str,
        ref: str,
        since: date,
        start: date,
        income: int,
        currency: str,
    ) -> list[tuple[date, date | None, int]]:
        """Annual income fact versions. Returns the true (date range, amount) list used for
        salary credits, including any back-dated correction."""
        p = self.params
        base = f"cb.fact.INC{cif[3:]}"
        key = f"INC{cif[3:]}"
        payload = {
            "fact_key": key,
            "party_key": cif,
            "fact_type": "annual_income",
            "amount_minor": income,
            "currency": currency,
            "verification_status": "declared",
            "valid_from": _iso(since),
            "valid_to": None,
        }
        self.emit(
            "core_banking",
            "profile_fact",
            f"{base}.1",
            key,
            payload,
            effective=_at(since),
            truth=ref,
        )
        true_first = income
        version = 1
        if rng.random() < p.defect_rates["backdated_correction"]:
            true_first = income // 1200 * 1200 + (income // 10 // 1200 * 1200)
            when = self.day_in(rng, start + timedelta(days=1), self.window_end)
            version += 1
            e = self.emit(
                "core_banking",
                "profile_fact",
                f"{base}.1",
                key,
                {**payload, "amount_minor": true_first, "verification_status": "verified"},
                effective=_at(since),
                emitted=_at(when, 12),
                version=version,
                event_type="correction",
                truth=ref,
            )
            e.defect_kinds.append("backdated_correction")
        ranges: list[tuple[date, date | None, int]] = [(since, None, true_first)]
        if rng.random() < p.p_salary_hike:
            hike = add_months(self.window_start, int(rng.integers(1, self.scale.months)))
            if hike > since:
                new = (true_first * 110 // 100) // 1200 * 1200
                version += 1
                closed = {**payload, "amount_minor": true_first, "valid_to": _iso(hike)}
                if version > 2:
                    closed["verification_status"] = "verified"
                self.emit(
                    "core_banking",
                    "profile_fact",
                    f"{base}.1",
                    key,
                    closed,
                    effective=_at(hike),
                    emitted=_at(hike, 9),
                    version=version,
                    truth=ref,
                )
                self.emit(
                    "core_banking",
                    "profile_fact",
                    f"{base}.2",
                    f"{key}-2",
                    {
                        **payload,
                        "fact_key": f"{key}-2",
                        "amount_minor": new,
                        "verification_status": "verified",
                        "valid_from": _iso(hike),
                    },
                    effective=_at(hike),
                    emitted=_at(hike, 9, 1),
                    truth=ref,
                )
                ranges = [(since, hike, true_first), (hike, None, new)]
        return ranges

    # -------------------------------------------------------------- accounts
    def open_account(
        self,
        ref: str,
        key: str,
        product: str,
        account_type: str,
        *,
        currency: str,
        opened_on: date,
        opening: int,
    ) -> _Account:
        acct = _Account(
            key,
            product,
            account_type,
            currency,
            opened_on,
            ref,
            opening if opened_on < self.window_start else 0,
        )
        self.accounts.append(acct)
        return acct

    def hold(self, acct: _Account, cif: str, ref: str, role: str, start: date) -> None:
        self.emit(
            "core_banking",
            "account_holder",
            f"cb.holder.{acct.key}.{cif}",
            acct.key,
            {
                "account_key": acct.key,
                "party_key": cif,
                "role": role,
                "valid_from": _iso(start),
                "valid_to": None,
            },
            effective=_at(start),
            emitted=max(_at(start), _at(self.window_start, 0)) + timedelta(minutes=7),
            truth=ref,
        )

    def discretionary(
        self, rng: np.random.Generator, acct: _Account, start: date, income: int
    ) -> None:
        p = self.params
        scale_factor = max(0.3, min(5.0, income / p.income_median_minor["mass"]))
        for month in self.months():
            nxt = add_months(month, 1)
            if nxt <= start:
                continue
            for category, mean in p.monthly_counts.items():
                for _ in range(int(rng.poisson(mean))):
                    day = self.day_in(rng, max(month, start), nxt)
                    amount = self.lognormal_minor(
                        rng, p.amount_median_minor[category] * scale_factor, p.txn_log_sigma
                    )
                    channel = {
                        "upi": "upi",
                        "bill_payment": "neft",
                        "cash": "atm",
                        "transfer": "imps",
                    }[category]
                    cat = {"upi": "transfer", "cash": "cash"}.get(category, category)
                    acct.flows.append(_Flow(day, -amount, channel, cat, mandatory=False))

    def term_deposit(self, rng: np.random.Generator, who: _Who, income: int) -> None:
        n, cif, ref, savings = who.n, who.cif, who.ref, who.savings
        p = self.params
        tenor = int(rng.choice([6, 12, 24]))
        start = self.day_in(
            rng, add_months(self.window_start, -tenor + 1), add_months(self.window_end, -1)
        )
        start = max(start, savings.opened_on + timedelta(days=1))
        maturity = add_months(start, tenor)
        principal = max(10_000_00, income // 4 // 100_000 * 100_000)
        rate = int(rng.integers(p.deposit_rate_bps[0], p.deposit_rate_bps[1]))
        compounding = "simple" if tenor <= 6 else "quarterly"
        key = f"TD{n:07d}01"
        td = self.open_account(
            ref, key, "TD-STD", "term_deposit", currency="INR", opened_on=start, opening=principal
        )
        self.hold(td, cif, ref, "primary", start)
        if start >= self.window_start:
            savings.flows.append(_Flow(start, -principal, "internal", "deposit_open"))
            td.flows.append(_Flow(start, principal, "internal", "deposit_open"))
        self.emit(
            "core_banking",
            "deposit_terms",
            f"cb.td.{key}",
            key,
            {
                "account_key": key,
                "principal_minor": principal,
                "currency": "INR",
                "rate_bps": rate,
                "start_date": _iso(start),
                "maturity_date": _iso(maturity),
                "compounding": compounding,
            },
            effective=_at(start),
            emitted=_at(max(start, self.window_start), 0, 7),
            truth=ref,
        )
        if maturity < self.window_end:
            value = deposit_maturity_minor(principal, rate, start, maturity, compounding)
            td.flows.append(_Flow(maturity, value - principal, "internal", "interest"))
            td.flows.append(_Flow(maturity, -value, "internal", "deposit_maturity"))
            savings.flows.append(_Flow(maturity, value, "internal", "deposit_maturity"))
            td.closed_on = maturity

    def loan(self, rng: np.random.Generator, who: _Who) -> None:
        n, cif, ref, savings = who.n, who.cif, who.ref, who.savings
        p = self.params
        loan_type = str(rng.choice(list(LOAN_TYPES)))
        product, rates, tenors, median = LOAN_TYPES[loan_type]
        tenor = int(rng.choice(tenors))
        principal = self.lognormal_minor(rng, median, 0.4) // 1_000_00 * 1_000_00
        rate = int(rng.integers(rates[0], rates[1])) // 5 * 5
        disbursed = self.day_in(
            rng, add_months(self.window_start, -min(tenor - 1, 36)), add_months(self.window_end, -1)
        )
        disbursed = max(disbursed, savings.opened_on)
        borrower = f"LNC{n:07d}"
        self.xref(rng, "loans", borrower, cif, ref)
        if rng.random() < self.params.defect_rates["xref_conflict"]:
            wrong = f"CIF{(n % self.scale.retail) + 1:07d}"
            e = self.emit(
                "xref",
                "cross_reference",
                f"xref.loans.{borrower}.dup",
                borrower,
                {
                    "source_system": "loans",
                    "source_party_key": borrower,
                    "party_key": wrong,
                    "verified": True,
                },
                effective=_at(self.window_start, 0),
                emitted=self.last_xref_emitted + timedelta(hours=1),
                truth=ref,
            )
            e.defect_kinds.append("xref_conflict")
        key = f"LN{n:07d}01"
        schedule = amortization_schedule(principal, rate, tenor, disbursed)
        emi = emi_minor(principal, rate, tenor)
        loan_payload = {
            "loan_key": key,
            "borrower_source_key": borrower,
            "product_code": product,
            "loan_type": loan_type,
            "principal_minor": principal,
            "currency": "INR",
            "rate_bps": rate,
            "tenor_months": tenor,
            "disbursed_on": _iso(disbursed),
            "installment_minor": emi,
            "status": "active",
        }
        first_emit = _at(max(disbursed, self.window_start), 1)
        self.emit(
            "loans",
            "loan",
            f"ln.loan.{key}",
            key,
            loan_payload,
            effective=_at(disbursed),
            emitted=first_emit,
            truth=ref,
        )
        for item in schedule:
            self.emit(
                "loans",
                "loan_schedule_item",
                f"ln.sched.{key}.{item.installment_no:03d}",
                key,
                {
                    "loan_key": key,
                    "installment_no": item.installment_no,
                    "due_date": _iso(item.due_date),
                    "principal_minor": item.principal_minor,
                    "interest_minor": item.interest_minor,
                    "currency": "INR",
                },
                effective=_at(disbursed),
                emitted=first_emit + timedelta(seconds=1),
                truth=ref,
            )
        if loan_type == "personal" and disbursed >= self.window_start:
            savings.flows.append(_Flow(disbursed, principal, "internal", "transfer"))
        carried = 0
        last_paid = 0
        for item in schedule:
            if item.due_date < self.window_start:
                last_paid = item.installment_no
                continue
            if item.due_date >= self.window_end:
                break
            missed = rng.random() < p.p_missed_installment
            if missed and add_months(item.due_date, 1) < self.window_end:
                carried += 1
                paid_on = add_months(item.due_date, 1) + timedelta(days=2)
                fee = p.late_fee_minor
            else:
                paid_on = item.due_date + timedelta(days=int(rng.integers(0, 3)))
                fee = 0
                if paid_on >= self.window_end:
                    continue
            rkey = f"RP{n:07d}01{item.installment_no:03d}"
            self.emit(
                "loans",
                "loan_repayment",
                f"ln.rep.{rkey}",
                rkey,
                {
                    "repayment_key": rkey,
                    "loan_key": key,
                    "installment_no": item.installment_no,
                    "paid_on": _iso(paid_on),
                    "principal_minor": item.principal_minor,
                    "interest_minor": item.interest_minor,
                    "late_fee_minor": fee,
                    "currency": "INR",
                },
                effective=_at(paid_on, 6),
                emitted=_at(paid_on, 18),
                event_type="event",
                truth=ref,
                leaf=True,
            )
            savings.flows.append(
                _Flow(paid_on, -(item.total_minor + fee), "standing_order", "loan_repayment")
            )
            last_paid = max(last_paid, item.installment_no)
        if last_paid == tenor:
            closed_on = schedule[-1].due_date
            self.emit(
                "loans",
                "loan",
                f"ln.loan.{key}",
                key,
                {**loan_payload, "status": "closed"},
                effective=_at(closed_on, 20),
                emitted=_at(closed_on, 21),
                version=2,
                truth=ref,
            )

    def credit_card(self, rng: np.random.Generator, who: _Who, segment: str) -> None:
        n, cif, ref, savings = who.n, who.cif, who.ref, who.savings
        p = self.params
        holder = f"CCH{n:07d}"
        self.xref(rng, "cards", holder, cif, ref)
        key = f"CC{n:07d}01"
        product = "CC-GOLD" if segment != "mass" else "CC-CLASSIC"
        issued = max(
            savings.opened_on, self.window_start - timedelta(days=int(rng.integers(0, 2000)))
        )
        if rng.random() < 0.1:
            issued = self.day_in(rng, self.window_start, add_months(self.window_end, -2))
        self.emit(
            "cards",
            "card",
            f"cc.card.{key}",
            key,
            {
                "card_key": key,
                "cardholder_source_key": holder,
                "product_code": product,
                "card_type": "credit",
                "last4": f"{int(rng.integers(0, 10_000)):04d}",
                "currency": "INR",
                "issued_on": _iso(issued),
                "status": "active",
            },
            effective=_at(issued),
            emitted=_at(max(issued, self.window_start), 2),
            truth=ref,
        )
        limit = {"mass": 50_000_00, "affluent": 3_00_000_00, "private": 10_00_000_00}[segment]
        limit_payload = {
            "card_key": key,
            "limit_minor": limit,
            "currency": "INR",
            "valid_from": _iso(issued),
            "valid_to": None,
        }
        self.emit(
            "cards",
            "card_limit",
            f"cc.limit.{key}.1",
            key,
            limit_payload,
            effective=_at(issued),
            emitted=_at(max(issued, self.window_start), 2, 1),
            truth=ref,
        )
        if rng.random() < 0.15:
            change = add_months(self.window_start, int(rng.integers(1, self.scale.months)))
            if change > issued:
                self.emit(
                    "cards",
                    "card_limit",
                    f"cc.limit.{key}.1",
                    key,
                    {**limit_payload, "valid_to": _iso(change)},
                    effective=_at(change),
                    emitted=_at(change, 8),
                    version=2,
                    truth=ref,
                )
                self.emit(
                    "cards",
                    "card_limit",
                    f"cc.limit.{key}.2",
                    key,
                    {**limit_payload, "limit_minor": limit * 3 // 2, "valid_from": _iso(change)},
                    effective=_at(change),
                    emitted=_at(change, 8, 1),
                    truth=ref,
                )
        closing = 0
        for month in self.months():
            period_end = add_months(month, 1) - timedelta(days=1)
            if period_end < issued or period_end >= self.window_end:
                continue
            spend = sum(
                self.lognormal_minor(rng, p.card_spend_median_minor, p.txn_log_sigma)
                for _ in range(int(rng.poisson(p.card_spend_monthly_count)))
            )
            prev = closing
            if prev > 0:
                paid = (
                    prev
                    if rng.random() < p.p_card_paid_in_full
                    else max(prev // 20, min(prev, 200_00))
                )
                pay_day = month + timedelta(days=int(rng.integers(5, 18)))
                savings.flows.append(_Flow(pay_day, -paid, "internal", "bill_payment"))
            else:
                paid = 0
            closing = prev + spend - paid
            skey = f"ST{n:07d}01{period_end:%Y%m}"
            self.emit(
                "cards",
                "card_statement",
                f"cc.stmt.{skey}",
                skey,
                {
                    "statement_key": skey,
                    "card_key": key,
                    "period_end": _iso(period_end),
                    "spend_minor": spend,
                    "payments_minor": paid,
                    "closing_balance_minor": closing,
                    "minimum_due_minor": min(closing, max(closing // 20, 200_00))
                    if closing > 0
                    else 0,
                    "paid_in_full": paid >= prev,
                    "currency": "INR",
                },
                effective=_at(period_end, 23),
                emitted=_at(period_end + timedelta(days=1), 3),
                event_type="event",
                truth=ref,
                leaf=True,
            )

    def wealth(self, rng: np.random.Generator, who: _Who, income: int) -> None:
        n, cif, ref, savings = who.n, who.cif, who.ref, who.savings
        investor = f"WIN{n:07d}"
        self.xref(rng, "wealth", investor, cif, ref)
        for h in range(1, int(rng.integers(1, 4)) + 1):
            key = f"WH{n:07d}{h:02d}"
            code = str(rng.choice(["MF", "ETF", "EQ", "BD"]))
            instrument = f"SYN-{code}-{int(rng.integers(1, 60)):04d}"
            itype = {"MF": "mutual_fund", "ETF": "etf", "EQ": "equity", "BD": "bond"}[code]
            start = max(
                savings.opened_on, self.window_start - timedelta(days=int(rng.integers(0, 1500)))
            )
            if rng.random() < 0.2:
                start = self.day_in(rng, self.window_start, add_months(self.window_end, -1))
            cost = max(5_000_00, income // 20 // 100 * 100)
            units = (Decimal(cost) / Decimal(int(rng.integers(1_000, 50_000)))).quantize(
                Decimal("0.001")
            )
            payload = {
                "holding_key": key,
                "investor_source_key": investor,
                "instrument_type": itype,
                "instrument_ref": instrument,
                "units": str(units),
                "cost_basis_minor": cost,
                "currency": "INR",
                "valid_from": _iso(start),
                "valid_to": None,
            }
            self.emit(
                "wealth",
                "wealth_holding",
                f"wm.hold.{key}.1",
                key,
                payload,
                effective=_at(start),
                emitted=_at(max(start, self.window_start), 4),
                truth=ref,
            )
            if start >= self.window_start:
                savings.flows.append(_Flow(start, -cost, "internal", "investment"))
            if rng.random() < 0.3:
                change = self.day_in(
                    rng, max(start, self.window_start) + timedelta(days=1), self.window_end
                )
                if change <= start:
                    continue
                if rng.random() < 0.6:  # top-up
                    add_cost = cost // 2 // 100 * 100
                    new_units, new_cost = (
                        units + (units / 2).quantize(Decimal("0.001")),
                        cost + add_cost,
                    )
                    savings.flows.append(_Flow(change, -add_cost, "internal", "investment"))
                else:  # partial redemption at cost (no market prices are simulated)
                    new_units = (units / 2).quantize(Decimal("0.001"))
                    new_cost = cost // 2
                    savings.flows.append(_Flow(change, cost - new_cost, "internal", "investment"))
                self.emit(
                    "wealth",
                    "wealth_holding",
                    f"wm.hold.{key}.1",
                    key,
                    {**payload, "valid_to": _iso(change)},
                    effective=_at(change),
                    emitted=_at(change, 16),
                    version=2,
                    truth=ref,
                )
                self.emit(
                    "wealth",
                    "wealth_holding",
                    f"wm.hold.{key}.2",
                    key,
                    {
                        **payload,
                        "units": str(new_units),
                        "cost_basis_minor": new_cost,
                        "valid_from": _iso(change),
                    },
                    effective=_at(change),
                    emitted=_at(change, 16, 1),
                    truth=ref,
                )

    def insurance(self, rng: np.random.Generator, who: _Who, income: int) -> None:
        n, cif, ref, savings = who.n, who.cif, who.ref, who.savings
        holder = f"INS{n:07d}"
        self.xref(rng, "insurance", holder, cif, ref)
        key = f"PL{n:07d}01"
        life = rng.random() < 0.5
        start = max(
            savings.opened_on, self.window_start - timedelta(days=int(rng.integers(0, 3000)))
        )
        years = 20 if life else 1
        end = add_months(start, 12 * years)
        while not life and end <= self.window_start:  # annual policies renewed up to the window
            start, end = end, add_months(end, 12)
        premium = max(5_000_00, income // (60 if life else 100) // 100 * 100)
        frequency = "annual" if not life else str(rng.choice(["monthly", "annual"]))
        payload = {
            "policy_key": key,
            "policyholder_source_key": holder,
            "policy_type": "life" if life else "health",
            "sum_assured_minor": premium * (40 if life else 20),
            "premium_minor": premium,
            "premium_frequency": frequency,
            "currency": "INR",
            "start_date": _iso(start),
            "end_date": _iso(end),
            "status": "in_force",
        }
        self.emit(
            "insurance",
            "insurance_policy",
            f"in.pol.{key}",
            key,
            payload,
            effective=_at(start),
            emitted=_at(max(start, self.window_start), 5),
            truth=ref,
        )
        step = 1 if frequency == "monthly" else 12
        due = start
        version = 1
        while due < self.window_end:
            if due >= self.window_start and due < end:
                savings.flows.append(_Flow(due, -premium, "standing_order", "insurance_premium"))
            due = add_months(due, step)
            if not life and due == end and end < self.window_end:
                version += 1
                start, end = end, add_months(end, 12)
                payload = {**payload, "start_date": _iso(start), "end_date": _iso(end)}
                self.emit(
                    "insurance",
                    "insurance_policy",
                    f"in.pol.{key}",
                    key,
                    payload,
                    effective=_at(start),
                    emitted=_at(start, 6),
                    version=version,
                    truth=ref,
                )

    def service(self, rng: np.random.Generator, who: _Who, start: date) -> None:
        n, cif, ref = who.n, who.cif, who.ref
        p = self.params
        self.consent(who, start)
        months = [m for m in self.months() if add_months(m, 1) > start]
        for i in range(int(rng.poisson(p.interactions_per_month * len(months)))):
            day = self.day_in(rng, start, self.window_end)
            key = f"IX{n:07d}{i:03d}"
            self.emit(
                "crm",
                "interaction",
                f"crm.ix.{key}",
                key,
                {
                    "interaction_key": key,
                    "party_key": cif,
                    "rm_key": None,
                    "occurred_at": _at(day, int(rng.integers(4, 13))).isoformat(),
                    "channel": str(rng.choice(["branch", "phone", "email", "app", "video"])),
                    "topic": str(
                        rng.choice(["service", "product_enquiry", "review_meeting", "kyc"])
                    ),
                    "outcome": str(
                        rng.choice(["resolved", "follow_up", "no_contact", "interested"])
                    ),
                },
                effective=_at(day, 12),
                emitted=_at(day, 20),
                event_type="event",
                truth=ref,
                leaf=True,
            )
        years = len(months) / 12
        for i in range(int(rng.poisson(p.opportunities_per_year * years))):
            opened = self.day_in(rng, start, self.window_end)
            key = f"OP{n:07d}{i:03d}"
            product = str(rng.choice(["CC-GOLD", "TD-STD", "MF-ADVISORY", "INS-HEALTH", "LN-PERS"]))
            payload: dict[str, Any] = {
                "opportunity_key": key,
                "party_key": cif,
                "rm_key": None,
                "product_code": product,
                "stage": "identified",
                "opened_at": _at(opened).isoformat(),
                "closed_at": None,
            }
            self.emit(
                "crm",
                "crm_opportunity",
                f"crm.op.{key}",
                key,
                payload,
                effective=_at(opened),
                emitted=_at(opened, 11),
                truth=ref,
            )
            closed = opened + timedelta(days=int(rng.integers(10, 60)))
            if closed < self.window_end:
                stage = "won" if rng.random() < p.p_opportunity_won else "lost"
                self.emit(
                    "crm",
                    "crm_opportunity",
                    f"crm.op.{key}",
                    key,
                    {**payload, "stage": stage, "closed_at": _at(closed).isoformat()},
                    effective=_at(closed),
                    emitted=_at(closed, 11),
                    version=2,
                    truth=ref,
                )
        if rng.random() < p.complaints_per_year * years:
            cmp_key = f"CMP{n:07d}"
            self.xref(rng, "complaints", cmp_key, cif, ref)
            opened = self.day_in(rng, start, self.window_end)
            key = f"CM{n:07d}01"
            self.emit(
                "complaints",
                "complaint",
                f"cm.c.{key}",
                key,
                {
                    "complaint_key": key,
                    "complainant_source_key": cmp_key,
                    "opened_at": _at(opened).isoformat(),
                    "category": str(rng.choice(["fees", "service", "card", "loan", "digital"])),
                    "severity": str(rng.choice(["low", "medium", "high"], p=[0.5, 0.4, 0.1])),
                    "channel": str(rng.choice(["branch", "phone", "email", "app"])),
                    "product_code": None,
                },
                effective=_at(opened),
                emitted=_at(opened, 13),
                truth=ref,
            )
            day = opened
            statuses = ["open", "in_progress"]
            if rng.random() < p.p_complaint_escalated:
                statuses.append("escalated")
            statuses.append("rejected" if rng.random() < p.p_complaint_rejected else "resolved")
            for i, status in enumerate(statuses):
                if day >= self.window_end:
                    break
                self.emit(
                    "complaints",
                    "complaint_status",
                    f"cm.s.{key}.{i}",
                    key,
                    {"complaint_key": key, "status": status, "at": _at(day, 12 + i).isoformat()},
                    effective=_at(day, 12 + i),
                    emitted=_at(day, 13 + i),
                    event_type="event",
                    truth=ref,
                    leaf=True,
                )
                day += timedelta(days=int(rng.integers(1, 15)))

    # -------------------------------------------------------------- organizations
    def organization(self, m: int) -> None:
        rng = np.random.default_rng([self.seed, 2, m])
        ref, cif = f"O{m:06d}", f"CIFO{m:06d}"
        since = self.window_start - timedelta(days=int(rng.integers(30, 5000)))
        self.emit(
            "registry",
            "party",
            f"rg.party.{cif}",
            cif,
            {
                "party_key": cif,
                "party_kind": "organization",
                "display_name": f"{self.named(2, m).company()} (synthetic)",
                "synthetic": True,
                "customer_since": _iso(since),
                "segment": "sme" if rng.random() < 0.8 else "corporate",
                "status": "active",
                "registration_number": f"SYN-REG-{m:06d}",
            },
            effective=_at(since),
            truth=ref,
        )
        self.assign_rm(rng, cif, ref, max(since, self.window_start))
        retail = self.scale.retail
        owners = sorted({int(x) for x in rng.integers(1, retail + 1, size=int(rng.integers(1, 4)))})
        shares = [10_000 // len(owners)] * len(owners)
        shares[0] += 10_000 - sum(shares)
        for i, (owner, share) in enumerate(zip(owners, shares, strict=True)):
            for relation, bps in (("OWNS", share), ("DIRECTOR_OF", None)):
                if relation == "DIRECTOR_OF" and i > 0:
                    continue
                akey = f"OA{m:06d}{relation[:2]}{i}"
                self.emit(
                    "registry",
                    "ownership_assertion",
                    f"rg.oa.{akey}",
                    akey,
                    {
                        "assertion_key": akey,
                        "subject_party_key": f"CIF{owner:07d}",
                        "object_party_key": cif,
                        "relation": relation,
                        "share_bps": bps,
                        "verification_status": "verified" if rng.random() < 0.9 else "declared",
                        "valid_from": _iso(since),
                        "valid_to": None,
                    },
                    effective=_at(since),
                    truth=f"P{owner:06d}",
                )
        for e in range(int(rng.integers(0, 4))):
            emp = int(rng.integers(1, retail + 1))
            akey = f"OA{m:06d}EM{e}"
            self.emit(
                "registry",
                "ownership_assertion",
                f"rg.oa.{akey}",
                akey,
                {
                    "assertion_key": akey,
                    "subject_party_key": f"CIF{emp:07d}",
                    "object_party_key": cif,
                    "relation": "EMPLOYED_BY",
                    "share_bps": None,
                    "verification_status": "declared",
                    "valid_from": _iso(since),
                    "valid_to": None,
                },
                effective=_at(since),
                truth=f"P{emp:06d}",
            )
        acct = self.open_account(
            ref,
            f"CAO{m:06d}01",
            "CA-BIZ",
            "current_account",
            currency="INR",
            opened_on=since,
            opening=int(rng.integers(5, 200)) * 1_00_000_00,
        )
        self.hold(acct, cif, ref, "primary", since)
        self.hold(acct, f"CIF{owners[0]:07d}", f"P{owners[0]:06d}", "authorized_signatory", since)
        for month in self.months():
            nxt = add_months(month, 1)
            for _ in range(int(rng.poisson(10))):
                amt = self.lognormal_minor(rng, 1_50_000_00, 1.0)
                acct.flows.append(_Flow(self.day_in(rng, month, nxt), amt, "neft", "transfer"))
            for _ in range(int(rng.poisson(8))):
                amt = self.lognormal_minor(rng, 1_20_000_00, 1.0)
                acct.flows.append(
                    _Flow(self.day_in(rng, month, nxt), -amt, "neft", "transfer", mandatory=False)
                )

    # -------------------------------------------------------------- core banking ledger
    def post_ledgers(self) -> None:
        """Emit accounts, transactions and month-end balance snapshots. Discretionary debits
        are skipped when they would overdraw; mandatory flows always post."""
        for acct in self.accounts:
            opened_on = acct.opened_on
            payload = {
                "account_key": acct.key,
                "product_code": acct.product,
                "account_type": acct.account_type,
                "currency": acct.currency,
                "opened_on": _iso(opened_on),
                "closed_on": None,
                "status": "active",
                "opening_balance_minor": acct.opening_balance,
            }
            self.emit(
                "core_banking",
                "account",
                f"cb.acct.{acct.key}",
                acct.key,
                payload,
                effective=_at(opened_on),
                emitted=_at(max(opened_on, self.window_start), 0, 5),
                truth=acct.owner_ref,
            )
            balance = acct.opening_balance
            flows = sorted(acct.flows, key=lambda f: (f.day, -f.amount, f.category))
            month_ends = [add_months(m, 1) - timedelta(days=1) for m in self.months()]
            mi = 0
            seq = 0
            for flow in [*flows, None]:
                day = flow.day if flow else self.window_end
                while mi < len(month_ends) and month_ends[mi] < day:
                    if month_ends[mi] >= opened_on:
                        self.snapshot(acct, month_ends[mi], balance)
                    mi += 1
                if flow is None:
                    break
                if not flow.mandatory and balance + flow.amount < 0:
                    continue
                if flow.day < opened_on or flow.day >= self.window_end:
                    continue
                seq += 1
                balance += flow.amount
                tkey = f"T{acct.key}{seq:05d}"
                self.emit(
                    "core_banking",
                    "transaction",
                    f"cb.txn.{tkey}",
                    tkey,
                    {
                        "txn_key": tkey,
                        "account_key": acct.key,
                        "posted_at": _at(flow.day, 6 + seq % 12, seq % 60).isoformat(),
                        "value_date": _iso(flow.day),
                        "amount_minor": flow.amount,
                        "currency": acct.currency,
                        "channel": flow.channel,
                        "category": flow.category,
                        "reverses_txn_key": None,
                    },
                    effective=_at(flow.day, 6 + seq % 12, seq % 60),
                    emitted=_at(flow.day, 22),
                    event_type="event",
                    truth=acct.owner_ref,
                    leaf=True,
                )
            if acct.closed_on is not None:
                self.emit(
                    "core_banking",
                    "account",
                    f"cb.acct.{acct.key}",
                    acct.key,
                    {**payload, "status": "closed", "closed_on": _iso(acct.closed_on)},
                    effective=_at(acct.closed_on, 23),
                    emitted=_at(acct.closed_on, 23, 30),
                    version=2,
                    truth=acct.owner_ref,
                )

    def snapshot(self, acct: _Account, as_of: date, balance: int) -> None:
        key = f"BS{acct.key}{as_of:%Y%m%d}"
        self.emit(
            "core_banking",
            "balance_snapshot",
            f"cb.bal.{key}",
            acct.key,
            {
                "account_key": acct.key,
                "as_of": _iso(as_of),
                "ledger_balance_minor": balance,
                "currency": acct.currency,
            },
            effective=_at(as_of, 23, 59),
            emitted=_at(as_of + timedelta(days=1), 1),
            event_type="event",
            truth=acct.owner_ref,
            leaf=True,
        )

    # -------------------------------------------------------------- defects
    def inject_defects(self) -> None:
        rng = np.random.default_rng([self.seed, 9])
        rates = self.params.defect_rates
        extra: list[Emission] = []
        for e in self.out:
            if e.event_type != "event" or not e.leaf:
                continue
            is_txn = e.entity_type == "transaction"
            roll = rng.random()
            # One payload-breaking defect per record, never on top of an earlier one, so each
            # injected defect has exactly one observable cause.
            clean = not e.defect_kinds
            if roll < rates["late_arrival"]:
                e.source_emitted_at = e.effective_at + timedelta(days=int(rng.integers(10, 40)))
                e.defect_kinds.append("late_arrival")
            elif clean and is_txn and roll < rates["late_arrival"] + rates["orphan_reference"]:
                e.payload = {**e.payload, "account_key": "SB9999999NA"}
                e.defect_kinds.append("orphan_reference")
            elif (
                clean
                and is_txn
                and roll
                < sum(rates[k] for k in ("late_arrival", "orphan_reference", "unknown_currency"))
            ):
                e.payload = {**e.payload, "currency": "ZZZ"}
                e.defect_kinds.append("unknown_currency")
            elif clean and roll < sum(
                rates[k]
                for k in ("late_arrival", "orphan_reference", "unknown_currency", "missing_field")
            ):
                first = next(iter(e.payload))
                e.payload = {k: v for k, v in e.payload.items() if k != first}
                e.defect_kinds.append("missing_field")
            if rng.random() < rates["duplicate_delivery"]:
                dup = Emission(**{**e.__dict__, "defect_kinds": list(e.defect_kinds)})
                dup.source_emitted_at = e.source_emitted_at + timedelta(
                    hours=int(rng.integers(1, 48))
                )
                e.defect_kinds.append("duplicate_delivery")
                dup.defect_kinds = list(e.defect_kinds)
                extra.append(dup)
            elif is_txn and not e.defect_kinds and rng.random() < rates["conflicting_duplicate"]:
                dup = Emission(**{**e.__dict__, "defect_kinds": []})
                dup.payload = {**e.payload, "amount_minor": e.payload["amount_minor"] * 2}
                dup.source_emitted_at = e.source_emitted_at + timedelta(hours=3)
                e.defect_kinds.append("conflicting_duplicate")
                dup.defect_kinds = list(e.defect_kinds)
                extra.append(dup)
        self.out.extend(extra)

    def mark_dependents(self) -> None:
        """Records that cannot load because their identity link is unverified are marked, and so
        are their children (handbook §4: never link without a trusted ID or verified xref)."""
        unverified = {
            (e.payload["source_system"], e.payload["source_party_key"])
            for e in self.out
            if e.entity_type == "cross_reference" and "unverified_xref" in e.defect_kinds
        }
        partial = {
            (e.source_system, e.payload["source_party_key"])
            for e in self.out
            if e.entity_type == "source_customer" and "partial_identity" in e.defect_kinds
        }
        link_field = {
            "loan": "borrower_source_key",
            "card": "cardholder_source_key",
            "wealth_holding": "investor_source_key",
            "insurance_policy": "policyholder_source_key",
            "complaint": "complainant_source_key",
        }
        blocked_parents: set[tuple[str, str]] = set()
        for e in self.out:
            fld = link_field.get(e.entity_type)
            if fld and (e.source_system, e.payload.get(fld)) in unverified:
                e.defect_kinds.append("unverified_xref")
                blocked_parents.add((e.source_system, e.entity_key))
            elif fld and (e.source_system, e.payload.get(fld)) in partial:
                e.defect_kinds.append("partial_identity")
                blocked_parents.add((e.source_system, e.entity_key))
        child_parent = {
            "loan_schedule_item",
            "loan_repayment",
            "card_limit",
            "card_statement",
            "complaint_status",
        }
        for e in self.out:
            if e.entity_type in child_parent:
                parent = (
                    e.payload.get("loan_key")
                    or e.payload.get("card_key")
                    or e.payload.get("complaint_key")
                )
                if (e.source_system, parent) in blocked_parents:
                    e.defect_kinds.append("parent_not_loaded")

    def finish(self) -> list[Emission]:
        self.out.sort(
            key=lambda e: (
                e.source_emitted_at,
                e.source_system,
                e.source_record_id,
                e.source_version,
            )
        )
        counters: dict[str, int] = defaultdict(int)
        for e in self.out:
            counters[e.source_system] += 1
            e.source_sequence = counters[e.source_system]
        return self.out


def simulate(
    seed: int = 42,
    scale: str | Scale = "tiny",
    *,
    window_end: date = DEFAULT_WINDOW_END,
    params: SimParams | None = None,
) -> SimulationResult:
    sc = SCALES[scale] if isinstance(scale, str) else scale
    prm = params or load_params()
    b = _Builder(prm, seed, sc, window_end)
    assigned = sum(1 for _ in range(sc.retail)) * (1 - prm.segment_weights["mass"]) + sc.corporate
    b.relationship_managers(int(assigned))
    for n in range(1, sc.retail + 1):
        b.person(n, sc.retail)
    for m in range(1, sc.corporate + 1):
        b.organization(m)
    b.post_ledgers()
    b.mark_dependents()
    b.inject_defects()
    return SimulationResult(seed, sc, b.window_start, window_end, b.finish(), prm)
