"""Identity match keys and rules (owner decision D1; handbook §4: no name-only merges)."""

from __future__ import annotations

import uuid

import pytest

from app.identity.matching import PartyKeys, decide
from app.identity.tokens import IdentityAttributeError, Tokenizer

INST = uuid.UUID("00000000-0000-0000-0000-000000000001")
TOK = Tokenizer("k" * 32)


def keys(**attrs: str) -> dict[str, bytes]:
    return {k: bytes.fromhex(TOK.token(INST, k, v)) for k, v in attrs.items()}  # type: ignore[arg-type]


A = uuid.UUID(int=1)
B = uuid.UUID(int=2)
ALICE = keys(national_id="SYN000000001", date_of_birth="1980-01-02", mobile="+999 1234567890")
LOOKALIKE = keys(national_id="SYN000000002", date_of_birth="1980-01-02", mobile="+9990000000000")


def test_tokens_normalize_and_are_scoped() -> None:
    assert TOK.token(INST, "mobile", "+999 (123) 456-7890") == TOK.token(
        INST, "mobile", "9991234567890"
    )
    assert TOK.token(INST, "national_id", "syn-000000001") == TOK.token(
        INST, "national_id", "SYN000000001"
    )
    other = uuid.UUID(int=99)
    assert TOK.token(INST, "national_id", "SYN000000001") != TOK.token(
        other, "national_id", "SYN000000001"
    )
    assert Tokenizer("x" * 32).token(INST, "mobile", "99912345678") != TOK.token(
        INST, "mobile", "99912345678"
    )


@pytest.mark.parametrize(
    ("kind", "value"),
    [("national_id", "123456789"), ("date_of_birth", "02/01/1980"), ("mobile", "12ab")],
)
def test_invalid_attributes_are_refused_without_echoing_the_value(kind: str, value: str) -> None:
    with pytest.raises(IdentityAttributeError) as info:
        TOK.token(INST, kind, value)  # type: ignore[arg-type]
    assert value not in str(info.value)


def test_payload_tokenization_drops_raw_values() -> None:
    payload = {
        "party_key": "CIF1",
        "identity": {"national_id": "SYN000000001", "mobile": "+99912345678"},
    }
    out = TOK.tokenize_payload(INST, payload)
    assert "identity" not in out and set(out["identity_tokens"]) == {"national_id", "mobile"}
    with pytest.raises(IdentityAttributeError):
        TOK.tokenize_payload(INST, {"identity": {"name": "x"}})
    with pytest.raises(ValueError, match="at least 32"):
        Tokenizer("short")


def test_r1_exact_id_and_dob_auto_links() -> None:
    d = decide(ALICE, [PartyKeys(A, dict(ALICE)), PartyKeys(B, dict(LOOKALIKE))])
    assert (d.outcome, d.rule, d.party_id) == ("auto_link", "R1_national_id_and_dob", A)


def test_lookalike_with_same_dob_is_never_linked() -> None:
    """Same name and birth date, different ID and mobile: not even a candidate."""
    d = decide(LOOKALIKE, [PartyKeys(A, dict(ALICE))])
    assert d.outcome == "none"


def test_id_with_different_dob_goes_to_review() -> None:
    subject = {**ALICE, **keys(date_of_birth="1981-01-02")}
    d = decide(subject, [PartyKeys(A, dict(ALICE))])
    assert (d.outcome, d.rule) == ("review", "R2_national_id_dob_differs")


def test_dob_and_mobile_without_id_go_to_review() -> None:
    subject = {k: v for k, v in ALICE.items() if k != "national_id"}
    d = decide(subject, [PartyKeys(A, dict(ALICE)), PartyKeys(B, dict(LOOKALIKE))])
    assert (d.outcome, d.rule, d.party_ids) == ("review", "R3_dob_and_mobile", (A,))
    only_dob = {"date_of_birth": ALICE["date_of_birth"]}
    assert decide(only_dob, [PartyKeys(A, dict(ALICE))]).outcome == "none"


def test_two_parties_with_the_same_id_and_dob_are_ambiguous() -> None:
    d = decide(ALICE, [PartyKeys(A, dict(ALICE)), PartyKeys(B, dict(ALICE))])
    assert (d.outcome, d.rule, d.party_id) == ("review", "R1_ambiguous", None)
    assert d.party_ids == (A, B)
