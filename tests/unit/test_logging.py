from __future__ import annotations

import json

import pytest

from app.core.logging import REDACTED, configure_logging, get_logger, request_id_var


def _last_json(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    out = capsys.readouterr().out.strip().splitlines()
    return json.loads(out[-1])  # type: ignore[no-any-return]


def test_logs_are_json_with_request_id(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    token = request_id_var.set("req-12345678")
    try:
        get_logger("t").info("something_happened", count=3)
    finally:
        request_id_var.reset(token)
    record = _last_json(capsys)
    assert record["event"] == "something_happened"
    assert record["request_id"] == "req-12345678"
    assert record["count"] == 3
    assert record["level"] == "info"


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "session_token",
        "cookie",
        "authorization",
        "csrf",
        "payload",
        "email",
        "display_name",
        "username",
        "name",
        "phone",
    ],
)
def test_logs_redact_sensitive_fields(capsys: pytest.CaptureFixture[str], key: str) -> None:
    configure_logging("INFO")
    get_logger("t").info("evt", **{key: "SENSITIVE-VALUE"})
    record = _last_json(capsys)
    assert record[key] == REDACTED
    assert "SENSITIVE-VALUE" not in json.dumps(record)


def test_nested_redaction(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    get_logger("t").info("evt", context={"password": "x1", "ok": 1})
    record = _last_json(capsys)
    assert record["context"] == {"password": REDACTED, "ok": 1}
