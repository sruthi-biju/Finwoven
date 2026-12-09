"""Phase 5D: knowledge scoring, awareness gain, interest transitions and informed choice
(WEALTH-05, handbook §18.8 and §18.12 "Education")."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.education import content as ed
from app.education import metrics as m

T0 = datetime(2026, 11, 1, tzinfo=UTC)


def _t(days: int) -> datetime:
    return T0 + timedelta(days=days)


def test_handbook_example_pre_4_of_10_post_8_of_10_is_plus_40_points() -> None:
    att = [m.Attempt("p1", "pre", 10, 10, 4, _t(0)), m.Attempt("p1", "post", 10, 10, 8, _t(5))]
    out = m.awareness(att)
    assert out["paired_n"] == 1
    assert out["mean_pre_points"] == "40.00"
    assert out["mean_post_points"] == "80.00"
    assert out["mean_gain_points"] == "40.00"
    assert m.points(4000) == "40.00" and m.points(-1250) == "-12.50"


def test_missing_answers_are_not_scored_as_zero() -> None:
    assert m.score_bps(0, 0) is None
    assert m.score_bps(3, 5) == 6000  # 3 of 5 answered, not 3 of 7
    att = [
        m.Attempt("p1", "pre", 7, 0, 0, _t(0)),  # nothing answered
        m.Attempt("p1", "post", 7, 7, 7, _t(3)),
        m.Attempt("p2", "pre", 7, 5, 3, _t(0)),  # incomplete but scored
        m.Attempt("p2", "post", 7, 7, 6, _t(3)),
    ]
    out = m.awareness(att)
    assert out["paired_n"] == 1  # p1 has no pre score, so it is not averaged in as 0
    assert out["paired_unscored"] == 1
    assert out["paired_incomplete"] == 2


def test_only_paired_customers_count_and_missingness_is_reported() -> None:
    att = [
        m.Attempt("pre_only", "pre", 7, 7, 2, _t(0)),
        m.Attempt("post_only", "post", 7, 7, 6, _t(0)),
        # A pre after the post does not pair with it.
        m.Attempt("late", "post", 7, 7, 6, _t(0)),
        m.Attempt("late", "pre", 7, 7, 1, _t(1)),
    ]
    out = m.awareness(att)
    assert out["paired_n"] == 0 and out["mean_gain_points"] is None
    assert out["pre_only"] == 1 and out["post_only"] == 2


def test_interest_transitions_first_to_latest() -> None:
    rows = [
        ("p1", "renewables", "unsure", _t(0)),
        ("p1", "renewables", "interested", _t(4)),
        ("p2", "renewables", "interested", _t(0)),
        ("p2", "renewables", "not_interested", _t(2)),
        ("p3", "cyber", "unsure", _t(1)),
    ]
    assert m.interest_transitions(rows) == {
        "interested->not_interested": 1,
        "unsure->interested": 1,
        "unsure->unsure": 1,
    }


def test_no_action_counts_as_an_informed_choice() -> None:
    att = [
        m.Attempt("a", "post", 7, 7, 5, _t(1)),
        m.Attempt("b", "post", 7, 7, 3, _t(1)),
        m.Attempt("c", "post", 7, 4, 3, _t(1)),  # incomplete check
        m.Attempt("d", "post", 7, 7, 7, _t(9)),  # check after the choice
    ]
    ch = [
        m.Choice("a", "no_action", True, _t(2)),
        m.Choice("b", "discuss_with_adviser", True, _t(2)),
        m.Choice("c", "keep_saving", True, _t(2)),
        m.Choice("d", "defer", True, _t(2)),
        m.Choice("e", "decline", True, _t(2)),  # never educated: not in the denominator
    ]
    out = m.informed_choice(att, ch, educated={"a", "b", "c", "d"})
    assert out["denominator"] == 4
    assert out["numerator"] == 2  # a (no action) and b
    assert out["rate_bps"] == 5000
    assert out["choice_mix"]["no_action"] == 1 and out["choice_mix"]["decline"] == 0


def test_small_cells_are_suppressed() -> None:
    report = {"paired_n": 3, "pre_only": 1, "mean_gain_points": "10.00"}
    assert m.suppress(report, n=3, min_cell=5) == {
        "paired_n": None,
        "pre_only": None,
        "mean_gain_points": None,
    }
    big = {"denominator": 20, "numerator": 2, "rate_bps": 1000, "choice_mix": {"no_action": 9}}
    out = m.suppress(big, n=20, min_cell=5)
    assert out["numerator"] is None and out["denominator"] == 20
    assert out["choice_mix"]["no_action"] == 9


def test_forms_are_equivalent_in_shape_and_score_server_side() -> None:
    a, b = ed.form_definition("A"), ed.form_definition("B")
    assert list(a["questions"]) == list(b["questions"]) == list(ed.TOPICS)
    for q in (*a["questions"].values(), *b["questions"].values()):
        assert len(q["options"]) == 3 and q["correct"] in q["options"]
    public = ed.public_form(a)
    assert all("correct" not in q for q in public["questions"].values())
    right = {k: q["correct"] for k, q in a["questions"].items()}
    assert ed.score(a, right) == (7, 7, 7)
    assert ed.score(a, {"inflation": "more"}) == (7, 1, 0)
    assert ed.validate_answers(a, {"nope": "x", "fees": "zz"}) == [
        "unknown question nope",
        "unknown option for fees",
    ]


def test_cards_are_balanced_and_cover_every_topic() -> None:
    assert set(ed.CARDS) == set(ed.TOPICS)
    for card in ed.CARDS.values():
        body = card["body"]
        assert set(body) == {"what", "why", "upside", "downside", "uncertainty"}
        text = " ".join(body.values()).lower()
        for pressure in ("guaranteed return", "act now", "don't miss", "limited time"):
            assert pressure not in text
