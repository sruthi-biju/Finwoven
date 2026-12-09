"""Readiness and suitability gates (Phase 5A, WEALTH-01, handbook §18.4).

Pure functions over loaded inputs; no database, no clock (the evaluation date is an argument).
Separate axes are kept apart: risk willingness (questionnaire), risk capacity (verified
finances), knowledge and experience (per product family), liquidity need (goal dates) and the
horizon of each goal. No composite score bypasses a hard gate.

Inputs are an allowlist: consent, financial facts, goals, questionnaire answers, a financial
stress signal from core, and the approved policy. There is no parameter through which gender,
age, birth date, education, occupation, name, segment or social data could arrive.

Outcomes per product family: READY, REVIEW_REQUIRED (something is missing, stale, disputed or
unconfirmed: the system abstains) or NOT_READY (a gate fails), always with reason codes. These
are discussion gates for a relationship manager, not advice; an adviser decides later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Literal

Status = Literal["READY", "REVIEW_REQUIRED", "NOT_READY"]
Band = Literal["low", "moderate", "high"]
Horizon = Literal["past_due", "immediate", "short", "medium", "long", "extended"]

FAMILIES: tuple[str, ...] = (
    "deposits",
    "debt_funds",
    "hybrid_funds",
    "equity_funds",
    "etfs",
    "direct_equity",
    "ipo",
    "pre_ipo",
)
BAND_RANK: dict[str, int] = {"low": 1, "moderate": 2, "high": 3}
REQUIRED_FACTS: tuple[str, ...] = (
    "essential_expenses_monthly",
    "emergency_reserve",
    "debt_service_monthly",
    "net_income_monthly",
    "investable_surplus",
)
MONEY_FACTS = frozenset(REQUIRED_FACTS)


@dataclass(frozen=True)
class Fact:
    fact_type: str
    verification_status: str
    valid_from: date
    amount_minor: int | None = None
    currency: str | None = None
    count_value: int | None = None
    flag_value: bool | None = None
    version_id: int | None = None


@dataclass(frozen=True)
class Goal:
    goal_key: str
    kind: str
    label: str
    target_amount_minor: int
    currency: str
    target_date: date
    priority: int
    status: str
    version_id: int | None = None


@dataclass(frozen=True)
class Consent:
    status: str
    valid_from: date
    expires_on: date | None


@dataclass(frozen=True)
class Questionnaire:
    """A response and the definition of the questionnaire version it answers."""

    definition: dict[str, Any]
    status: str  # illustrative | approved | retired
    answers: dict[str, str]
    customer_confirmed: bool
    review_due: date
    version_id: int | None = None
    questionnaire_id: int | None = None


@dataclass(frozen=True)
class FamilyRule:
    min_risk: Band
    min_knowledge: int
    illiquid: bool
    research_only: bool


@dataclass(frozen=True)
class Policy:
    reserve_months_min: Decimal
    debt_service_max_bps: int
    fact_max_age_days: int
    capacity_high_reserve_months: Decimal
    capacity_high_debt_service_max_bps: int
    loss_budget_share_bps: dict[str, int]  # capacity band -> share of investable surplus
    families: dict[str, FamilyRule]
    policy_id: int | None = None
    version: int | None = None
    approval_basis: str | None = None

    @classmethod
    def from_thresholds(cls, t: dict[str, Any], **meta: Any) -> Policy:
        return cls(
            reserve_months_min=Decimal(str(t["reserve_months_min"])),
            debt_service_max_bps=int(t["debt_service_max_bps"]),
            fact_max_age_days=int(t["fact_max_age_days"]),
            capacity_high_reserve_months=Decimal(str(t["capacity_high_reserve_months"])),
            capacity_high_debt_service_max_bps=int(t["capacity_high_debt_service_max_bps"]),
            loss_budget_share_bps={k: int(v) for k, v in t["loss_budget_share_bps"].items()},
            families={
                name: FamilyRule(
                    min_risk=rule["min_risk"],
                    min_knowledge=int(rule["min_knowledge"]),
                    illiquid=bool(rule["illiquid"]),
                    research_only=bool(rule["research_only"]),
                )
                for name, rule in t["families"].items()
            },
            **meta,
        )


# Illustrative, uncalibrated policy v1 (plan choice P2). Compliance approves real versions.
SEED_POLICY: dict[str, Any] = {
    "reserve_months_min": "6",
    "debt_service_max_bps": 4000,
    "fact_max_age_days": 365,
    "capacity_high_reserve_months": "12",
    "capacity_high_debt_service_max_bps": 2000,
    "loss_budget_share_bps": {"low": 500, "moderate": 1500, "high": 3000},
    "families": {
        "deposits": {
            "min_risk": "low",
            "min_knowledge": 0,
            "illiquid": False,
            "research_only": False,
        },
        "debt_funds": {
            "min_risk": "low",
            "min_knowledge": 1,
            "illiquid": False,
            "research_only": False,
        },
        "hybrid_funds": {
            "min_risk": "moderate",
            "min_knowledge": 1,
            "illiquid": False,
            "research_only": False,
        },
        "equity_funds": {
            "min_risk": "moderate",
            "min_knowledge": 1,
            "illiquid": False,
            "research_only": False,
        },
        "etfs": {
            "min_risk": "moderate",
            "min_knowledge": 1,
            "illiquid": False,
            "research_only": False,
        },
        "direct_equity": {
            "min_risk": "high",
            "min_knowledge": 2,
            "illiquid": False,
            "research_only": False,
        },
        "ipo": {"min_risk": "high", "min_knowledge": 2, "illiquid": False, "research_only": False},
        "pre_ipo": {
            "min_risk": "high",
            "min_knowledge": 2,
            "illiquid": True,
            "research_only": True,
        },
    },
}


@dataclass
class FamilyResult:
    status: Status
    reasons: list[str] = field(default_factory=list)


@dataclass
class Assessment:
    as_of: date
    overall: Status
    willingness: dict[str, Any]
    capacity: dict[str, Any]
    knowledge: dict[str, int | None]
    liquidity: dict[str, Any]
    goals: list[dict[str, Any]]
    families: dict[str, FamilyResult]
    unknowns: list[str]
    notes: list[str]


def add_months(d: date, months: int) -> date:
    """Calendar month arithmetic, clamping the day (31 Jan + 1 month = 28/29 Feb)."""
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    raise ValueError("unreachable")


def horizon(as_of: date, target: date) -> Horizon:
    """Half-open bands from the goal date (never from age): immediate < 6 months; short 6 months
    to < 3 years; medium 3 to < 10 years; long 10 through 25 years; extended beyond 25 years."""
    if target < as_of:
        return "past_due"
    if target < add_months(as_of, 6):
        return "immediate"
    if target < add_months(as_of, 36):
        return "short"
    if target < add_months(as_of, 120):
        return "medium"
    if target <= add_months(as_of, 300):
        return "long"
    return "extended"


def willingness(q: Questionnaire) -> dict[str, Any]:
    """Band from the balanced loss scenarios. Unvalidated while the questionnaire is not an
    approved version (handbook §18.4: responses are not validated risk categories)."""
    scoring = q.definition["willingness"]
    total = 0
    for qid in scoring["questions"]:
        options = q.definition["questions"][qid]["options"]
        total += int(options[q.answers[qid]]["score"])
    band: str = "low"
    for name in ("moderate", "high"):
        if total >= int(scoring["bands"][name]):
            band = name
    return {"band": band, "score": total, "validated": q.status == "approved"}


def knowledge(q: Questionnaire | None) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for family in FAMILIES:
        qid = f"knowledge_{family}"
        if q is None or qid not in q.answers:
            out[family] = None
            continue
        options = q.definition["questions"][qid]["options"]
        out[family] = int(options[q.answers[qid]]["score"])
    return out


def _ratio(n: int, d: int) -> Decimal:
    return (Decimal(n) / Decimal(d)).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


def _bps(n: int, d: int) -> int:
    return int((Decimal(n) * 10000 / Decimal(d)).to_integral_value(rounding=ROUND_HALF_EVEN))


@dataclass
class _State:
    """Reasons collected while gates run: `review` abstains for every family, `block` fails
    every investment family (deposits only for legal eligibility)."""

    review: list[str] = field(default_factory=list)
    block: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _consent_and_legal(
    st: _State, as_of: date, consent: Consent | None, facts: dict[str, Fact]
) -> None:
    if consent is None:
        st.review.append("consent_missing")
    elif consent.status != "granted":
        st.review.append("consent_withdrawn")
    elif consent.expires_on is not None and consent.expires_on <= as_of:
        st.review.append("consent_expired")
    legal = facts.get("legal_age_verified")
    if legal is None:
        st.review.append("legal_age_unverified")
        st.unknowns.append("legal_age_verified")
    elif legal.flag_value is False:
        st.block.append("legal_eligibility_failed")
        st.notes.append("Not legally eligible for investment products.")


def _money_facts(
    st: _State, as_of: date, policy: Policy, facts: dict[str, Fact]
) -> tuple[dict[str, int], str | None]:
    oldest = as_of - timedelta(days=policy.fact_max_age_days)
    money: dict[str, int] = {}
    currencies: set[str] = set()
    for name in REQUIRED_FACTS:
        fact = facts.get(name)
        if fact is None or fact.amount_minor is None or fact.currency is None:
            st.review.append(f"missing_{name}")
            st.unknowns.append(name)
            continue
        if fact.verification_status == "disputed":
            st.review.append(f"disputed_{name}")
        elif fact.verification_status != "verified":
            st.review.append(f"unverified_{name}")
        if fact.valid_from < oldest:
            st.review.append(f"stale_{name}")
        money[name] = fact.amount_minor
        currencies.add(fact.currency)
    if len(currencies) > 1:
        st.review.append("mixed_currencies")
        st.notes.append("Financial facts are in more than one currency; no FX is applied.")
    ext = facts.get("external_holdings_known")
    if ext is None or ext.flag_value is not True:
        st.unknowns.append("external_holdings")
        st.notes.append("Holdings outside this bank are unknown; exposure may be understated.")
    return money, (next(iter(currencies)) if len(currencies) == 1 else None)


def _capacity(
    st: _State,
    policy: Policy,
    money: dict[str, int],
    currency: str | None,
    financial_stress: bool | None,
) -> dict[str, Any]:
    capacity: dict[str, Any] = {"band": None, "currency": currency}
    expenses = money.get("essential_expenses_monthly")
    reserve = money.get("emergency_reserve")
    debt = money.get("debt_service_monthly")
    income = money.get("net_income_monthly")
    surplus = money.get("investable_surplus")
    months: Decimal | None = None
    if expenses is not None and reserve is not None and expenses > 0:
        months = _ratio(reserve, expenses)
        capacity["reserve_months"] = str(months)
        if months < policy.reserve_months_min:
            st.block.append("reserve_shortfall")
            need = int(policy.reserve_months_min * expenses)
            capacity["reserve_shortfall_minor"] = max(need - reserve, 0)
    dsr: int | None = None
    if debt is not None and income is not None:
        if income > 0:
            dsr = _bps(debt, income)
            capacity["debt_service_bps"] = dsr
            if dsr > policy.debt_service_max_bps:
                st.block.append("debt_service_high")
        else:
            st.block.append("no_income")
    if surplus == 0:
        st.block.append("no_investable_surplus")
    if financial_stress:
        st.block.append("financial_stress")
        st.notes.append("Recent repayment stress: service and planning come first.")
    elif financial_stress is None:
        st.unknowns.append("financial_stress")

    band: str | None = None
    if st.block:
        band = "low"
    elif len(money) == len(REQUIRED_FACTS) and months is not None and dsr is not None:
        high = (
            months >= policy.capacity_high_reserve_months
            and dsr <= policy.capacity_high_debt_service_max_bps
        )
        band = "high" if high else "moderate"
    capacity["band"] = band
    if band is not None and surplus is not None:
        capacity["loss_budget_minor"] = surplus * policy.loss_budget_share_bps[band] // 10000
    return capacity


def _willingness(st: _State, as_of: date, q: Questionnaire | None) -> dict[str, Any]:
    will: dict[str, Any] = {"band": None, "validated": False}
    if q is None:
        st.review.append("questionnaire_missing")
        st.unknowns.append("questionnaire")
        return will
    if not q.customer_confirmed:
        st.review.append("questionnaire_unconfirmed")
    if q.review_due <= as_of:
        st.review.append("questionnaire_review_due")
    try:
        will = willingness(q)
    except KeyError:
        st.review.append("questionnaire_incomplete")
    if not will.get("validated"):
        st.notes.append("Willingness comes from an illustrative, unvalidated questionnaire.")
    return will


def _goals(st: _State, as_of: date, goals: list[Goal]) -> tuple[list[dict[str, Any]], bool]:
    rows: list[dict[str, Any]] = []
    immediate = False
    for g in sorted(goals, key=lambda g: (g.target_date, g.priority)):
        if g.status != "active":
            continue
        band = horizon(as_of, g.target_date)
        immediate = immediate or band in ("immediate", "past_due")
        rows.append(
            {
                "goal_key": g.goal_key,
                "kind": g.kind,
                "label": g.label,
                "target_amount_minor": g.target_amount_minor,
                "currency": g.currency,
                "target_date": g.target_date.isoformat(),
                "priority": g.priority,
                "horizon": band,
            }
        )
    if not rows:
        st.unknowns.append("goals")
    return rows, immediate


def _family(
    st: _State,
    name: str,
    rule: FamilyRule,
    *,
    effective: str | None,
    cap_band: str | None,
    level: int | None,
    immediate: bool,
    answered: bool,
) -> FamilyResult:
    not_ready: list[str] = []
    if name != "deposits":
        not_ready.extend(st.block)
    elif "legal_eligibility_failed" in st.block:
        not_ready.append("legal_eligibility_failed")
    if rule.research_only:
        not_ready.append("research_only")
    if rule.illiquid and immediate:
        not_ready.append("liquidity_need")
    if effective is not None and BAND_RANK[rule.min_risk] > BAND_RANK[effective]:
        below_cap = cap_band is not None and BAND_RANK[rule.min_risk] > BAND_RANK[cap_band]
        not_ready.append(
            "capacity_below_requirement" if below_cap else "willingness_below_requirement"
        )
    if level is not None and level < rule.min_knowledge:
        not_ready.append("knowledge_gap")
    reasons = list(dict.fromkeys(st.review + not_ready))
    if level is None and rule.min_knowledge > 0 and answered:
        reasons.append("knowledge_unknown")
    if not_ready:
        return FamilyResult("NOT_READY", reasons)
    if reasons:
        return FamilyResult("REVIEW_REQUIRED", reasons)
    return FamilyResult("READY", [])


def assess(
    *,
    as_of: date,
    policy: Policy | None,
    consent: Consent | None,
    facts: dict[str, Fact],
    goals: list[Goal],
    questionnaire: Questionnaire | None,
    financial_stress: bool | None,
) -> Assessment:
    if policy is None:
        missing = {f: FamilyResult("REVIEW_REQUIRED", ["policy_missing"]) for f in FAMILIES}
        return Assessment(
            as_of,
            "REVIEW_REQUIRED",
            {},
            {},
            {},
            {},
            [],
            missing,
            ["policy"],
            ["No approved suitability policy."],
        )
    st = _State()
    _consent_and_legal(st, as_of, consent, facts)
    money, currency = _money_facts(st, as_of, policy, facts)
    capacity = _capacity(st, policy, money, currency, financial_stress)
    will = _willingness(st, as_of, questionnaire)
    know = knowledge(questionnaire)
    cap_band = capacity["band"]
    effective: str | None = None
    if will.get("band") and cap_band:
        effective = min(will["band"], cap_band, key=lambda b: BAND_RANK[b])
    below = bool(effective and BAND_RANK[cap_band] < BAND_RANK[will["band"]])
    if below:
        st.notes.append("Risk capacity is lower than stated willingness; capacity applies.")
    will["effective_band"] = effective
    will["capacity_below_willingness"] = below
    goal_rows, immediate = _goals(st, as_of, goals)

    results = {
        name: _family(
            st,
            name,
            policy.families[name],
            effective=effective,
            cap_band=cap_band,
            level=know.get(name),
            immediate=immediate,
            answered=questionnaire is not None,
        )
        for name in FAMILIES
    }
    statuses = {r.status for r in results.values()}
    # READY when at least one family is ready (deposits usually are); otherwise abstain if
    # anything is missing, else not ready.
    overall: Status = (
        "READY" if "READY" in statuses else "REVIEW_REQUIRED" if st.review else "NOT_READY"
    )
    return Assessment(
        as_of=as_of,
        overall=overall,
        willingness=will,
        capacity=capacity,
        knowledge=know,
        liquidity={"immediate_need": immediate},
        goals=goal_rows,
        families=results,
        unknowns=list(dict.fromkeys(st.unknowns)),
        notes=list(dict.fromkeys(st.notes)),
    )
