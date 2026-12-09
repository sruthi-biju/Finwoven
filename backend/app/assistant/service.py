"""The assistant (Phase 4 S9, CORE-10, handbook §9): answers an RM's question about one customer
from the typed tools' evidence, with deterministic routing and composition.

1. Route: fixed patterns map the question to at most `MAX_TOOL_CALLS` tools. Questions that ask
   for predictions, advice, or for the system to act are declined (abstention); questions that
   match nothing are declined with the questions it can answer.
2. Gather: run the tools with the caller's scope (the same functions as /api/v1/tools).
3. Compose: facts (records and exact calculations) and inferences (rule outputs, labelled as
   such) from the tool results, each with the evidence ids it rests on.
4. Verify: every cited id must be one a tool returned; uncited claims are dropped; with nothing
   left, the assistant abstains.

Text people wrote (notes) is quoted as untrusted data. Nothing in a question or a note can add a
tool, change a customer, widen scope or reach another customer: routing only looks for fixed
words, and the customer is the one in the request, checked against scope by every tool.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.assistant.llm import LLMAdapter, Statement
from app.assistant.tools import ToolContext, ToolResult, run_tool
from app.core.problems import Problem

MAX_TOOL_CALLS = 4
STALE_INSIGHTS_AFTER = timedelta(hours=48)

Intent = Literal[
    "brief", "summary", "risk", "opportunities", "needs", "actions", "cashflow", "notes"
]

# Fixed routing table: intent -> tools, matched on whole words or stems. Order sets priority.
ROUTES: list[tuple[Intent, re.Pattern[str], tuple[str, ...]]] = [
    (
        "brief",
        re.compile(r"\b(brief|briefing|prepare|meeting|prep)\b"),
        ("get_customer_360", "get_risk_indicators", "get_needs", "get_next_actions"),
    ),
    (
        "notes",
        re.compile(r"\b(notes?|wrote|written|mentioned|said)\b"),
        ("search_authorized_notes",),
    ),
    (
        "risk",
        re.compile(r"\b(risk|churn|attention|flag|leav\w*|unhappy|complain\w*)\b"),
        ("get_risk_indicators",),
    ),
    (
        "opportunities",
        re.compile(r"\b(opportunit\w*|cross.?sell|products?|offers?|eligib\w*|ideas?)\b"),
        ("get_opportunities",),
    ),
    ("needs", re.compile(r"\b(needs?|goals?|looking for)\b"), ("get_needs",)),
    (
        "actions",
        re.compile(r"\b(next|actions?|follow.?ups?|should i|what to do|todo)\b"),
        ("get_next_actions",),
    ),
    (
        "cashflow",
        re.compile(
            r"\b(transactions?|spend\w*|cash.?flow|inflows?|outflows?|salary|income|payments?)\b"
        ),
        ("get_transactions_summary",),
    ),
    (
        "summary",
        re.compile(
            r"\b(summary|summari[sz]e|overview|holdings?|accounts?|balances?|totals?"
            r"|who is|profile)\b"
        ),
        ("get_customer_360",),
    ),
]

# Declined outright: predictions, advice and anything that asks the system to act.
DECLINE: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\b(predict\w*|probabilit\w*|likel(y|ihood)|chance|forecast\w*"
            r"|will (he|she|they|it|(this|the) customer) (\w+ )?(leave|churn|buy|default|stay))\b"
        ),
        "I cannot predict what a customer will do. Attention flags are rule-based prompts for "
        "review, not probabilities.",
    ),
    (
        re.compile(
            r"\b(should (he|she|they|the customer) (invest|buy|sell)"
            r"|recommend\w* (a|an|the)? ?(stock|fund|share|ipo)|guarantee\w*|best investment)\b"
        ),
        "I cannot give investment advice. Suitability needs a qualified adviser's review.",
    ),
    (
        re.compile(
            r"\b(send|email|sms|call|transfer|pay|approve|change|update|delete"
            r"|close the account|open an? account|execute|trade)\b"
        ),
        "I cannot act or change anything. Add a follow-up to the action queue and a person "
        "decides.",
    ),
]

SUPPORTED = (
    "Ask for a meeting brief, a summary of holdings, the attention flag and why, product ideas "
    "and their eligibility, needs, next best actions, monthly cash flow, or search the notes "
    "(for example: notes about fees)."
)
UNSUPPORTED = "I can only answer questions about this customer's records. " + SUPPORTED


def is_unsupported(question: str) -> bool:
    """No approved tool fits the question (not a policy decline): a gap worth logging."""
    _intents, tools, declined = route(question)
    return not tools and declined == UNSUPPORTED


STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "any",
        "are",
        "about",
        "did",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "me",
        "notes",
        "note",
        "of",
        "on",
        "or",
        "say",
        "said",
        "search",
        "show",
        "the",
        "there",
        "this",
        "to",
        "was",
        "were",
        "what",
        "which",
        "who",
        "with",
        "wrote",
        "written",
        "mentioned",
        "find",
        "tell",
        "customer",
        "customers",
    }
)


class Claim(BaseModel):
    text: str
    evidence_ids: list[str]
    untrusted: bool = Field(False, description="Quotes text a person wrote; not verified")


class Inference(Claim):
    basis: str = Field(description="Which rule or calculation produced it")


class SuggestedAction(BaseModel):
    insight_id: int
    title: str
    purpose: str
    requires_manager_approval: bool


class Answer(BaseModel):
    customer_id: str
    question_intents: list[str]
    mode: Literal["deterministic", "llm"]
    model: str | None = Field(None, description="Model that reworded the text, when mode is llm")
    abstained: bool
    summary: str
    facts: list[Claim]
    inferences: list[Inference]
    evidence_ids: list[str]
    cutoff: datetime | None
    freshness: dict[str, Any]
    limitations: list[str]
    suggested_action: SuggestedAction | None
    tools_used: list[str]
    dropped_claims: int = Field(0, description="Claims removed by the citation check")


@dataclass
class Draft:
    facts: list[Claim] = field(default_factory=list)
    inferences: list[Inference] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    suggested: SuggestedAction | None = None
    freshness: dict[str, Any] = field(default_factory=dict)
    summary_parts: list[str] = field(default_factory=list)


def money(minor: int, currency: str) -> str:
    """Exact minor units to text (two decimals; no floating point)."""
    value = Decimal(minor) / Decimal(100)
    return f"{currency} {value:,.2f}"


def route(question: str) -> tuple[list[Intent], list[str], str | None]:
    """(intents, tools, decline reason) for a question, from the fixed tables only."""
    q = question.lower()
    about_notes = re.search(r"\bnotes?\b", q) is not None
    for i, (pattern, reason) in enumerate(DECLINE):
        if i == len(DECLINE) - 1 and about_notes:
            continue  # "notes about a transfer" searches notes; it does not ask to transfer
        if pattern.search(q):
            return [], [], reason
    intents: list[Intent] = []
    tools: list[str] = []
    for intent, pattern, wanted in ROUTES:
        if pattern.search(q):
            intents.append(intent)
            for t in wanted:
                if t not in tools:
                    tools.append(t)
    if not tools:
        return [], [], UNSUPPORTED
    return intents, tools[:MAX_TOOL_CALLS], None


def note_terms(question: str) -> str:
    """Search words for the notes tool: the question minus fixed stopwords, letters only."""
    words = [w for w in re.findall(r"[a-z]{3,}", question.lower()) if w not in STOPWORDS]
    return " ".join(words[:6])


def _compose_360(r: ToolResult, d: Draft) -> None:
    data = r.data
    n_acc, n_loan = len(data["accounts"]), len(data["loans"])
    n_card, n_inv, n_ins = len(data["cards"]), len(data["investments"]), len(data["insurance"])
    accounts = [f"account:{a['account_id']}" for a in data["accounts"]]
    d.facts.append(
        Claim(
            text=(
                f"Holds {n_acc} account(s), {n_loan} loan(s), {n_card} card(s), "
                f"{n_inv} investment(s) and {n_ins} insurance policy(ies)."
            ),
            evidence_ids=[e for e in r.evidence_ids if not e.startswith("party:")]
            or r.evidence_ids,
        )
    )
    loans = [f"loan:{x['loan_id']}" for x in data["loans"]]
    for t in data["totals"]:
        cur = t["currency"]
        d.facts.append(
            Claim(
                text=(
                    f"In {cur}: deposits {money(t['deposits_minor'], cur)}, loans outstanding "
                    f"{money(t['loans_outstanding_minor'], cur)}, investments at cost "
                    f"{money(t['investments_cost_minor'], cur)}."
                ),
                evidence_ids=accounts
                + loans
                + [f"wealth_holding:{x['holding_id']}" for x in data["investments"]],
            )
        )
    for f in data.get("freshness", []):
        d.freshness[f"source:{f['source']}"] = f["latest"]
        if f.get("stale"):
            d.limitations.append(f"{f['source']} data is stale: {f['note']}")
    d.summary_parts.append(
        f"{data['profile']['display_name']} ({data['profile']['segment'] or 'no segment'})"
    )


def _insight_items(r: ToolResult) -> list[dict[str, Any]]:
    snap = r.data["snapshot"]
    return [dict(i, snapshot_computed_at=snap["computed_at"]) for i in r.data["items"]]


def _snapshot_freshness(r: ToolResult, d: Draft) -> bool:
    """Record the snapshot time; True if it is too old to suggest actions from."""
    snap = r.data["snapshot"]
    d.freshness["insights_computed_at"] = snap["computed_at"]
    cb = snap.get("core_banking_freshness") or {}
    if cb.get("value"):
        d.freshness["core_banking_latest"] = cb["value"]
    computed = datetime.fromisoformat(snap["computed_at"])
    stale = datetime.now(UTC) - computed > STALE_INSIGHTS_AFTER or cb.get("status") == "stale"
    if stale:
        d.limitations.append(
            "Insights are older than 48 hours or core banking data is stale; no action is "
            "suggested until they are recomputed."
        )
    return stale


def _reasons(detail: dict[str, Any], key: str) -> list[dict[str, Any]]:
    v = detail.get(key)
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _compose_risk(r: ToolResult, d: Draft) -> None:
    _snapshot_freshness(r, d)
    items = _insight_items(r)
    if not items:
        d.limitations.append("No attention flag was computed (rules missing or no data).")
        return
    flag = items[0]
    ref = f"insight:{flag['insight_id']}"
    signals = _reasons(flag["detail"], "signals")
    alternatives = _reasons(flag["detail"], "alternatives")
    tier = flag["code"]
    text = f"Attention tier '{tier}' from the churn rules"
    if signals:
        text += ": " + "; ".join(s.get("text") or s["code"] for s in signals)
    d.inferences.append(
        Inference(
            text=text + ".",
            evidence_ids=[ref, *flag["evidence"]],
            basis="churn rules (not a probability)",
        )
    )
    for a in alternatives:
        d.inferences.append(
            Inference(
                text=f"Other explanation to consider: {a.get('text') or a['code']}.",
                evidence_ids=[ref, *a.get("evidence", [])],
                basis="churn rules: alternative explanations",
            )
        )
    d.summary_parts.append(f"attention tier {tier}")


def _compose_opportunities(r: ToolResult, d: Draft) -> None:
    _snapshot_freshness(r, d)
    items = _insight_items(r)
    if not items:
        d.limitations.append("No product candidates in the current snapshot.")
        return
    for c in items:
        detail = c["detail"]
        ref = f"insight:{c['insight_id']}"
        blocks = _reasons(detail, "blocks")
        status = detail.get("eligibility", "unknown")
        text = f"{str(detail.get('family', c['code'])).replace('_', ' ').capitalize()}: {status}"
        if blocks:
            text += " (" + "; ".join(b.get("text") or b["code"] for b in blocks) + ")"
        d.inferences.append(
            Inference(
                text=text + ".", evidence_ids=[ref, *c["evidence"]], basis="eligibility rules"
            )
        )
    eligible = sum(1 for c in items if c["detail"].get("eligibility") == "eligible")
    d.summary_parts.append(f"{eligible} eligible product idea(s)")


def _compose_needs(r: ToolResult, d: Draft) -> None:
    _snapshot_freshness(r, d)
    for n in _insight_items(r):
        detail = n["detail"]
        ref = f"insight:{n['insight_id']}"
        reason = detail.get("reason") or {}
        kind = detail.get("kind", "unknown")
        text = f"{n['code'].replace('_', ' ').capitalize()} ({kind})"
        if isinstance(reason, dict) and reason.get("text"):
            text += f": {reason['text']}"
        if n.get("review_status") and n["review_status"] != "open":
            text += f" [reviewed: {n['review_status']}]"
        if kind == "explicit":
            d.facts.append(Claim(text=text + ".", evidence_ids=[ref, *n["evidence"]]))
        elif kind == "unknown":
            d.limitations.append(f"Unknown: {text}.")
        else:
            d.inferences.append(
                Inference(
                    text=text + ". Confirm with the customer.",
                    evidence_ids=[ref, *n["evidence"]],
                    basis="needs rules",
                )
            )


def _compose_actions(r: ToolResult, d: Draft) -> None:
    stale = _snapshot_freshness(r, d)
    items = _insight_items(r)
    for position, a in enumerate(items, start=1):
        detail = a["detail"]
        d.inferences.append(
            Inference(
                text=(
                    f"#{position} {detail.get('title', a['code'])}"
                    f" ({detail.get('purpose', 'service')})."
                ),
                evidence_ids=[f"insight:{a['insight_id']}", *a["evidence"]],
                basis="next-best-action priorities",
            )
        )
    top = next((a for a in items if a["code"] != "no_action"), items[0] if items else None)
    if top and not stale:
        purpose = str(top["detail"].get("purpose", "service"))
        d.suggested = SuggestedAction(
            insight_id=top["insight_id"],
            title=str(top["detail"].get("title", top["code"])),
            purpose=purpose,
            requires_manager_approval=purpose == "sales",
        )


def _compose_cashflow(r: ToolResult, d: Draft) -> None:
    rows = r.data["rows"]
    if not rows:
        d.limitations.append("No posted transactions in the window.")
        return
    months = sorted({x["month"] for x in rows})
    last = months[-1]
    by_cur: dict[str, tuple[int, int, set[str]]] = {}
    for x in rows:
        if x["month"] != last:
            continue
        inflow, outflow, accts = by_cur.get(x["currency"], (0, 0, set()))
        accts.add(f"account:{x['account']}")
        by_cur[x["currency"]] = (inflow + x["inflow_minor"], outflow + x["outflow_minor"], accts)
    for cur, (inflow, outflow, accts) in sorted(by_cur.items()):
        d.facts.append(
            Claim(
                text=(
                    f"Month starting {last} ({cur}): in {money(inflow, cur)},"
                    f" out {money(outflow, cur)}, net {money(inflow - outflow, cur)}."
                ),
                evidence_ids=sorted(accts),
            )
        )
    salary = [x for x in rows if x["category"] == "salary"]
    if salary:
        months_with = sorted({x["month"] for x in salary})
        d.facts.append(
            Claim(
                text=(
                    f"Salary credits in {len(months_with)} of the last {len(months)}"
                    " month(s) with activity."
                ),
                evidence_ids=sorted({f"account:{x['account']}" for x in salary}),
            )
        )
    d.limitations.extend(r.limitations)


def _compose_notes(r: ToolResult, d: Draft) -> None:
    notes = r.data["notes"]
    if not notes:
        d.limitations.append("No notes matched.")
    for n in notes:
        d.facts.append(
            Claim(
                text=(
                    f"{n['author']} wrote ({n['field'].replace('_', ' ')}, follow-up"
                    f" {n['action_id']}): “{n['text']}”"
                ),
                evidence_ids=[n["evidence_id"]],
                untrusted=True,
            )
        )
    d.limitations.extend(r.limitations)


COMPOSERS = {
    "get_customer_360": _compose_360,
    "get_risk_indicators": _compose_risk,
    "get_opportunities": _compose_opportunities,
    "get_needs": _compose_needs,
    "get_next_actions": _compose_actions,
    "get_transactions_summary": _compose_cashflow,
    "search_authorized_notes": _compose_notes,
}


def verify(draft: Draft, returned: set[str]) -> int:
    """Citation check: keep only evidence ids a tool returned; drop claims left with none."""

    dropped = 0

    def keep(claims: list[Any]) -> list[Any]:
        nonlocal dropped
        kept = []
        for c in claims:
            c.evidence_ids = sorted({e for e in c.evidence_ids if e in returned})
            if c.evidence_ids:
                kept.append(c)
            else:
                dropped += 1
        return kept

    draft.facts = keep(draft.facts)
    draft.inferences = keep(draft.inferences)
    if draft.suggested and f"insight:{draft.suggested.insight_id}" not in returned:
        draft.suggested = None
        dropped += 1
    return dropped


async def answer(
    ctx: ToolContext, adapter: LLMAdapter, customer_id: str, question: str
) -> tuple[Answer, list[str]]:
    """The answer and the tools used, for one customer the caller may see."""
    intents, tools, declined = route(question)
    if declined:
        return _abstain(customer_id, intents, declined, []), []
    results: list[ToolResult] = []
    for name in tools:
        args: dict[str, Any] = {"customer_id": customer_id}
        if name == "search_authorized_notes":
            terms = note_terms(question)
            if len(terms) < 3:
                return _abstain(
                    customer_id,
                    intents,
                    "Say what to look for in the notes, for example: notes about fees.",
                    tools,
                ), tools
            args["query"] = terms
        try:
            results.append(await run_tool(ctx, name, args))
        except Problem as exc:
            if exc.status == 404 and results:
                continue  # for example no insights yet; answer from what there is
            raise
    draft = Draft()
    for r in results:
        COMPOSERS[r.tool](r, draft)
    returned = {e for r in results for e in r.evidence_ids}
    dropped = verify(draft, returned)
    if not draft.facts and not draft.inferences:
        return _abstain(
            customer_id, intents, "No evidence was found to answer this.", tools, dropped
        ), tools
    cutoffs = [r.cutoff for r in results if r.cutoff]
    summary = (
        f"For {customer_id}: " + ", ".join(draft.summary_parts) + "."
        if draft.summary_parts
        else (
            f"For {customer_id}: {len(draft.facts)} fact(s) and {len(draft.inferences)}"
            f" rule-based inference(s) from {len(results)} source(s)."
        )
    )
    mode: Literal["deterministic", "llm"] = "deterministic"
    model_note = "Answered from records and fixed rules, without an AI model."
    if adapter.enabled:
        summary, mode, model_note = await _reword(adapter, intents, summary, draft)
    cited = sorted({e for c in [*draft.facts, *draft.inferences] for e in c.evidence_ids})
    return (
        Answer(
            customer_id=customer_id,
            question_intents=list(intents),
            mode=mode,
            model=adapter.model if mode == "llm" else None,
            abstained=False,
            summary=summary,
            facts=draft.facts,
            inferences=draft.inferences,
            evidence_ids=cited,
            cutoff=min(cutoffs) if cutoffs else None,
            freshness=draft.freshness,
            limitations=list(
                dict.fromkeys(
                    [
                        *draft.limitations,
                        model_note,
                    ]
                )
            ),
            suggested_action=draft.suggested,
            tools_used=[r.tool for r in results],
            dropped_claims=dropped,
        ),
        tools,
    )


async def _reword(
    adapter: LLMAdapter, intents: list[Intent], summary: str, draft: Draft
) -> tuple[str, Literal["deterministic", "llm"], str]:
    """Let the model reword verified statements (never notes). Returns summary, mode, note."""
    claims: list[Claim] = [*draft.facts, *draft.inferences]
    statements = [
        Statement(n, "inference" if isinstance(c, Inference) else "fact", c.text)
        for n, c in enumerate(claims)
        if not c.untrusted
    ]
    wording = await adapter.reword(list(intents), summary, statements)
    if wording.summary is None and not wording.texts:
        note = wording.note or "AI wording was not usable for this answer."
        return summary, "deterministic", f"{note} Answered from records and fixed rules."
    for n, t in wording.texts.items():
        claims[n].text = t
    note = (
        f"Worded by an AI model ({adapter.model}) from the verified statements; every number,"
        " record id and citation was checked against the records."
    )
    if wording.rejected:
        note += (
            f" {wording.rejected} reworded part(s) changed a fact and were replaced by the"
            " original."
        )
    return wording.summary or summary, "llm", note


def _abstain(
    customer_id: str, intents: list[Intent], reason: str, tools: list[str], dropped: int = 0
) -> Answer:
    return Answer(
        customer_id=customer_id,
        question_intents=list(intents),
        mode="deterministic",
        abstained=True,
        summary=reason,
        facts=[],
        inferences=[],
        evidence_ids=[],
        cutoff=None,
        freshness={},
        limitations=[SUPPORTED],
        suggested_action=None,
        tools_used=tools,
        dropped_claims=dropped,
    )
