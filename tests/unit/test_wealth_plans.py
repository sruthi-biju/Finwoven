"""Phase 5E plan rules (pure): fingerprint and staleness, review and outcome gates, and
deterministic meeting questions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.wealth import plans

NOW = datetime(2026, 12, 9, tzinfo=UTC)
INPUTS = {
    "families": {"equity": "READY", "pre_ipo": "NOT_READY"},
    "allocation_policy_id": 3,
    "goal_version": 7,
    "terms_versions": {"a": 1},
    "exposure_versions": {"a": 2},
    "sector_flags": {},
    "interest_feedback": [1, 2],
    "readiness": {"consent_version": 1, "fact_versions": [4, 5], "policy_id": 2, "stress": 9},
}


def test_fingerprint_ignores_interest_and_normalises() -> None:
    a = plans.fingerprint(INPUTS)
    b = plans.fingerprint(
        {
            **INPUTS,
            "interest_feedback": [3],
            "readiness": {**INPUTS["readiness"], "stress": 10, "fact_versions": (4, 5)},
        }
    )
    assert a == b
    assert "interest_feedback" not in a and "stress" not in a["readiness"]


def test_staleness_reasons() -> None:
    fp = plans.fingerprint(INPUTS)
    assert plans.staleness(fp, fp, NOW, NOW) == []
    changed = plans.fingerprint({**INPUTS, "goal_version": 8})
    assert plans.staleness(fp, changed, NOW, NOW) == ["changed:goal_version"]
    old = NOW - timedelta(days=plans.MAX_AGE_DAYS + 1)
    assert plans.staleness(fp, fp, old, NOW) == ["older_than_policy_window"]
    assert "changed:readiness" in plans.staleness(fp, {}, NOW, NOW)


def test_review_and_outcome_gates() -> None:
    assert plans.can_review("submitted", []) is None
    assert plans.can_review("draft", []) is not None
    assert plans.can_review("submitted", ["changed:families"]) is not None
    assert plans.can_record_outcome("draft", [], "declined") is not None
    assert plans.can_record_outcome("submitted", [], "no_action") is None
    assert plans.can_record_outcome("submitted", [], "accepted") is not None
    assert plans.can_record_outcome("rejected", [], "complaint") is None
    assert plans.can_record_outcome("approved", ["older_than_policy_window"], "accepted")
    assert plans.can_record_outcome("approved", [], "accepted") is None


def test_questions_are_deterministic_and_never_push() -> None:
    q = plans.questions(
        scenario={"reasons": ["loss_budget_applied"]},
        missed_topics=["fees", "unknown"],
        interests={"tech": "unsure", "bank": "interested"},
    )
    assert plans.TOPIC_QUESTION["fees"] in q
    assert any("reduced to fit the loss" in x for x in q)
    assert any("unsure about: tech" in x and "do not push" in x for x in q)
    assert q == plans.questions(
        scenario={"reasons": ["loss_budget_applied"]},
        missed_topics=["fees", "unknown"],
        interests={"tech": "unsure", "bank": "interested"},
    )


def test_plan_outcomes_use_latest_outcome_per_plan() -> None:
    from app.education import metrics as m

    t = NOW
    report = m.plan_outcomes(
        [(1, "approved"), (2, "approved"), (3, "rejected"), (4, "submitted"), (5, "withdrawn")],
        [
            (1, "declined", t),
            (1, "accepted", t + timedelta(days=1)),
            (2, "complaint", t),
            (3, "no_action", t),
            (99, "accepted", t),  # not a visible plan: ignored
        ],
    )
    assert report["plans"] == 5 and report["approved"] == 2 and report["rejected"] == 1
    assert report["approval_rate_bps"] == 6667
    assert report["with_outcome"] == 3
    assert (report["accepted"], report["declined"], report["complaint"]) == (1, 0, 1)
    assert report["approved_uptake_bps"] == 5000
    assert report["complaint_rate_bps"] == 3333
    empty = m.plan_outcomes([], [])
    assert empty["approval_rate_bps"] is None and empty["approved_uptake_bps"] is None
    hidden = m.suppress(report, n=report["plans"], min_cell=10)
    assert hidden["plans"] is None and hidden["approved_uptake_bps"] is None
