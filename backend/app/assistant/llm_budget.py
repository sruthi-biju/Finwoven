"""Spend ceiling for the optional model gateway (ADR-052).

Every call first *reserves* its worst-case cost (estimated input tokens plus the output token
limit, at the configured prices) under a PostgreSQL advisory lock, so concurrent calls can never
take the total past FINWOVEN_LLM_SPEND_CAP_USD. After the call the reservation is replaced by the
actual cost (reported token usage at the configured prices, or the gateway's own cost header if
that is higher). A call that times out keeps its reservation, since the gateway may have charged
it. Once a reservation would cross the cap, the call is refused, a `refused_cap` row is written,
and the adapter stops calling until the cap is raised.

Money is exact: integer micro-dollars (1 USD = 1,000,000), rounded up. The ledger is
installation-wide (one key, one credit), like job_lease; it holds no customer data.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import Literal, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

MICRO = Decimal(1_000_000)
Purpose = Literal["assistant", "check"]
_LOCK_KEY = 0x46494E574C4C4D  # constant advisory lock id for the spend ledger


def usd_to_micro(value: Decimal) -> int:
    return int((value * MICRO).to_integral_value(rounding=ROUND_CEILING))


def micro_to_usd(value: int) -> str:
    return f"{Decimal(value) / MICRO:.6f}"


@dataclass(frozen=True)
class Prices:
    """USD per million tokens. 1 USD per million tokens is exactly 1 micro-dollar per token."""

    input_per_mtok: Decimal
    output_per_mtok: Decimal

    def cost_micro(self, input_tokens: int, output_tokens: int) -> int:
        total = self.input_per_mtok * input_tokens + self.output_per_mtok * output_tokens
        return int(total.to_integral_value(rounding=ROUND_CEILING))


def estimate_input_tokens(text_chars: int) -> int:
    """Deliberately high: about one token per two characters, plus message overhead."""
    return math.ceil(text_chars / 2) + 50


class CapReached(Exception):
    def __init__(self, spent_micro: int, cap_micro: int) -> None:
        super().__init__("model spend cap reached")
        self.spent_micro = spent_micro
        self.cap_micro = cap_micro


class SpendLedger(Protocol):
    async def spent_micro(self) -> int: ...

    async def reserve(self, model: str, purpose: Purpose, worst_micro: int, cap_micro: int) -> int:
        """Reserve the worst-case cost and return the usage id, or raise CapReached."""
        ...

    async def settle(
        self,
        usage_id: int,
        *,
        status: Literal["settled", "failed"],
        cost_micro: int,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        error_kind: str | None = None,
    ) -> None: ...


class PgSpendLedger:
    """The ledger in PostgreSQL (table llm_usage, migration 0014)."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def spent_micro(self) -> int:
        async with self._engine.connect() as conn:
            value = (
                await conn.execute(text("SELECT coalesce(sum(cost_micro_usd), 0) FROM llm_usage"))
            ).scalar_one()
        return int(value)

    async def reserve(self, model: str, purpose: Purpose, worst_micro: int, cap_micro: int) -> int:
        async with self._engine.begin() as conn:
            await conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
            spent = int(
                (
                    await conn.execute(
                        text("SELECT coalesce(sum(cost_micro_usd), 0) FROM llm_usage")
                    )
                ).scalar_one()
            )
            refused = spent + worst_micro > cap_micro
            usage_id = (
                await conn.execute(
                    text(
                        "INSERT INTO llm_usage (model, purpose, status, reserved_micro_usd,"
                        " cost_micro_usd) VALUES (:m, :p, :s, :r, :c) RETURNING usage_id"
                    ),
                    {
                        "m": model,
                        "p": purpose,
                        "s": "refused_cap" if refused else "reserved",
                        "r": worst_micro,
                        "c": 0 if refused else worst_micro,
                    },
                )
            ).scalar_one()
        if refused:
            raise CapReached(spent, cap_micro)
        return int(usage_id)

    async def settle(
        self,
        usage_id: int,
        *,
        status: Literal["settled", "failed"],
        cost_micro: int,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        error_kind: str | None = None,
    ) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE llm_usage SET status = :s, cost_micro_usd = :c, input_tokens = :i,"
                    " output_tokens = :o, error_kind = :e, settled_at = now()"
                    " WHERE usage_id = :id AND status = 'reserved'"
                ),
                {
                    "s": status,
                    "c": cost_micro,
                    "i": input_tokens,
                    "o": output_tokens,
                    "e": error_kind,
                    "id": usage_id,
                },
            )
