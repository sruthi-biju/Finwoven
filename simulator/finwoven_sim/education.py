"""Synthetic education journeys (Phase 5D, handbook §18.7 steps 2-5).

For each consented fact-find customer, drawn independently of any personal attribute:
- some opt out of education (no session or check afterwards; a choice may still be recorded);
- a session covering two to four approved topic cards;
- a pre-check on form A (some skip questions, so the check is incomplete) and, for most, a
  post-check on form B a few days later (some never take it);
- a documented voluntary choice: no action, keep saving, defer, decline or discuss with an
  adviser, with no action as common as the others.

Answers are drawn from a per-customer knowledge level that rises modestly between checks; this
is a test fixture for the metrics, not a model of how people learn, and it says nothing about
whether education causes anything. Ground truth goes to sim_truth.education_truth (migrator
only). Runs as the migrator in one transaction; skipped when simulator sessions already exist.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

CHOICES = ("no_action", "keep_saving", "defer", "decline", "discuss_with_adviser")


@dataclass
class EducationResult:
    created: bool
    customers: int = 0
    sessions: int = 0
    attempts: int = 0
    choices: int = 0
    defects: dict[str, int] = field(default_factory=dict)


def _answers(
    rng: np.random.Generator, questions: dict[str, Any], p_right: float, skip: int
) -> dict[str, str]:
    keys = list(questions)
    skipped = set(rng.choice(len(keys), size=skip, replace=False).tolist()) if skip else set()
    out = {}
    for i, k in enumerate(keys):
        if i in skipped:
            continue
        q = questions[k]
        if rng.random() < p_right:
            out[k] = q["correct"]
        else:
            wrong = [o for o in q["options"] if o != q["correct"]]
            out[k] = wrong[int(rng.integers(0, len(wrong)))]
    return out


def _choice(conn: Any, inst: Any, party: Any, rng: np.random.Generator, at: datetime) -> str:
    choice = CHOICES[int(rng.integers(0, len(CHOICES)))]
    conn.execute(
        "INSERT INTO wealth_choice (institution_id, party_id, choice, voluntary_confirmed,"
        " source, recorded_at) VALUES (%s, %s, %s, true, 'simulator', %s)",
        (inst, party, choice, at),
    )
    return choice


def _journey(  # noqa: PLR0917 - one customer's synthetic journey
    conn: Any,
    rng: np.random.Generator,
    inst: Any,
    party: Any,
    content: list[int],
    forms: dict[str, tuple[int, dict[str, Any]]],
    now: datetime,
    result: EducationResult,
) -> dict[str, Any]:
    import json

    from app.education.content import score

    truth: dict[str, Any] = {"pre": None, "post": None, "defects": [], "choice": None}
    start = now - timedelta(days=int(rng.integers(20, 60)))
    level = float(rng.uniform(0.3, 0.7))
    if rng.random() < 0.12:
        conn.execute(
            "INSERT INTO education_preference (institution_id, party_id, status, source,"
            " recorded_at) VALUES (%s, %s, 'opted_out', 'simulator', %s)",
            (inst, party, start),
        )
        truth["defects"].append("opted_out")
        truth["choice"] = _choice(conn, inst, party, rng, start + timedelta(days=1))
        result.choices += 1
        return truth
    picked = rng.choice(len(content), size=int(rng.integers(2, 5)), replace=False)
    conn.execute(
        "INSERT INTO education_session (institution_id, party_id, content_ids, source,"
        " recorded_at) VALUES (%s, %s, %s, 'simulator', %s)",
        (inst, party, sorted(content[int(i)] for i in picked), start),
    )
    result.sessions += 1
    skip = int(rng.integers(1, 3)) if rng.random() < 0.15 else 0
    if skip:
        truth["defects"].append("incomplete_pre")
    plan = [("pre", "A", level, skip, start - timedelta(hours=1))]
    if rng.random() < 0.8:
        plan.append(("post", "B", min(level + 0.15, 0.95), 0, start + timedelta(days=3)))
    else:
        truth["defects"].append("no_post_check")
    for phase, variant, p_right, n_skip, at in plan:
        form_id, definition = forms[variant]
        answers = _answers(rng, definition["questions"], p_right, n_skip)
        total, answered, correct = score(definition, answers)
        truth[phase] = correct
        conn.execute(
            "INSERT INTO knowledge_attempt (institution_id, party_id, form_id, phase, answers,"
            " total, answered, correct, source, recorded_at) VALUES (%s, %s, %s, %s, %s, %s,"
            " %s, %s, 'simulator', %s)",
            (
                inst,
                party,
                form_id,
                phase,
                json.dumps(answers, sort_keys=True),
                total,
                answered,
                correct,
                at,
            ),
        )
        result.attempts += 1
    if rng.random() < 0.85:
        truth["choice"] = _choice(conn, inst, party, rng, start + timedelta(days=5))
        result.choices += 1
    else:
        truth["defects"].append("no_choice_yet")
    return truth


def simulate_education(conn: Any, inst: Any, seed: int = 42) -> EducationResult:
    rng = np.random.default_rng([seed, 97])
    now = datetime.now(UTC)
    result = EducationResult(created=True)
    defects: dict[str, int] = {}
    with conn.transaction():
        if conn.execute(
            "SELECT 1 FROM education_session WHERE institution_id = %s AND source = 'simulator'"
            " LIMIT 1",
            (inst,),
        ).fetchone():
            return EducationResult(created=False)
        content = [
            r[0]
            for r in conn.execute(
                "SELECT content_id FROM education_content WHERE institution_id = %s"
                " AND status = 'approved' ORDER BY topic",
                (inst,),
            ).fetchall()
        ]
        forms: dict[str, tuple[int, dict[str, Any]]] = {
            r[1]: (r[0], r[2])
            for r in conn.execute(
                "SELECT form_id, variant, definition FROM knowledge_form"
                " WHERE institution_id = %s AND status <> 'retired' ORDER BY version",
                (inst,),
            ).fetchall()
        }
        if not content or "A" not in forms or "B" not in forms:
            return EducationResult(created=False)
        parties = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT party_id FROM wealth_consent WHERE institution_id = %s"
                " AND status = 'granted' AND system_to IS NULL AND valid_to IS NULL"
                " ORDER BY party_id",
                (inst,),
            ).fetchall()
        ]
        for party in parties:
            result.customers += 1
            truth = _journey(conn, rng, inst, party, content, forms, now, result)
            conn.execute(
                "INSERT INTO sim_truth.education_truth (institution_id, party_id, seed,"
                " pre_correct, post_correct, defects, choice) VALUES (%s, %s, %s, %s, %s, %s,"
                " %s)",
                (inst, party, seed, truth["pre"], truth["post"], truth["defects"], truth["choice"]),
            )
            for d in truth["defects"]:
                defects[d] = defects.get(d, 0) + 1
    result.defects = defects
    return result
