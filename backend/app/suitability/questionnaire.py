"""Illustrative risk questionnaire v1 (plan choice P1, handbook §18.4).

Balanced gain/loss scenarios: reaction to a 10%, 20% and 35% fall, whether the money may be
needed during a downturn, and whether an uncertain gain justifies the stated loss. Downside comes
first. Product-family knowledge and experience are self-reported here, never inferred from
education or occupation. This version is ILLUSTRATIVE and NOT VALIDATED: its willingness band is
shown as unvalidated until an approved, tested version replaces it.
"""

from __future__ import annotations

from typing import Any

from app.suitability.engine import FAMILIES

_REACTION = {
    "sell_all": {"label": "Sell everything to stop further loss", "score": 0},
    "sell_some": {"label": "Sell some of it", "score": 1},
    "hold": {"label": "Hold and wait", "score": 2},
    "add_more": {"label": "Add more while prices are lower", "score": 3},
}
_KNOWLEDGE = {
    "none": {"label": "I have not used it and do not know how it works", "score": 0},
    "basic": {"label": "I understand the basics (risks, fees, how to exit)", "score": 1},
    "good": {"label": "I have used it and understand its risks well", "score": 2},
}
FAMILY_LABEL = {
    "deposits": "Fixed and recurring deposits",
    "debt_funds": "Debt mutual funds",
    "hybrid_funds": "Hybrid mutual funds",
    "equity_funds": "Equity mutual funds",
    "etfs": "Exchange-traded funds (ETFs)",
    "direct_equity": "Shares bought directly",
    "ipo": "Initial public offerings (IPOs)",
    "pre_ipo": "Pre-IPO or unlisted shares",
}


def definition_v1() -> dict[str, Any]:
    questions: dict[str, Any] = {
        "loss_10": {
            "text": "Your investment falls 10% in a year. What would you most likely do?",
            "options": _REACTION,
        },
        "loss_20": {
            "text": "It falls 20% in a year. What would you most likely do?",
            "options": _REACTION,
        },
        "loss_35": {
            "text": "It falls 35% and may take several years to recover. What would you do?",
            "options": _REACTION,
        },
        "funds_needed_in_downturn": {
            "text": "Might you need this money during a market downturn?",
            "options": {
                "yes": {"label": "Yes, quite possibly", "score": 0},
                "maybe": {"label": "Possibly", "score": 1},
                "no": {"label": "No, I would not need it", "score": 2},
            },
        },
        "gain_vs_loss": {
            "text": (
                "An investment could gain 15% or lose 15% over a year, with no guarantee either"
                " way. Is that trade-off acceptable to you?"
            ),
            "options": {
                "no": {"label": "No", "score": 0},
                "unsure": {"label": "Not sure", "score": 1},
                "yes": {"label": "Yes", "score": 2},
            },
        },
    }
    for family in FAMILIES:
        questions[f"knowledge_{family}"] = {
            "text": f"{FAMILY_LABEL[family]}: how well do you know them?",
            "options": _KNOWLEDGE,
        }
    return {
        "title": "Risk and knowledge questionnaire (illustrative, not validated)",
        "questions": questions,
        "willingness": {
            "questions": [
                "loss_10",
                "loss_20",
                "loss_35",
                "funds_needed_in_downturn",
                "gain_vs_loss",
            ],
            # Score range 0-13; bands are illustrative cut-offs, not a validated scale.
            "bands": {"moderate": 5, "high": 10},
        },
    }
