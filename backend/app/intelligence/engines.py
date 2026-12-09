"""Core intelligence engines (Phase 3 S3-S6, handbook §8). Pure, deterministic functions of a
FeatureSet (app.intelligence.features) and the approved rules (app.intelligence.rules).

- Opportunity (CORE-06): product-family candidates with the reasons that triggered them and an
  eligibility status. Blocks: no or withdrawn consent, a serious unresolved complaint (service
  first), financial stress for credit products. Already-held families are not candidates.
- Churn attention (CORE-07): a tier (none, watch, attention, unknown) from the signals that fired,
  with the inputs that were unknown and possible alternative explanations. A flag for a person to
  look at, never a probability or a diagnosis.
- Needs (CORE-08): explicit (the customer said so: CRM opportunity, interested enquiry) and
  inferred (derived from verified facts) kept apart, plus needs that cannot be assessed.
- Next best action: service actions first, sales only when eligible, "no action" always present.

Nothing here contacts anyone, sells anything or changes a fact. No LLM. Thresholds come from the
rule set version recorded with every output.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any, Literal

from app.intelligence.features import Feature, FeatureSet, jsonable
from app.intelligence.rules import (
    ChurnRules,
    NeedsRules,
    NextBestActionRules,
    OpportunityRules,
)


@dataclass(frozen=True)
class Reason:
    code: str
    text: str
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class Candidate:
    family: str
    eligibility: Literal["eligible", "blocked"]
    reasons: tuple[Reason, ...]
    blocks: tuple[Reason, ...] = ()


@dataclass(frozen=True)
class OpportunityResult:
    candidates: tuple[Candidate, ...]
    excluded: tuple[Reason, ...]  # families with a signal that were not candidates, and why


@dataclass(frozen=True)
class ChurnResult:
    tier: Literal["none", "watch", "attention", "unknown"]
    signals: tuple[Reason, ...]
    unknowns: tuple[Reason, ...]
    alternatives: tuple[Reason, ...]
    note: str = "Attention flag for review, not a probability or a diagnosis."


@dataclass(frozen=True)
class Need:
    kind: Literal["explicit", "inferred", "unknown"]
    topic: str
    family: str | None
    reason: Reason


@dataclass(frozen=True)
class Action:
    kind: str
    purpose: Literal["service", "sales", "none"]
    title: str
    reasons: tuple[Reason, ...]
    channels: tuple[str, ...] = ()


@dataclass(frozen=True)
class ActionResult:
    actions: tuple[Action, ...]
    excluded: tuple[Reason, ...] = field(default_factory=tuple)


def to_json(result: Any) -> Any:
    return jsonable(asdict(result))


def _ref(f: Feature) -> tuple[str, ...]:
    return f.sources


def _serious(fs: FeatureSet) -> list[dict[str, Any]]:
    return [c for c in fs["complaints"].value or [] if c["serious"]]


# --------------------------------------------------------------------------- opportunity
def opportunity(fs: FeatureSet, rules: OpportunityRules) -> OpportunityResult:
    held: frozenset[str] = fs["held_families"].value or frozenset()
    signals: dict[str, list[Reason]] = {}

    def add(family: str, reason: Reason) -> None:
        signals.setdefault(family, []).append(reason)

    interest = fs["crm_interest"].value or {}
    for opp in interest.get("open_opportunities", []):
        add(
            opp["family"],
            Reason(
                "explicit_interest",
                f"Open CRM opportunity for {opp['product_code']}",
                (f"crm_opportunity:{opp['opportunity']}",),
            ),
        )
    maturing = fs["maturing_deposits"]
    if maturing.value:
        reason = Reason(
            "deposit_maturing",
            f"{len(maturing.value)} term deposit(s) mature within "
            f"{rules.maturity_window_days} days",
            _ref(maturing),
        )
        add("term_deposit", reason)  # renewal is a discussion even if a deposit is held

    excluded: list[Reason] = []
    blocks_all = _sales_blocks(fs, rules)
    stressed = bool(fs["missed_repayments"].value)
    candidates = []
    for family in sorted(signals):
        reasons = tuple(signals[family])
        if family in held and family != "term_deposit":
            excluded.append(
                Reason("already_held", f"{family} already held", _ref(fs["held_families"]))
            )
            continue
        blocks = list(blocks_all)
        if stressed and family in rules.credit_families:
            blocks.append(
                Reason(
                    "financial_stress",
                    "Missed loan repayment(s): credit is not suggested",
                    _ref(fs["missed_repayments"]),
                )
            )
        candidates.append(
            Candidate(family, "blocked" if blocks else "eligible", reasons, tuple(blocks))
        )
    return OpportunityResult(tuple(candidates), tuple(excluded))


def _sales_blocks(fs: FeatureSet, rules: OpportunityRules) -> list[Reason]:
    blocks = []
    consent = fs["marketing_consent"]
    if not consent.known:
        blocks.append(Reason("consent_unknown", "No marketing consent on record", ()))
    elif consent.value["do_not_contact"]:
        blocks.append(
            Reason("do_not_contact", "Customer asked not to be contacted", consent.sources)
        )
    elif not consent.value["permitted_channels"]:
        blocks.append(Reason("no_permitted_channel", "No channel with consent", consent.sources))
    serious = _serious(fs)
    if rules.defer_sales_on_serious_complaint and serious:
        blocks.append(
            Reason(
                "serious_complaint",
                "Serious unresolved complaint: service first",
                tuple(f"complaint:{c['complaint']}" for c in serious),
            )
        )
    return blocks


# --------------------------------------------------------------------------- churn attention
def churn(fs: FeatureSet, rules: ChurnRules) -> ChurnResult:  # noqa: PLR0912 - one branch per signal
    signals: list[Reason] = []
    unknowns: list[Reason] = []
    activity, balances = fs["activity"], fs["balances"]

    if activity.known:
        recent, prior = activity.value["recent"], activity.value["prior"]
        if Decimal(recent) < Decimal(prior) * rules.activity_drop_ratio:
            signals.append(
                Reason(
                    "activity_decline",
                    f"{recent} transactions in the last {rules.window_days} days vs {prior} "
                    "in the previous period",
                    activity.sources,
                )
            )
    else:
        unknowns.append(Reason(f"activity_{activity.status}", activity.note or "", ()))

    if balances.known:
        for currency, b in sorted(balances.value.items()):
            if b["start_minor"] > 0 and Decimal(b["end_minor"]) < (
                Decimal(b["start_minor"]) * rules.balance_drop_ratio
            ):
                signals.append(
                    Reason(
                        "balance_outflow",
                        f"{currency} balances fell from {b['start_minor']} to {b['end_minor']} "
                        "(minor units)",
                        balances.sources,
                    )
                )
    else:
        unknowns.append(Reason(f"balances_{balances.status}", balances.note or "", ()))

    closed = fs["closed_accounts"]
    if closed.value:
        signals.append(
            Reason("product_closure", f"{len(closed.value)} account(s) closed", closed.sources)
        )
    complaints = fs["complaints"]
    serious = _serious(fs)
    if serious:
        signals.append(
            Reason(
                "serious_complaint",
                f"{len(serious)} serious unresolved complaint(s)",
                tuple(f"complaint:{c['complaint']}" for c in serious),
            )
        )
    elif len(complaints.value or []) >= rules.repeated_complaints:
        signals.append(
            Reason(
                "repeated_complaints",
                f"{len(complaints.value)} complaints in the last "
                f"{rules.complaint_lookback_days} days",
                complaints.sources,
            )
        )

    n = len(signals)
    if n >= rules.attention_signals:
        tier: Literal["none", "watch", "attention", "unknown"] = "attention"
    elif n >= rules.watch_signals:
        tier = "watch"
    elif unknowns:
        tier = "unknown"
    else:
        tier = "none"
    return ChurnResult(tier, tuple(signals), tuple(unknowns), tuple(_alternatives(fs, signals)))


def _alternatives(fs: FeatureSet, signals: list[Reason]) -> list[Reason]:
    codes = {s.code for s in signals}
    alt: list[Reason] = []
    held = fs["held_families"].value or frozenset()
    if codes & {"activity_decline", "balance_outflow"} and fs["salary_change"].value:
        alt.append(
            Reason(
                "income_change",
                "A verified salary change may explain lower activity or balances",
                fs["salary_change"].sources,
            )
        )
    if "balance_outflow" in codes and held & {"term_deposit", "wealth"}:
        alt.append(
            Reason(
                "moved_within_bank",
                "Funds may have moved to a term deposit or investment held with the bank",
                fs["held_families"].sources,
            )
        )
    if "product_closure" in codes:
        closed_types = {c["type"] for c in fs["closed_accounts"].value}
        if closed_types & held:
            alt.append(
                Reason(
                    "consolidation",
                    "An account of the same type is still held: possibly consolidation",
                    fs["closed_accounts"].sources,
                )
            )
    if "activity_decline" in codes and not fs["complaints"].value:
        alt.append(
            Reason(
                "routine_change",
                "No complaint on record: may be seasonal or a change of routine",
                (),
            )
        )
    if "balance_outflow" in codes:
        alt.append(
            Reason(
                "one_off_payment",
                "A large one-off payment can lower balances without any intent to leave",
                (),
            )
        )
    if signals and not alt:
        alt.append(
            Reason(
                "cause_not_established",
                "The data does not establish a cause; ask the customer rather than assume",
                (),
            )
        )
    return alt


# --------------------------------------------------------------------------- needs
def needs(fs: FeatureSet, rules: NeedsRules) -> tuple[Need, ...]:
    out: list[Need] = []
    interest = fs["crm_interest"].value or {}
    for opp in interest.get("open_opportunities", []):
        out.append(
            Need(
                "explicit",
                "product_interest",
                opp["family"],
                Reason(
                    "crm_opportunity",
                    f"Recorded interest in {opp['product_code']}",
                    (f"crm_opportunity:{opp['opportunity']}",),
                ),
            )
        )
    for ix in interest.get("interest_interactions", []):
        out.append(
            Need(
                "explicit",
                "product_interest",
                None,
                Reason(
                    "interaction",
                    f"{ix['topic'].replace('_', ' ')} ({ix['outcome']})",
                    (f"interaction:{ix['interaction']}",),
                ),
            )
        )
    maturing = fs["maturing_deposits"]
    for dep in maturing.value or []:
        out.append(
            Need(
                "inferred",
                "reinvestment_decision",
                "term_deposit",
                Reason(
                    "deposit_maturing",
                    f"Deposit {dep['account']} matures on {dep['maturity_date']}",
                    (f"deposit_terms:{dep['account']}",),
                ),
            )
        )
    salary = fs["salary_change"]
    if not salary.known:
        out.append(
            Need("unknown", "income_related", None, Reason("salary_unknown", salary.note or "", ()))
        )
    elif salary.value:
        prev, cur = salary.value["previous_minor"], salary.value["current_minor"]
        if prev > 0 and abs(Decimal(cur - prev)) >= Decimal(prev) * rules.salary_change_ratio:
            topic = "surplus_planning" if cur > prev else "budget_review"
            out.append(
                Need(
                    "inferred",
                    topic,
                    None,
                    Reason(
                        "salary_change",
                        f"Verified monthly salary changed from {prev} to {cur} "
                        f"{salary.value['currency']} (minor units)",
                        salary.sources,
                    ),
                )
            )
    for loan in fs["loan_remaining_instalments"].value or []:
        if 0 < loan["remaining"] <= rules.loan_payoff_instalments:
            out.append(
                Need(
                    "inferred",
                    "post_loan_planning",
                    None,
                    Reason(
                        "loan_near_payoff",
                        f"{loan['remaining']} instalment(s) left on loan {loan['loan']}",
                        (f"loan:{loan['loan']}",),
                    ),
                )
            )
    return tuple(out)


# --------------------------------------------------------------------------- next best action
def next_best_action(
    fs: FeatureSet,
    opp: OpportunityResult,
    risk: ChurnResult,
    found: tuple[Need, ...],
    rules: NextBestActionRules,
) -> ActionResult:
    proposals: list[Action] = []
    excluded: list[Reason] = []
    for c in fs["complaints"].value or []:
        if c["unresolved"]:
            proposals.append(
                Action(
                    "resolve_complaint",
                    "service",
                    f"Follow up {c['severity']} {c['category']} complaint",
                    (
                        Reason(
                            "unresolved_complaint", c["status"], (f"complaint:{c['complaint']}",)
                        ),
                    ),
                )
            )
    missed = fs["missed_repayments"]
    if missed.value:
        proposals.append(
            Action(
                "service_follow_up",
                "service",
                "Check in about missed loan repayment(s) and offer support",
                (Reason("missed_repayment", missed.note or "", missed.sources),),
            )
        )
    if risk.tier in ("watch", "attention"):
        proposals.append(
            Action(
                "retention_conversation",
                "service",
                "Relationship review conversation",
                risk.signals,
            )
        )
    maturing = fs["maturing_deposits"]
    if maturing.value:
        proposals.append(
            Action(
                "discuss_maturity",
                "service",
                "Tell the customer about the maturity date and their options",
                (Reason("deposit_maturing", "", maturing.sources),),
            )
        )
    for need in found:
        if need.kind == "inferred":
            proposals.append(
                Action("confirm_need", "service", f"Confirm need: {need.topic}", (need.reason,))
            )
    consent = fs["marketing_consent"]
    channels = tuple(consent.value["permitted_channels"]) if consent.known else ()
    for c in opp.candidates:
        if c.eligibility == "eligible":
            proposals.append(
                Action("discuss_product", "sales", f"Discuss {c.family}", c.reasons, channels)
            )
        else:
            excluded.extend(c.blocks)
    order: dict[str, int] = {k: i for i, k in enumerate(rules.priority)}
    ranked = sorted(
        (a for a in proposals if a.kind in order), key=lambda a: (order[a.kind], a.title)
    )
    excluded.extend(
        Reason("not_in_priority", f"{a.kind} is not in the approved priority list", ())
        for a in proposals
        if a.kind not in order
    )
    no_action = Action(
        "no_action",
        "none",
        "No action: a valid outcome",
        (Reason("always_available", "Doing nothing is always an option", ()),),
    )
    kept = ranked[: rules.max_actions - 1] if len(ranked) >= rules.max_actions else ranked
    excluded.extend(
        Reason("below_cut", f"{a.kind}: ranked below the top {rules.max_actions}", ())
        for a in ranked[len(kept) :]
    )
    kept.append(no_action)
    kept.sort(key=lambda a: (order.get(a.kind, len(order)), a.title))
    return ActionResult(tuple(kept), tuple(excluded))
