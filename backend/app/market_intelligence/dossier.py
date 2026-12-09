"""Sector dossier (Phase 5B, WEALTH-02, handbook §18.5): pure functions over loaded rows.

Kept apart, never blended: historical actuals, third-party forecasts, analyst assumptions,
events and aggregate sentiment. Each item says where it came from, when it was released or
issued, and whether it is usable downstream (fresh, from a source verified at the knowledge
time, and for material events, approved). Nothing missing is filled in.

Growth: CAGR = (end / start) ^ (1 / years) - 1, only between two comparable positive values of
the same metric, geography, unit and period length; otherwise the reason is given. It is sector
output growth, never an investor return, and no return forecast is derived from it.

Sentiment: index = (positive - negative) / classified, in basis points, suppressed below the
minimum sample. It is aggregate public sentiment, not a trade signal, and never per customer.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Any

from app.market_intelligence.contracts import IN_FORCE

# Illustrative, uncalibrated thresholds (plan choice Q3).
POLICY: dict[str, int] = {
    "min_sentiment_sample": 50,
    "historical_stale_days": 400,
    "forecast_stale_days": 180,
    "sentiment_stale_days": 14,
}
GROWTH_LABEL = "Sector output growth; not an investor return or a forecast of one."
SENTIMENT_LABEL = "Aggregate public sentiment for the sector; not a trade signal."


@dataclass(frozen=True)
class Point:
    """A bitemporal point: business date and knowledge instant."""

    valid_at: date
    known_at: datetime


def _num(v: Decimal | None) -> str | None:
    return None if v is None else format(v.normalize(), "f")


def _verified(row: dict[str, Any], point: Point) -> bool:
    at = row.get("source_verified_at")
    return at is not None and at <= point.known_at


def cagr(first: dict[str, Any], last: dict[str, Any]) -> dict[str, Any]:
    """Compound annual growth between two historical points, or the reason it is not given."""
    out: dict[str, Any] = {
        "from_period_end": first["period_end"].isoformat(),
        "to_period_end": last["period_end"].isoformat(),
        "value_bps": None,
        "reason": None,
        "label": GROWTH_LABEL,
    }
    start, end = Decimal(first["value"]), Decimal(last["value"])
    len_a = (first["period_end"] - first["period_start"]).days
    len_b = (last["period_end"] - last["period_start"]).days
    days = (last["period_end"] - first["period_end"]).days
    if start <= 0 or end <= 0:
        out["reason"] = "not comparable: growth needs positive values"
    elif abs(len_a - len_b) > 1:
        out["reason"] = "not comparable: different period lengths"
    elif days <= 0:
        out["reason"] = "needs two different periods"
    else:
        with localcontext() as ctx:
            ctx.prec = 34
            years = Decimal(days) / Decimal("365.25")
            rate = (end / start) ** (Decimal(1) / years) - Decimal(1)
            out["value_bps"] = int((rate * 10000).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
        out["years"] = _num(years.quantize(Decimal("0.01")))
    return out


def _series(rows: list[dict[str, Any]], point: Point) -> dict[str, Any]:
    groups: dict[tuple[str, str, str, str | None], list[dict[str, Any]]] = {}
    for r in rows:
        key = (r["metric_name"], r["geography"], r["unit"], r["currency"])
        groups.setdefault(key, []).append(r)
    series = []
    stale_all = True
    blocked = False
    oldest = point.valid_at - timedelta(days=POLICY["historical_stale_days"])
    for (name, geo, unit, currency), pts in sorted(groups.items()):
        pts.sort(key=lambda r: r["period_end"])
        usable = [p for p in pts if _verified(p, point)]
        blocked = blocked or len(usable) < len(pts)
        latest = usable[-1] if usable else None
        stale = latest is None or latest["released_on"] < oldest
        stale_all = stale_all and stale
        growth = (
            cagr(usable[0], usable[-1])
            if len(usable) >= 2
            else {
                "value_bps": None,
                "reason": "needs two comparable periods",
                "label": GROWTH_LABEL,
            }
        )
        series.append(
            {
                "metric_name": name,
                "geography": geo,
                "unit": unit,
                "currency": currency,
                "definition": pts[-1]["definition"],
                "stale": stale,
                "points": [
                    {
                        "version_id": p["version_id"],
                        "period_start": p["period_start"].isoformat(),
                        "period_end": p["period_end"].isoformat(),
                        "value": _num(Decimal(p["value"])),
                        "released_on": p["released_on"].isoformat(),
                        "source": p["source_name"],
                        "synthetic": p["source_synthetic"],
                        "usable": _verified(p, point),
                    }
                    for p in pts
                ],
                "growth": growth,
            }
        )
    status = "empty" if not series else "blocked" if blocked else "stale" if stale_all else "ok"
    return {"status": status, "series": series}


def _projections(
    rows: list[dict[str, Any]], history: list[dict[str, Any]], point: Point
) -> dict[str, Any]:
    oldest = point.known_at - timedelta(days=POLICY["forecast_stale_days"])
    actuals = {
        (h["metric_name"], h["geography"], h["unit"], h["period_end"]): Decimal(h["value"])
        for h in history
        if _verified(h, point)
    }
    items = []
    for r in sorted(rows, key=lambda r: (r["metric_name"], r["target_end"], r["issued_at"])):
        verified = _verified(r, point)
        stale = r["issued_at"] < oldest
        actual = actuals.get((r["metric_name"], r["geography"], r["unit"], r["target_end"]))
        realized = None
        if actual is not None:
            value = Decimal(r["value"])
            realized = {"actual": _num(actual), "error": _num(actual - value)}
        items.append(
            {
                "version_id": r["version_id"],
                "kind": r["kind"],
                "metric_name": r["metric_name"],
                "geography": r["geography"],
                "unit": r["unit"],
                "currency": r["currency"],
                "value": _num(Decimal(r["value"])),
                "value_low": _num(r["value_low"]),
                "value_high": _num(r["value_high"]),
                "target_start": r["target_start"].isoformat(),
                "target_end": r["target_end"].isoformat(),
                "issued_at": r["issued_at"].isoformat(),
                "assumptions": r["assumptions"],
                "method": r["method"],
                "source": r["source_name"],
                "synthetic": r["source_synthetic"],
                "stale": stale,
                "usable": verified and not stale,
                "realized": realized,
            }
        )
    if not items:
        status = "empty"
    elif any(not _verified(r, point) for r in rows):
        status = "blocked"
    elif all(i["stale"] for i in items):
        status = "stale"
    else:
        status = "ok"
    return {"status": status, "items": items}


def in_force(event: dict[str, Any], valid_at: date) -> bool:
    """A policy applies only once enacted, effective or amended and from its effective date. A
    proposed or announced policy is never treated as in force."""
    if event["event_type"] != "policy" or event["stage"] not in IN_FORCE:
        return False
    eff = event["effective_on"]
    return eff is None or eff <= valid_at


def _events(
    current: list[dict[str, Any]], history: list[dict[str, Any]], point: Point
) -> dict[str, Any]:
    stages: dict[str, list[dict[str, Any]]] = {}
    for h in sorted(history, key=lambda h: (h["published_at"], h["version_id"])):
        stages.setdefault(h["event_key"], []).append(
            {"stage": h["stage"], "published_at": h["published_at"].isoformat()}
        )
    items = []
    for e in sorted(current, key=lambda e: e["published_at"], reverse=True):
        review = (e["review_decision"] or "awaiting_review") if e["material"] else "not_required"
        verified = _verified(e, point)
        items.append(
            {
                "version_id": e["version_id"],
                "event_key": e["event_key"],
                "title": e["title"],
                "event_type": e["event_type"],
                "stage": e["stage"],
                "in_force": in_force(e, point.valid_at),
                "published_at": e["published_at"].isoformat(),
                "effective_on": e["effective_on"].isoformat() if e["effective_on"] else None,
                "ingested_at": e["ingested_at"].isoformat(),
                "issuer_key": e["issuer_key"],
                "impact": {
                    "direction": e["impact_direction"],
                    "mechanism": e["impact_mechanism"],
                    "horizon": e["impact_horizon"],
                    "confidence": e["impact_confidence"],
                    "counterevidence": e["counterevidence"],
                    "label": "Hypothesis for review, not a measured market impact.",
                },
                "material": e["material"],
                "review": review,
                "source": e["source_name"],
                "synthetic": e["source_synthetic"],
                "usable": verified
                and review in ("approved", "not_required")
                and e["stage"] != "withdrawn",
                "stages": stages.get(e["event_key"], []),
            }
        )
    return {
        "status": "empty" if not items else "ok",
        "awaiting_review": sum(1 for i in items if i["review"] == "awaiting_review"),
        "items": items,
    }


def sentiment_index_bps(positive: int, negative: int, classified: int) -> int | None:
    if classified <= 0:
        return None
    raw = Decimal(positive - negative) * 10000 / Decimal(classified)
    return int(raw.quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def _sentiment(row: dict[str, Any] | None, point: Point) -> dict[str, Any]:
    if row is None:
        return {"status": "none", "label": SENTIMENT_LABEL}
    classified = row["positive"] + row["neutral"] + row["negative"]
    minimum = POLICY["min_sentiment_sample"]
    stale = (point.valid_at - row["window_end"]).days > POLICY["sentiment_stale_days"]
    suppressed = classified < minimum
    status = (
        "blocked"
        if not _verified(row, point)
        else "suppressed"
        if suppressed
        else "stale"
        if stale
        else "ok"
    )
    return {
        "status": status,
        "window_start": row["window_start"].isoformat(),
        "window_end": row["window_end"].isoformat(),
        "classified": classified,
        "minimum_sample": minimum,
        "positive": row["positive"],
        "neutral": row["neutral"],
        "negative": row["negative"],
        "unclassified": row["unclassified"],
        "distinct_sources": row["distinct_sources"],
        "spam_removed": row["spam_removed"],
        "languages": list(row["languages"]),
        "language_coverage_bps": row["language_coverage_bps"],
        "index_bps": None
        if suppressed
        else sentiment_index_bps(row["positive"], row["negative"], classified),
        "source": row["source_name"],
        "synthetic": row["source_synthetic"],
        "label": SENTIMENT_LABEL,
    }


def build(
    *,
    sector: dict[str, Any],
    point: Point,
    metrics: list[dict[str, Any]],
    events: list[dict[str, Any]],
    event_history: list[dict[str, Any]],
    sentiment: dict[str, Any] | None,
) -> dict[str, Any]:
    history = [m for m in metrics if m["kind"] == "historical"]
    forecasts = [m for m in metrics if m["kind"] == "forecast"]
    assumptions = [m for m in metrics if m["kind"] == "assumption"]
    sections = {
        "historical": _series(history, point),
        "forecasts": _projections(forecasts, history, point),
        "assumptions": _projections(assumptions, history, point),
        "events": _events(events, event_history, point),
        "sentiment": _sentiment(sentiment, point),
    }
    synthetic = sector["synthetic"] or any(
        r["source_synthetic"] for r in [*metrics, *events] + ([sentiment] if sentiment else [])
    )
    return {
        "sector_key": sector["sector_key"],
        "name": sector["name"],
        "valid_at": point.valid_at.isoformat(),
        "known_at": point.known_at.isoformat(),
        "synthetic": synthetic,
        **sections,
        "flags": sorted(
            f"{name}_{s['status']}"
            for name, s in sections.items()
            if s["status"] in ("stale", "blocked", "suppressed")
        ),
        "policy": {**POLICY, "basis": "illustrative, uncalibrated"},
        "inputs": {
            "metric_versions": sorted(m["version_id"] for m in metrics),
            "event_versions": sorted(e["version_id"] for e in events),
            "sentiment_window": sentiment["window_id"] if sentiment else None,
        },
    }
