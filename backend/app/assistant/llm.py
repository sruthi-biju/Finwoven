"""The one configurable LLM adapter (Phase 4 S9, handbook §9, open decision D18).

Disabled by default and, for now, the only option: FINWOVEN_LLM_PROVIDER accepts "disabled" and
nothing else, and no provider key exists in the repository. Enabling a provider needs the
owner's decision on provider, model and budget (D18) and an ADR.

When a provider is added it may only *reword* the deterministic answer: it receives the question,
the evidence bundle (with untrusted text fenced and labelled) and the draft answer, and returns
text. Its output goes through the same citation check as the deterministic composer
(app.assistant.service.verify): any evidence id it did not receive is removed, and a claim left
without evidence is dropped. Before a provider is enabled, the check must also compare numbers
and amounts in reworded text with the bundle (planned with D18; not needed while disabled).
It never calls tools, never sees other customers and never writes.
"""

from __future__ import annotations

from typing import Protocol

from app.core.settings import Settings


class Wording(Protocol):
    """What a provider returns: a summary and per-claim texts keyed by the claim's index."""

    summary: str
    facts: dict[int, str]


class LLMAdapter(Protocol):
    name: str

    @property
    def enabled(self) -> bool: ...

    async def reword(
        self, question: str, bundle: dict[str, object], draft: dict[str, object]
    ) -> Wording | None:
        """Reword the draft from the bundle only. Return None to keep the deterministic text."""
        ...


class DisabledAdapter:
    """No model: the assistant answers with the deterministic composer (handbook §9 fallback)."""

    name = "disabled"

    @property
    def enabled(self) -> bool:
        return False

    async def reword(
        self, question: str, bundle: dict[str, object], draft: dict[str, object]
    ) -> Wording | None:
        del question, bundle, draft
        return None


def create_adapter(settings: Settings) -> LLMAdapter:
    if settings.llm_provider == "disabled":
        return DisabledAdapter()
    raise ValueError(  # unreachable while the setting only allows "disabled"
        "No LLM provider is approved yet (decision D18: provider, model and budget)."
    )
