"""Assistant gap log (Phase 4 S9b): redaction, grouping key and nearest tools are deterministic,
and only questions no approved tool fits count as gaps."""

from __future__ import annotations

from app.assistant.gaps import nearest_tools, question_key, redact
from app.assistant.service import is_unsupported


def test_redaction_removes_identifiers_numbers_contacts_and_names() -> None:
    q = (
        "What is the mortgage rate for cif0000012 Asha Verma, ph +91 98765 43210, "
        "mail asha.v@example.test, see https://x.example/a and ACC-00991? Ask Rohan about EMI."
    )
    out, n = redact(q, "CIF0000012", {"asha", "verma"})
    for leaked in ("0000012", "Asha", "Verma", "98765", "example", "00991", "Rohan", "https"):
        assert leaked.lower() not in out.lower(), (leaked, out)
    assert "[customer]" in out and "[name]" in out and "[number]" in out
    assert "[email]" in out and "[link]" in out and "[id]" in out
    assert "EMI" in out and out.startswith("What is the mortgage rate")
    assert n >= 8


def test_redaction_keeps_ordinary_lowercase_questions_and_caps_length() -> None:
    out, n = redact("can it show the mortgage rate history?", "CIF1", set())
    assert out == "can it show the mortgage rate history?" and n == 0
    long, _ = redact("word " * 200, "", set())
    assert len(long) <= 300


def test_question_key_groups_wordings() -> None:
    a, _ = redact("Mortgage rate history for CIF0000012?", "CIF0000012", set())
    b, _ = redact("mortgage rate history for CIF0000077!!", "CIF0000077", set())
    c, _ = redact("Mortgage rate history for this customer", "CIF0000012", set())
    assert question_key(a) == question_key(b) == question_key(c)
    assert question_key(a) == "mortgage rate history for [customer]"


def test_nearest_tools_by_shared_words() -> None:
    assert nearest_tools("mortgage rate history") == []
    near = nearest_tools("show the card transactions summary by month")
    assert near and near[0] == "get_transactions_summary" and len(near) <= 3


def test_only_unsupported_questions_are_gaps() -> None:
    assert is_unsupported("What is the mortgage rate history?")
    assert not is_unsupported("Summarise this customer")  # a tool fits
    assert not is_unsupported("Will this customer leave?")  # a policy decline, not a gap
    assert not is_unsupported("Send them an email")  # never an action, not a gap
