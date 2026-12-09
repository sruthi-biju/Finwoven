"""Instrument comparison, discussion ranking and goal allocation scenarios (Phase 5C,
WEALTH-03/04, handbook §18.6).

Pure functions over loaded inputs; no database and no clock. Two stages, in this order:

1. Gates. The 5A readiness result decides which product families may be discussed; IPO and
   pre-IPO are research-only; terms must exist, be fresh and allow distribution; liquidity and
   lockup must fit the goal's horizon; research on any sector the instrument is exposed to must
   not be stale or blocked. A gated instrument stays in the comparison with its reasons.
2. Ranking for discussion (never a recommendation): goal fit, declared interest,
   diversification fit and evidence quality, each in [0, 1], weighted by the policy version.
   A missing component is listed and left out of the weighted mean, never read as zero.

The scenario then splits a goal's amount: a risky share capped by the horizon, spread in equal
steps of one basis point across the top-ranked eligible instruments while every cap (instrument,
look-through issuer, look-through sector) holds, scaled down to the loss budget, with the rest in
deposits. Amounts are integer minor units that sum exactly (largest remainder). If the caps or
the minimum number of holdings cannot be met, the scenario is infeasible: no lines, only reasons.
Every projection is an assumption from the policy version, net of fees; nothing here is a
forecast, an expected return or advice. Inputs carry no demographic attribute.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from app.suitability.engine import Goal, horizon
from app.wealth.allocation_policy import RESEARCH_ONLY

DAYS_PER_YEAR = Decimal("365.25")
LABEL = (
    "Illustrative scenario from policy assumptions, net of fees. Not a forecast, not an "
    "expected return and not advice; an adviser must review it before any recommendation."
)


@dataclass(frozen=True)
class Terms:
    asset_class: str
    ongoing_fee_bps: int
    entry_fee_bps: int
    exit_fee_bps: int
    settlement_days: int
    liquidity_class: str
    lockup_until: date | None
    min_investment_minor: int
    distribution_approved: bool
    valid_from: date
    reference_code: str | None = None
    version_id: int | None = None


@dataclass(frozen=True)
class Exposure:
    sectors: dict[str, int]
    issuers: dict[str, int]
    version_id: int | None = None


@dataclass(frozen=True)
class Instrument:
    instrument_key: str
    name: str
    family: str  # catalog family: direct_equity, ipo, mutual_fund, etf, pre_ipo
    issuer_key: str | None
    currency: str
    terms: Terms | None
    exposure: Exposure | None


@dataclass
class Candidate:
    instrument: Instrument
    suit_family: str | None
    eligible: bool
    reasons: list[str] = field(default_factory=list)
    components: dict[str, int | None] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    score_bps: int | None = None


@dataclass(frozen=True)
class Context:
    """Everything the gates and ranking read, loaded for one customer at one point."""

    as_of: date
    goal: Goal
    families: dict[str, str]  # suitability family -> READY / REVIEW_REQUIRED / NOT_READY
    interests: dict[str, str]  # sector -> interested / unsure / not_interested
    sector_flags: dict[str, list[str]]  # sector -> dossier flags (stale / blocked sections)
    existing_sectors: dict[str, int]  # look-through of mapped current holdings, minor units
    unmapped_holdings_minor: int
    settings: dict[str, Any]


def suitability_family(inst: Instrument) -> str | None:
    """The 5A product family an instrument belongs to; funds need their asset class."""
    if inst.family in ("direct_equity", "ipo", "pre_ipo"):
        return inst.family
    if inst.family == "etf":
        return "etfs"
    if inst.terms is None:
        return None
    return {"equity": "equity_funds", "debt": "debt_funds", "hybrid": "hybrid_funds"}[
        inst.terms.asset_class
    ]


def _family_gates(inst: Instrument, fam: str | None, ctx: Context) -> list[str]:
    reasons: list[str] = []
    if inst.family in RESEARCH_ONLY or fam in RESEARCH_ONLY:
        reasons.append("research_only")
    if fam is None:
        reasons.append("family_unknown")
    else:
        status = ctx.families.get(fam)
        if status == "NOT_READY":
            reasons.append("family_not_ready")
        elif status != "READY":
            reasons.append("family_review_required")
    if inst.currency != ctx.goal.currency:
        reasons.append("currency_mismatch")
    return reasons


def _terms_gates(t: Terms | None, ctx: Context, band: str) -> list[str]:
    if t is None:
        return ["terms_missing"]
    s = ctx.settings
    checks = {
        "terms_stale": (ctx.as_of - t.valid_from).days > s["terms_max_age_days"],
        "distribution_not_approved": not t.distribution_approved,
        "liquidity_horizon_mismatch": t.liquidity_class not in s["liquidity_allowed"].get(band, []),
        "lockup_outlasts_goal": t.lockup_until is not None
        and t.lockup_until >= ctx.goal.target_date,
        "settlement_outlasts_goal": ctx.as_of + timedelta(days=t.settlement_days)
        >= ctx.goal.target_date,
    }
    return [name for name, failed in checks.items() if failed]


def _research_gates(e: Exposure | None, ctx: Context) -> list[str]:
    """Stale or blocked historical, forecast, assumption or event research on any sector the
    instrument is exposed to blocks it (sentiment alone does not)."""
    if e is None:
        return ["exposure_missing"]
    return [
        f"research_{flag.rsplit('_', 1)[1]}:{sector}"
        for sector in sorted(e.sectors)
        for flag in ctx.sector_flags.get(sector, [])
        if flag.endswith(("_blocked", "_stale")) and not flag.startswith("sentiment_")
    ]


def _gates(inst: Instrument, fam: str | None, ctx: Context, band: str) -> list[str]:
    reasons = [
        *_family_gates(inst, fam, ctx),
        *_terms_gates(inst.terms, ctx, band),
        *_research_gates(inst.exposure, ctx),
    ]
    return list(dict.fromkeys(reasons))


def _ratio_bps(n: int, d: int) -> int:
    return int((Decimal(n) * 10000 / Decimal(d)).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def _components(
    inst: Instrument, fam: str | None, ctx: Context, band: str
) -> dict[str, int | None]:
    s = ctx.settings
    out: dict[str, int | None] = {}
    suited = s["suited_horizons"].get(fam or "", [])
    out["goal_fit"] = 10000 if band in suited else 0
    exp = inst.exposure.sectors if inst.exposure else {}
    known = {k: w for k, w in exp.items() if k in ctx.interests}
    if not known:
        out["interest"] = None
    else:
        values = s["interest_values_bps"]
        total = sum(w * values[ctx.interests[k]] for k, w in known.items())
        out["interest"] = _ratio_bps(total, sum(known.values()) * 10000)
    if not exp:
        out["diversification"] = None
    else:
        spread = 10000 - max(exp.values())
        held = sum(ctx.existing_sectors.values())
        if held > 0:
            overlap = sum(
                min(w, _ratio_bps(ctx.existing_sectors.get(k, 0), held)) for k, w in exp.items()
            )
            out["diversification"] = (spread + (10000 - overlap)) // 2
        else:
            out["diversification"] = spread
    if not exp:
        out["evidence"] = None
    else:
        flagged = sum(w for k, w in exp.items() if ctx.sector_flags.get(k))
        out["evidence"] = 10000 - flagged
    return out


def compare(instruments: list[Instrument], ctx: Context) -> list[Candidate]:
    """Every catalog instrument with its gate result and discussion score, best first; gated
    instruments follow, alphabetically. Scores rank for discussion only."""
    band = horizon(ctx.as_of, ctx.goal.target_date)
    weights = ctx.settings["ranking_weights_bps"]
    out: list[Candidate] = []
    for inst in instruments:
        fam = suitability_family(inst)
        reasons = _gates(inst, fam, ctx, band)
        comps = _components(inst, fam, ctx, band)
        missing = [k for k, v in comps.items() if v is None]
        known_w = sum(weights[k] for k, v in comps.items() if v is not None)
        score = (
            None
            if known_w == 0
            else _ratio_bps(
                sum(weights[k] * v for k, v in comps.items() if v is not None), known_w * 10000
            )
        )
        if ctx.existing_sectors == {} and comps.get("diversification") is not None:
            missing.append("holdings_lookthrough")
        out.append(Candidate(inst, fam, not reasons, reasons, comps, missing, score))
    out.sort(
        key=lambda c: (
            not c.eligible,
            -(c.score_bps or 0) if c.eligible else 0,
            c.instrument.instrument_key,
        )
    )
    return out


# --- allocation -------------------------------------------------------------------------------


def _step_fits(
    key: str,
    *,
    weights: dict[str, int],
    by_key: dict[str, Instrument],
    caps: dict[str, int],
    issuer_load: dict[str, int],
    sector_load: dict[str, int],
) -> bool:
    exp = by_key[key].exposure
    assert exp is not None
    if weights[key] + 1 > caps["instrument"]:
        return False
    if any(issuer_load.get(i, 0) + v > caps["issuer"] * 10000 for i, v in exp.issuers.items()):
        return False
    return all(sector_load.get(k, 0) + v <= caps["sector"] * 10000 for k, v in exp.sectors.items())


def fill(
    target_bps: int,
    keys: list[str],
    by_key: dict[str, Instrument],
    caps: dict[str, int],
    first: int | None = None,
) -> dict[str, int]:
    """Equal steps of one basis point, round-robin in rank order, while every cap holds.

    The round starts with the `first` best-ranked instruments; when caps stop all of them, the
    next-ranked instrument joins. Issuer and sector loads are look-through: a step on an
    instrument adds its exposure share (bps of the instrument) to each issuer and sector it
    holds. Loads are kept in bps x bps. Returns weights for every key (zero if unused)."""
    weights = dict.fromkeys(keys, 0)
    issuer_load: dict[str, int] = {}
    sector_load: dict[str, int] = {}
    placed = 0
    queue = list(keys)
    n = len(queue) if first is None else first
    active, queue = queue[:n], queue[n:]
    while placed < target_bps and (active or queue):
        progressed = []
        for key in active:
            if placed >= target_bps:
                break
            if not _step_fits(
                key,
                weights=weights,
                by_key=by_key,
                caps=caps,
                issuer_load=issuer_load,
                sector_load=sector_load,
            ):
                continue
            exp = by_key[key].exposure
            assert exp is not None
            for i, share in exp.issuers.items():
                issuer_load[i] = issuer_load.get(i, 0) + share
            for k, share in exp.sectors.items():
                sector_load[k] = sector_load.get(k, 0) + share
            weights[key] += 1
            placed += 1
            progressed.append(key)
        if placed >= target_bps:
            break
        # An instrument the caps stopped leaves the round; the next-ranked one takes its place.
        dropped = len(active) - len(progressed)
        active = progressed + queue[:dropped]
        queue = queue[dropped:]
    return weights


def split_exact(amount: int, weights: dict[str, int]) -> dict[str, int]:
    """Integer minor units summing exactly to `amount` (largest remainder; ties by key)."""
    total = sum(weights.values())
    if total == 0:
        return dict.fromkeys(weights, 0)
    raw = {k: Decimal(amount) * w / total for k, w in weights.items()}
    out = {k: int(v) for k, v in raw.items()}
    rest = amount - sum(out.values())
    for k in sorted(raw, key=lambda k: (-(raw[k] - int(raw[k])), k))[:rest]:
        out[k] += 1
    return out


def _money(v: Decimal) -> int:
    return int(v.quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def _grow(principal: int, rate_bps: int, years: Decimal) -> int:
    factor = Decimal(1) + Decimal(rate_bps) / 10000
    if factor <= 0:
        return 0
    return _money(Decimal(principal) * factor**years)


def _infeasible(reasons: list[str], **extra: Any) -> dict[str, Any]:
    return {"status": "infeasible", "reasons": reasons, "lines": [], **extra}


def _preconditions(
    ctx: Context,
    band: str,
    amount_minor: int,
    investable_surplus_minor: int | None,
    loss_budget_minor: int | None,
) -> dict[str, Any] | None:
    """An early result when the scenario cannot be computed, else None."""
    if investable_surplus_minor is not None and amount_minor > investable_surplus_minor:
        return _infeasible(["amount_above_investable_surplus"])
    review = []
    if investable_surplus_minor is None:
        review.append("investable_surplus_unknown")
    if loss_budget_minor is None:
        review.append("loss_budget_unknown")
    if ctx.families.get("deposits") != "READY":
        review.append("deposits_not_ready")
    if review:
        return {"status": "review_required", "reasons": review, "lines": []}
    if band == "past_due":
        return _infeasible(["goal_date_passed"])
    return None


def _min_investment(inst: Instrument) -> int:
    return inst.terms.min_investment_minor if inst.terms else 0


def _risky(
    ctx: Context,
    band: str,
    candidates: list[Candidate],
    amount_minor: int,
    loss_budget_minor: int,
) -> tuple[dict[str, int], dict[str, Instrument], list[str]] | dict[str, Any]:
    """Risky weights in bps (or an infeasible result), the instruments used and notes."""
    s = ctx.settings
    eligible = [c for c in candidates if c.eligible]
    by_key = {c.instrument.instrument_key: c.instrument for c in eligible}
    target = s["risky_share_max_bps"][band]
    if target == 0:
        return {}, by_key, ["horizon_keeps_deposits"]
    if len(eligible) < s["min_holdings"]:
        return _infeasible(
            ["too_few_eligible_instruments"], eligible=len(eligible), min_holdings=s["min_holdings"]
        )
    keys = list(by_key)
    budget_bps = loss_budget_minor * 10000 // amount_minor if amount_minor else 0
    # An instrument whose share would fall below its minimum investment leaves the pool and
    # the fill runs again over the rest; each pass removes at least one, so this ends.
    while True:
        risky = fill(target, keys, by_key, s["caps_bps"], first=s["top_candidates"])
        placed = sum(risky.values())
        if placed < target:
            return _infeasible(["caps_prevent_allocation"], placed_bps=placed, target_bps=target)
        if sum(1 for w in risky.values() if w > 0) < s["min_holdings"]:
            return _infeasible(["too_few_holdings_within_caps"])
        # Loss budget: scale the risky share down (never up) so the stress loss fits.
        shock = {
            k: s["assumptions_bps"][suitability_family(by_key[k]) or "deposits"]["shock"]
            for k in risky
        }
        stress_bps = sum(w * shock[k] for k, w in risky.items()) // 10000
        notes: list[str] = []
        if stress_bps > budget_bps:
            risky = split_exact(placed * budget_bps // stress_bps, risky)
            notes = ["loss_budget_applied"]
        short = [
            k
            for k, w in risky.items()
            if 0 < amount_minor * w // 10000 < _min_investment(by_key[k])
        ]
        if not short:
            if len(keys) < len(by_key):
                notes.append("below_minimum_dropped")
            return risky, by_key, notes
        keys = [k for k in keys if k not in short]
        if len(keys) < s["min_holdings"]:
            return _infeasible([f"below_minimum_investment:{k}" for k in sorted(short)])


def _line(
    key: str, weight: int, amount: int, inst: Instrument | None, *, ctx: Context, years: Decimal
) -> dict[str, Any]:
    fam = "deposits" if inst is None else suitability_family(inst) or "deposits"
    t = inst.terms if inst else None
    entry = _money(Decimal(amount) * (t.entry_fee_bps if t else 0) / 10000)
    ongoing = t.ongoing_fee_bps if t else 0
    a = ctx.settings["assumptions_bps"][fam]
    return {
        "instrument_key": key,
        "name": inst.name if inst else "Deposits (cash and term deposits)",
        "family": fam,
        "weight_bps": weight,
        "amount_minor": amount,
        "entry_fee_minor": entry,
        "ongoing_fee_bps": ongoing,
        "ongoing_fee_annual_minor": _money(Decimal(amount) * ongoing / 10000),
        "min_investment_minor": t.min_investment_minor if t else 0,
        "projected_minor": {
            case: _grow(amount - entry, a[case] - ongoing, years)
            for case in ("downside", "base", "upside")
        },
        "stress_loss_minor": _money(Decimal(amount) * a["shock"] / 10000),
        "sectors": inst.exposure.sectors if inst and inst.exposure else {},
        "terms_version_id": t.version_id if t else None,
        "exposure_version_id": inst.exposure.version_id if inst and inst.exposure else None,
    }


def scenario(
    *,
    ctx: Context,
    candidates: list[Candidate],
    amount_minor: int,
    investable_surplus_minor: int | None,
    loss_budget_minor: int | None,
) -> dict[str, Any]:
    """A goal allocation scenario (see module doc). Status feasible / infeasible /
    review_required, always with reasons, assumptions and the no-new-investment alternative."""
    goal = ctx.goal
    band = horizon(ctx.as_of, goal.target_date)
    days = max((goal.target_date - ctx.as_of).days, 0)
    years = (Decimal(days) / DAYS_PER_YEAR).quantize(Decimal("0.0001"))
    common: dict[str, Any] = {
        "horizon": band,
        "years": str(years),
        "amount_minor": amount_minor,
        "currency": goal.currency,
        "target_amount_minor": goal.target_amount_minor,
        "no_new_investment": {
            "label": "No new investment: the amount stays where it is today.",
            "value_minor": amount_minor,
            "funding_gap_minor": max(goal.target_amount_minor - amount_minor, 0),
        },
        "label": LABEL,
    }
    early = _preconditions(ctx, band, amount_minor, investable_surplus_minor, loss_budget_minor)
    if early is not None:
        return {**common, **early}
    assert loss_budget_minor is not None
    got = _risky(ctx, band, candidates, amount_minor, loss_budget_minor)
    if isinstance(got, dict) and got.get("status") == "infeasible":
        return {**common, **got}
    assert isinstance(got, tuple)
    risky, by_key, notes = got
    weights = {k: w for k, w in risky.items() if w > 0}
    weights["deposits"] = 10000 - sum(weights.values())
    amounts = split_exact(amount_minor, weights)
    order = sorted(weights, key=lambda k: (k == "deposits", -weights[k], k))
    lines = [
        _line(k, weights[k], amounts[k], by_key.get(k), ctx=ctx, years=years)
        for k in order
        if weights[k]
    ]
    short = [
        ln["instrument_key"] for ln in lines if ln["amount_minor"] < ln["min_investment_minor"]
    ]
    if short:
        return {**common, **_infeasible([f"below_minimum_investment:{k}" for k in short])}
    look: dict[str, int] = {}
    for ln in lines:
        for sector, share in ln["sectors"].items():
            look[sector] = look.get(sector, 0) + ln["weight_bps"] * share // 10000
    ongoing = sum(ln["ongoing_fee_annual_minor"] for ln in lines)
    return {
        **common,
        "status": "feasible",
        "reasons": notes,
        "lines": lines,
        "fees": {
            "entry_minor": sum(ln["entry_fee_minor"] for ln in lines),
            "ongoing_annual_minor": ongoing,
            "ongoing_over_horizon_minor": _money(Decimal(ongoing) * years),
        },
        "projections": {
            case: {
                "value_minor": (v := sum(ln["projected_minor"][case] for ln in lines)),
                "funding_gap_minor": max(goal.target_amount_minor - v, 0),
            }
            for case in ("downside", "base", "upside")
        },
        "stress_loss_minor": sum(ln["stress_loss_minor"] for ln in lines),
        "loss_budget_minor": loss_budget_minor,
        "sector_exposure_bps": dict(sorted(look.items())),
        "caps_bps": ctx.settings["caps_bps"],
    }
