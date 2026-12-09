"""RM game plans (Phase 5E, WEALTH-06, handbook §18.7 step 6). Pure functions.

A plan is meeting material built from a stored, feasible allocation scenario: the discussion
objective, the evidence it rests on, questions to ask, fixed disclosures, products that stay
blocked and why, and the no-new-investment alternative. It is not advice: an adviser must
approve it (suitability, conflicts, terms, consent) before any regulated recommendation, and a
plan whose inputs changed, or that is older than MAX_AGE_DAYS, is stale and cannot be approved
or accepted. Nothing here orders, trades or contacts anyone.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

MAX_AGE_DAYS = 30  # plan choice F2, illustrative
CHECKS = ("suitability", "conflicts", "terms", "consent")
# Scenario inputs that make a plan stale when they change. Interest feedback only orders the
# discussion and the stress snapshot id changes with every insight refresh (its effect shows in
# the families), so neither is part of the fingerprint.
FINGERPRINT_KEYS = (
    "families",
    "allocation_policy_id",
    "goal_version",
    "terms_versions",
    "exposure_versions",
    "sector_flags",
)
READINESS_KEYS = (
    "consent_version",
    "fact_versions",
    "goal_versions",
    "questionnaire_response_version",
    "policy_id",
)
DISCLOSURES = (
    "This is an illustrative scenario from policy assumptions, not a forecast and not advice.",
    "Values can fall as well as rise; the stress loss shows one bad case, not the worst case.",
    "Fees are charged whether values rise or fall and are shown after fees.",
    "Some products take days to pay out or charge exit fees; the emergency reserve stays aside.",
    "Keeping the money where it is (no new investment) is a valid choice.",
    "An adviser must review suitability, conflicts, terms and consent before any recommendation.",
)
TOPIC_QUESTION = {
    "inflation": "Talk through how inflation affects what the money will buy by the goal date.",
    "compounding": "Check how growth and fees compound over the horizon.",
    "diversification": "Check the customer understands why the amount is spread across products.",
    "volatility": "Ask how the customer would feel if the value fell before the goal date.",
    "liquidity": "Confirm when the money could be needed and how quickly each product pays out.",
    "fees": "Go through the yearly and exit fees line by line.",
    "loss": "Ask whether the stress loss could be borne without changing other plans.",
}


def fingerprint(inputs: dict[str, Any]) -> dict[str, Any]:
    """What the plan depends on, from a scenario's stored inputs (or the same inputs now)."""
    readiness = inputs.get("readiness") or {}
    raw = {
        **{k: inputs.get(k) for k in FINGERPRINT_KEYS},
        "readiness": {k: readiness.get(k) for k in READINESS_KEYS},
    }
    # Normalise through JSON so values read back from jsonb compare equal to fresh ones.
    out: dict[str, Any] = json.loads(json.dumps(raw, default=str, sort_keys=True))
    return out


def staleness(
    stored: dict[str, Any], current: dict[str, Any], created_at: datetime, now: datetime
) -> list[str]:
    """Reasons the plan no longer reflects today's inputs; empty when it is current."""
    reasons = []
    for key in (*FINGERPRINT_KEYS, "readiness"):
        if stored.get(key) != current.get(key):
            reasons.append(f"changed:{key}")
    if now - created_at > timedelta(days=MAX_AGE_DAYS):
        reasons.append("older_than_policy_window")
    return reasons


def questions(
    *, scenario: dict[str, Any], missed_topics: list[str], interests: dict[str, str]
) -> list[str]:
    """Deterministic questions for the meeting, from what the scenario and the latest
    knowledge check show; no free text is generated."""
    out = [
        "Confirm the goal, its date and amount are still right.",
        "Confirm the money will not be needed before the goal date and the reserve stays aside.",
    ]
    out += [TOPIC_QUESTION[t] for t in missed_topics if t in TOPIC_QUESTION]
    if "loss_budget_applied" in scenario.get("reasons", []):
        out.append(
            "Explain that the risky share was reduced to fit the loss the customer can bear."
        )
    unsure = sorted(k for k, v in interests.items() if v == "unsure")
    if unsure:
        out.append(
            "The customer was unsure about: "
            + ", ".join(unsure)
            + ". Ask what they would want to know; do not push."
        )
    out.append("Ask whether the customer wants a follow-up, and record only what they agree to.")
    return out


def content(
    *,
    goal: dict[str, Any],
    scenario_id: int,
    scenario: dict[str, Any],
    readiness_result_id: int | None,
    blocked: list[dict[str, Any]],
    missed_topics: list[str],
    interests: dict[str, str],
    inputs: dict[str, Any],
) -> dict[str, Any]:
    """The plan body stored with the plan (meeting material, not advice)."""
    lines = [
        {
            "instrument_key": ln["instrument_key"],
            "name": ln["name"],
            "family": ln["family"],
            "weight_bps": ln["weight_bps"],
            "amount_minor": ln["amount_minor"],
        }
        for ln in scenario.get("lines", [])
    ]
    return {
        "objective": (
            f"Discuss an illustrative split for the goal '{goal['label']}' by"
            f" {goal['target_date']}, next to keeping the money where it is."
        ),
        "goal": {
            "goal_key": goal["goal_key"],
            "label": goal["label"],
            "target_date": str(goal["target_date"]),
            "target_amount_minor": goal["target_amount_minor"],
            "currency": goal["currency"],
        },
        "scenario": {
            "scenario_id": scenario_id,
            "amount_minor": scenario["amount_minor"],
            "currency": scenario["currency"],
            "horizon": scenario["horizon"],
            "lines": lines,
            "fees": scenario.get("fees"),
            "projections": scenario.get("projections"),
            "stress_loss_minor": scenario.get("stress_loss_minor"),
            "loss_budget_minor": scenario.get("loss_budget_minor"),
            "no_new_investment": scenario["no_new_investment"],
            "label": scenario["label"],
        },
        "evidence": {
            "scenario_id": scenario_id,
            "readiness_result_id": readiness_result_id,
            "allocation_policy_id": inputs.get("allocation_policy_id"),
            "suitability_policy_id": (inputs.get("readiness") or {}).get("policy_id"),
            "terms_versions": sorted(
                (inputs.get("terms_versions") or {}).get(ln["instrument_key"], 0) for ln in lines
            ),
            "sector_flags": inputs.get("sector_flags") or {},
        },
        "questions": questions(scenario=scenario, missed_topics=missed_topics, interests=interests),
        "disclosures": list(DISCLOSURES),
        "blocked": blocked,
        "label": "RM meeting plan for discussion; not advice until an adviser approves it.",
    }


def can_review(status: str, stale: list[str]) -> str | None:
    """Why the plan cannot be reviewed now, or None."""
    if status != "submitted":
        return "Only a submitted plan can be reviewed."
    if stale:
        return "The plan is stale; the RM must rebuild it from a new scenario."
    return None


def can_record_outcome(status: str, stale: list[str], outcome: str) -> str | None:
    """Why this outcome cannot be recorded now, or None. Accepting needs an approved, current
    plan; declining, no action, cancellation or a complaint can be recorded once submitted."""
    if status == "draft":
        return "Submit the plan before recording an outcome."
    if outcome == "accepted":
        if status != "approved":
            return "Only an adviser-approved plan can be accepted."
        if stale:
            return "The plan is stale; it cannot be accepted."
    return None
