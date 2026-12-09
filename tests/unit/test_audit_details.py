"""Audit details echo untrusted input; NUL characters (which PostgreSQL jsonb rejects) must not
turn a denied or rate-limited request into a 500. Found by the contract fuzzer on a 429."""

from __future__ import annotations

import json

from app.audit.recorder import _dumps


def test_nul_characters_are_replaced_everywhere() -> None:
    out = json.loads(_dumps({"args": {"customer_id": "\x00", "list": ["a\x00b"]}, "k\x00": 1}))
    assert out == {"args": {"customer_id": "�", "list": ["a�b"]}, "k�": 1}
    assert "\\u0000" not in _dumps({"x": "\x00"})
    assert json.loads(_dumps(None)) == {}
