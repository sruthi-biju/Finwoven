"""Illustrative neutral education cards and equivalent knowledge forms (plan choice E1).

Plain language, balanced (downside next to upside), no urgency, no product names, no promised
returns. Written for the synthetic demo and labelled ILLUSTRATIVE, NOT VALIDATED: a real
deployment needs content reviewed by the institution and forms tested for equivalence on people.

Forms A and B ask one question per topic with the same concept and difficulty, so a pre-check on
one and a post-check on the other measure change without repeating the same wording. The answer
key (`correct`) stays server-side; `public_form` strips it.
"""

from __future__ import annotations

from typing import Any

TOPICS = (
    "inflation",
    "compounding",
    "diversification",
    "volatility",
    "liquidity",
    "fees",
    "loss",
)
SEED_LABEL = "Illustrative content v1 (synthetic demo; not reviewed by an institution)"
FORM_STATUS = "illustrative"

CARDS: dict[str, dict[str, Any]] = {
    "inflation": {
        "title": "Inflation: what money can buy over time",
        "body": {
            "what": "Inflation is the general rise in prices. When it is 5% a year, something"
            " that costs 100 today costs about 105 next year.",
            "why": "Savings that grow more slowly than prices buy less later, even though the"
            " number in the account goes up.",
            "upside": "Some savings and investments have grown faster than inflation over long"
            " periods.",
            "downside": "Nothing guarantees growth above inflation; some years it is lower.",
            "uncertainty": "Future inflation is not known. Past rates are not a forecast.",
        },
    },
    "compounding": {
        "title": "Compounding: growth on growth",
        "body": {
            "what": "Compounding means returns are added to the amount and later returns are"
            " earned on that larger amount.",
            "why": "Over many years the effect can be large, which is why time matters for"
            " long goals.",
            "upside": "Small regular amounts can add up over long horizons.",
            "downside": "Compounding works on losses and fees too, not only on gains.",
            "uncertainty": "Examples with a fixed rate are illustrations; real returns vary year"
            " to year.",
        },
    },
    "diversification": {
        "title": "Diversification: not everything in one place",
        "body": {
            "what": "Spreading money across different companies, sectors and kinds of products"
            " so one bad outcome does not decide everything.",
            "why": "It can reduce how much any single company or sector can hurt you.",
            "upside": "A spread portfolio usually swings less than a single holding.",
            "downside": "It does not prevent losses when most markets fall together, and two"
            " funds can hold the same companies.",
            "uncertainty": "How much it helps depends on what is held, which changes over time.",
        },
    },
    "volatility": {
        "title": "Volatility: how much values move",
        "body": {
            "what": "Volatility is how much and how often a value goes up and down.",
            "why": "Higher volatility means a wider range of outcomes, including a lower value"
            " at the moment you need the money.",
            "upside": "Accepting some movement has historically been part of seeking growth"
            " over long horizons.",
            "downside": "A fall can take years to recover, and some never recover.",
            "uncertainty": "Past movement does not tell you exactly how values will move next.",
        },
    },
    "liquidity": {
        "title": "Liquidity: getting your money back when you need it",
        "body": {
            "what": "Liquidity is how quickly and cheaply you can turn something into cash.",
            "why": "Money you may need soon should be somewhere you can reach without a forced"
            " sale or a penalty.",
            "upside": "Money you will not need for a long time can be placed where it is harder"
            " to reach.",
            "downside": "Some products lock money in, charge exit fees, or take days to pay out.",
            "uncertainty": "In stressed markets selling can take longer or cost more than usual.",
        },
    },
    "fees": {
        "title": "Fees: the cost that is always there",
        "body": {
            "what": "Products charge entry, exit and yearly fees. Yearly fees are taken whether"
            " the value goes up or down.",
            "why": "A 1% yearly fee on 1,00,000 is about 1,000 every year, and the effect"
            " compounds.",
            "upside": "Comparing fees is one of the few things you can control.",
            "downside": "Higher fees do not mean better results.",
            "uncertainty": "Fee schedules can change; check the current terms before deciding.",
        },
    },
    "loss": {
        "title": "Loss: what could go wrong and how much you could bear",
        "body": {
            "what": "Investments can lose value. A 20% fall turns 1,00,000 into 80,000; it then"
            " needs a 25% rise to get back.",
            "why": "Knowing how much loss you could bear without harming your plans is as"
            " important as the hoped-for gain.",
            "upside": "Keeping an emergency reserve aside means a fall does not force a sale.",
            "downside": "Losses can be permanent, especially for single companies and unlisted"
            " shares.",
            "uncertainty": "No one can say in advance how large the next fall will be.",
        },
    },
}


def _q(text: str, options: dict[str, str], correct: str) -> dict[str, Any]:
    assert correct in options
    return {"text": text, "options": options, "correct": correct}


FORMS: dict[str, dict[str, Any]] = {
    "A": {
        "inflation": _q(
            "Prices rise 6% a year and your savings earn 4%. After a year, can your savings buy",
            {"more": "More than today", "same": "The same", "less": "Less than today"},
            "less",
        ),
        "compounding": _q(
            "10,000 earns 10% a year and the gains stay invested. After two years it is about",
            {"12000": "12,000", "12100": "12,100", "11000": "11,000"},
            "12100",
        ),
        "diversification": _q(
            "Which is usually riskier?",
            {
                "one": "Shares of one company",
                "fund": "A fund holding many companies",
                "same": "They carry the same risk",
            },
            "one",
        ),
        "volatility": _q(
            "A product that moves up and down a lot is",
            {
                "safe": "Safe for money needed next month",
                "wide": "More likely to be lower when you need the money",
                "fixed": "Guaranteed to end higher",
            },
            "wide",
        ),
        "liquidity": _q(
            "Money you may need within six months is best kept",
            {
                "locked": "In a product locked for three years",
                "reach": "Somewhere you can withdraw quickly without penalty",
                "shares": "In shares of one company",
            },
            "reach",
        ),
        "fees": _q(
            "A 2% yearly fee on a product that returns 6% before fees leaves you about",
            {"8": "8% a year", "6": "6% a year", "4": "4% a year"},
            "4",
        ),
        "loss": _q(
            "An investment falls 50%. To get back to where it started it must rise",
            {"50": "50%", "100": "100%", "25": "25%"},
            "100",
        ),
    },
    "B": {
        "inflation": _q(
            "Your account pays 3% a year while prices rise 5%. Over time, what you can buy",
            {"grows": "Grows", "same": "Stays the same", "shrinks": "Shrinks"},
            "shrinks",
        ),
        "compounding": _q(
            "20,000 earns 5% a year and the gains stay invested. After two years it is about",
            {"22000": "22,000", "22050": "22,050", "21000": "21,000"},
            "22050",
        ),
        "diversification": _q(
            "Spreading money across many companies and sectors usually",
            {
                "removes": "Removes all risk",
                "reduces": "Reduces the damage one company can do",
                "raises": "Raises the risk",
            },
            "reduces",
        ),
        "volatility": _q(
            "For money needed next month, a value that swings widely is",
            {
                "suited": "Well suited",
                "risky": "Risky, because it may be down when needed",
                "certain": "Certain to be higher",
            },
            "risky",
        ),
        "liquidity": _q(
            "A product that locks money for five years suits money you",
            {
                "soon": "Might need soon",
                "later": "Will not need for at least five years",
                "any": "Might need at any time",
            },
            "later",
        ),
        "fees": _q(
            "Before fees a product returns 7% a year and charges 1.5% a year. After fees it is",
            {"8.5": "8.5%", "7": "7%", "5.5": "5.5%"},
            "5.5",
        ),
        "loss": _q(
            "An investment falls 20%. To get back to where it started it must rise",
            {"20": "20%", "25": "25%", "15": "15%"},
            "25",
        ),
    },
}


def form_definition(variant: str) -> dict[str, Any]:
    return {
        "label": "Illustrative literacy check (not validated)",
        "questions": {topic: FORMS[variant][topic] for topic in TOPICS},
    }


def public_form(definition: dict[str, Any]) -> dict[str, Any]:
    """The form without its answer key."""
    return {
        "label": definition["label"],
        "questions": {
            k: {"text": q["text"], "options": q["options"]}
            for k, q in definition["questions"].items()
        },
    }


def score(definition: dict[str, Any], answers: dict[str, str]) -> tuple[int, int, int]:
    """(total, answered, correct). Unknown question keys or options are rejected by the caller;
    skipped questions count as unanswered, never as wrong."""
    questions = definition["questions"]
    total = len(questions)
    answered = sum(1 for k in questions if answers.get(k) is not None)
    correct = sum(1 for k, q in questions.items() if answers.get(k) == q["correct"])
    return total, answered, correct


def validate_answers(definition: dict[str, Any], answers: dict[str, str]) -> list[str]:
    problems = []
    questions = definition["questions"]
    for k, v in answers.items():
        if k not in questions:
            problems.append(f"unknown question {k}")
        elif v not in questions[k]["options"]:
            problems.append(f"unknown option for {k}")
    return problems
