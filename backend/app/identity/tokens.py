"""Keyed hashes of identity attributes (owner decision D1, 2026-12-09).

Source feeds may carry a synthetic national ID token, date of birth and mobile number. They are
normalized and replaced by HMAC-SHA256 match keys at the landing boundary, so raw values never
reach PostgreSQL, Neo4j, logs or prompts. Keys are bound to the institution and the attribute
kind, so the same value in two institutions or two attribute kinds never compares equal.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from collections.abc import Mapping
from datetime import date
from typing import Any, Final, Literal

KeyKind = Literal["national_id", "date_of_birth", "mobile"]
KINDS: Final[tuple[KeyKind, ...]] = ("national_id", "date_of_birth", "mobile")
RAW_FIELD: Final = "identity"
TOKEN_FIELD: Final = "identity_tokens"  # noqa: S105 - a field name, not a secret

_NATIONAL_ID = re.compile(r"^SYN[0-9]{9}$")
_MOBILE_DIGITS = re.compile(r"^[0-9]{8,15}$")


class IdentityAttributeError(ValueError):
    """An identity attribute failed validation (the message never contains the value)."""


def normalize(kind: KeyKind, value: object) -> str:
    if not isinstance(value, str):
        raise IdentityAttributeError(f"{kind} must be a string")
    text = value.strip()
    if kind == "national_id":
        text = text.upper().replace(" ", "").replace("-", "")
        if not _NATIONAL_ID.match(text):
            raise IdentityAttributeError("national_id must be a synthetic SYN######### token")
        return text
    if kind == "date_of_birth":
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            raise IdentityAttributeError("date_of_birth must be an ISO date") from None
    digits = re.sub(r"[\s().+-]", "", text)
    if not _MOBILE_DIGITS.match(digits):
        raise IdentityAttributeError("mobile must have 8 to 15 digits")
    return digits


class Tokenizer:
    def __init__(self, secret: str) -> None:
        if len(secret) < 32:
            raise ValueError("FINWOVEN_MATCH_KEY_SECRET must be at least 32 characters")
        self._key = secret.encode("utf-8")

    def token(self, institution_id: uuid.UUID, kind: KeyKind, value: object) -> str:
        message = f"{institution_id}|{kind}|{normalize(kind, value)}".encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def tokenize_payload(
        self, institution_id: uuid.UUID, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Return the payload with `identity` (raw attributes) replaced by `identity_tokens`.
        Payloads without identity attributes are returned unchanged."""
        if RAW_FIELD not in payload:
            return dict(payload)
        raw = payload[RAW_FIELD]
        if not isinstance(raw, Mapping):
            raise IdentityAttributeError("identity must be an object")
        unknown = set(raw) - set(KINDS)
        if unknown:
            raise IdentityAttributeError(f"unknown identity attributes: {sorted(unknown)}")
        out = {k: v for k, v in payload.items() if k != RAW_FIELD}
        out[TOKEN_FIELD] = {
            kind: self.token(institution_id, kind, raw[kind])
            for kind in KINDS
            if raw.get(kind) is not None
        }
        return out
