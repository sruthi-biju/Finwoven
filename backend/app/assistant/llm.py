"""The one configurable LLM adapter (handbook §9; ADR-044, ADR-052; decision D18).

Two implementations:
- `DisabledAdapter` (the default): no model; the assistant answers with the deterministic composer.
- `GatewayAdapter`: an OpenAI-compatible chat-completions gateway, switched on only by
  FINWOVEN_LLM_ENABLED=true with base URL, key, model, prices and a spend cap in the git-ignored
  .env.

What the model may do: *reword* statements that the deterministic composer already built and the
citation check already verified. It never chooses or calls tools, never writes SQL or Cypher,
never sees the question text, notes written by people (untrusted text), other customers or the
key, and its output cannot add evidence ids. Every reworded statement must carry exactly the same
numbers and record ids as the original; otherwise the original text is kept. The summary may only
use numbers and ids that appear in the verified statements. A failed, slow, malformed or
over-budget call falls back to the deterministic text, so the assistant never depends on it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Protocol

from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant.llm_budget import (
    CapReached,
    PgSpendLedger,
    Prices,
    Purpose,
    SpendLedger,
    estimate_input_tokens,
    micro_to_usd,
    usd_to_micro,
)
from app.assistant.llm_client import GatewayClient, GatewayError
from app.core.logging import get_logger
from app.core.settings import Settings

log = get_logger(__name__)

MAX_TEXT = 600
MAX_STATEMENTS = 40
State = Literal["disabled", "ready", "stopped_spend_cap"]

SYSTEM_PROMPT = (
    "You reword answers for bank relationship managers. You receive a short summary and numbered"
    " statements that were already checked against the bank's records. Rewrite each statement in"
    " clear, plain English. Do not add, remove or change any fact, number, amount, currency, date"
    " or identifier; copy every number and identifier exactly as written. Statements of kind"
    " 'inference' come from fixed rules: keep them clearly framed as rule-based indications, not"
    " certainties. Give no advice, prediction, opinion or recommendation to buy, sell or act."
    " Reply with one JSON object only, no other text:"
    ' {"summary": "<one or two sentences>", "statements": {"<n>": "<reworded statement>"}}'
)

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_RECORD_ID = re.compile(r"\b[a-z_]+:[A-Za-z0-9_.-]+")


def _numbers(text: str) -> set[str]:
    return {m.group().replace(",", "").rstrip(".") for m in _NUMBER.finditer(text)}


def _ids(text: str) -> set[str]:
    return set(_RECORD_ID.findall(text))


def same_facts(original: str, reworded: str) -> bool:
    """A reworded statement keeps exactly the original's numbers and record ids."""
    return _numbers(original) == _numbers(reworded) and _ids(original) == _ids(reworded)


def only_known_facts(known: str, reworded: str) -> bool:
    """A reworded summary uses no number or record id that is not in the verified text."""
    return _numbers(reworded) <= _numbers(known) and _ids(reworded) <= _ids(known)


def _clean(text: str) -> str:
    return " ".join("".join(ch for ch in text if ch.isprintable()).split())


@dataclass(frozen=True)
class Statement:
    n: int
    kind: Literal["fact", "inference"]
    text: str


@dataclass
class Wording:
    """What the adapter returns. Empty when nothing could be reworded safely."""

    summary: str | None = None
    texts: dict[int, str] = field(default_factory=dict)
    rejected: int = 0
    note: str | None = None  # why the deterministic text was kept, for the answer's limitations


class LLMAdapter(Protocol):
    name: str
    model: str | None

    @property
    def enabled(self) -> bool: ...

    async def status(self) -> dict[str, Any]: ...

    async def reword(
        self, intents: list[str], summary: str, statements: list[Statement]
    ) -> Wording: ...


class DisabledAdapter:
    """No model: the assistant answers with the deterministic composer (handbook §9 fallback)."""

    name = "disabled"
    model: str | None = None

    @property
    def enabled(self) -> bool:
        return False

    async def status(self) -> dict[str, Any]:
        return {"state": "disabled", "model": None}

    async def reword(
        self, intents: list[str], summary: str, statements: list[Statement]
    ) -> Wording:
        del intents, summary, statements
        return Wording()


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int | None
    output_tokens: int | None
    cost_micro: int


def _gateway_cost_micro(headers: dict[str, str]) -> int:
    raw = headers.get("x-litellm-response-cost")
    if not raw:
        return 0
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return 0
    return usd_to_micro(value) if value.is_finite() and value > 0 else 0


def _parse_wording(content: str) -> tuple[str | None, dict[int, str]] | None:
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(content[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    summary = data.get("summary")
    raw = data.get("statements")
    texts: dict[int, str] = {}
    if isinstance(raw, dict):
        for k, v in list(raw.items())[:MAX_STATEMENTS]:
            if isinstance(k, str) and k.isdigit() and isinstance(v, str):
                texts[int(k)] = _clean(v)[:MAX_TEXT]
    return (_clean(summary)[:MAX_TEXT] if isinstance(summary, str) else None), texts


class GatewayAdapter:
    """OpenAI-compatible chat completions through the configured gateway, under a spend cap."""

    name = "openai_compatible"

    def __init__(self, settings: Settings, ledger: SpendLedger) -> None:
        assert settings.llm_price_input_per_mtok_usd is not None  # enforced by Settings
        assert settings.llm_price_output_per_mtok_usd is not None
        self.model: str | None = settings.llm_model
        self._client = GatewayClient(
            settings.llm_base_url,
            settings.llm_api_key.get_secret_value(),
            timeout=settings.llm_timeout_seconds,
            ca_bundle=settings.llm_ca_bundle,
        )
        self._ledger = ledger
        self._prices = Prices(
            settings.llm_price_input_per_mtok_usd, settings.llm_price_output_per_mtok_usd
        )
        self._cap_micro = usd_to_micro(settings.llm_spend_cap_usd)
        self._max_out = settings.llm_max_output_tokens
        self._stopped = False

    def __repr__(self) -> str:
        return f"GatewayAdapter(model={self.model!r})"

    @property
    def enabled(self) -> bool:
        return not self._stopped

    async def status(self) -> dict[str, Any]:
        spent = await self._ledger.spent_micro()
        if spent >= self._cap_micro:
            self._stopped = True
        return {
            "state": "stopped_spend_cap" if self._stopped else "ready",
            "model": self.model,
            "spent_usd": micro_to_usd(spent),
            "cap_usd": micro_to_usd(self._cap_micro),
        }

    async def complete(self, messages: list[dict[str, str]], purpose: Purpose) -> Completion:
        """One chat completion, counted against the cap. Raises CapReached or GatewayError."""
        assert self.model is not None
        chars = sum(len(m["content"]) for m in messages)
        worst = self._prices.cost_micro(estimate_input_tokens(chars), self._max_out)
        try:
            usage_id = await self._ledger.reserve(self.model, purpose, worst, self._cap_micro)
        except CapReached as exc:
            self._stopped = True
            log.error(
                "llm_spend_cap_reached",
                model=self.model,
                spent_usd=micro_to_usd(exc.spent_micro),
                cap_usd=micro_to_usd(exc.cap_micro),
            )
            raise
        body = {"model": self.model, "messages": messages, "max_tokens": self._max_out}
        try:
            resp = await self._client.post("/chat/completions", body)
            choice = resp.body["choices"][0]["message"]
            content = choice.get("content")
            if not isinstance(content, str):
                raise GatewayError("invalid_response", resp.status)
        except GatewayError as exc:
            # A timeout or an odd reply may still have been charged: keep the reservation.
            cost = worst if exc.kind in {"timeout", "invalid_response"} else 0
            await self._ledger.settle(
                usage_id, status="failed", cost_micro=cost, error_kind=exc.kind
            )
            log.warning("llm_call_failed", model=self.model, kind=exc.kind, status=exc.status)
            raise
        except KeyError, IndexError, TypeError, AttributeError:
            await self._ledger.settle(
                usage_id, status="failed", cost_micro=worst, error_kind="invalid_response"
            )
            log.warning("llm_call_failed", model=self.model, kind="invalid_response")
            raise GatewayError("invalid_response") from None
        usage = resp.body.get("usage") if isinstance(resp.body, dict) else None
        tin = usage.get("prompt_tokens") if isinstance(usage, dict) else None
        tout = usage.get("completion_tokens") if isinstance(usage, dict) else None
        if isinstance(tin, int) and isinstance(tout, int) and tin >= 0 and tout >= 0:
            cost = max(self._prices.cost_micro(tin, tout), _gateway_cost_micro(resp.headers))
        else:
            tin = tout = None
            cost = max(worst, _gateway_cost_micro(resp.headers))  # unknown usage: assume worst
        await self._ledger.settle(
            usage_id, status="settled", cost_micro=cost, input_tokens=tin, output_tokens=tout
        )
        log.info(
            "llm_call", model=self.model, purpose=purpose, input_tokens=tin, output_tokens=tout
        )
        return Completion(content, tin, tout, cost)

    async def reword(
        self, intents: list[str], summary: str, statements: list[Statement]
    ) -> Wording:
        if self._stopped:
            return Wording(note="AI wording is stopped: the spend cap was reached.")
        if not statements:
            return Wording()
        payload = {
            "topics": intents,
            "summary": summary,
            "statements": [
                {"n": s.n, "kind": s.kind, "text": s.text} for s in statements[:MAX_STATEMENTS]
            ],
        }
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
        try:
            completion = await self.complete(messages, "assistant")
        except CapReached:
            return Wording(note="AI wording is stopped: the spend cap was reached.")
        except GatewayError:
            return Wording(note="AI wording was unavailable for this answer.")
        parsed = _parse_wording(completion.text)
        if parsed is None:
            return Wording(note="AI wording was not usable for this answer.")
        new_summary, texts = parsed
        by_n = {s.n: s for s in statements}
        known = " ".join([summary, *(s.text for s in statements)])
        out = Wording()
        for n, t in texts.items():
            original = by_n.get(n)
            if original is None or not t:
                continue
            if same_facts(original.text, t):
                out.texts[n] = t
            else:
                out.rejected += 1
        if new_summary and only_known_facts(known, new_summary):
            out.summary = new_summary
        elif new_summary:
            out.rejected += 1
        return out


def create_adapter(settings: Settings, engine: AsyncEngine | None = None) -> LLMAdapter:
    if not settings.llm_enabled:
        return DisabledAdapter()
    if engine is None:
        raise ValueError("the model gateway needs the database for its spend ledger")
    return GatewayAdapter(settings, PgSpendLedger(engine))
