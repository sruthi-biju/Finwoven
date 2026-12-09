"""Typed outbox event payloads the projector understands. Anything else is quarantined."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:-]{1,64}$")]


class ProductPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    product_id: Identifier
    product_type: Literal[
        "current_account", "savings_account", "term_deposit", "credit_card", "loan"
    ]
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    opened_on: date
    status: Literal["active", "closed"]


class CustomerUpserted(BaseModel):
    """Phase 0 projection event written by the simulator. Synthetic data only."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    customer_id: Identifier
    display_name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    segment: Literal["mass", "affluent", "private"]
    synthetic: Literal[True]
    products: list[ProductPayload] = Field(default_factory=list, max_length=20)


EVENT_TYPES: dict[str, type[BaseModel]] = {"customer.upserted": CustomerUpserted}
