"""Seeded, deterministic synthetic customer generator (phase 0 minimal record).

Same seed -> identical output on every device and OS. Names come from Faker with a fixed seed and
are always labelled synthetic. Phase 1 replaces this with the coherent multi-source lifecycle
simulator (CORE-01, handbook section 7).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np
from faker import Faker

PRODUCT_TYPES = ("current_account", "savings_account", "term_deposit", "credit_card", "loan")
SEGMENTS = ("mass", "affluent", "private")
SEGMENT_WEIGHTS = (0.7, 0.25, 0.05)
EPOCH = date(2015, 1, 1)
HORIZON_DAYS = 3650


@dataclass(frozen=True)
class SyntheticProduct:
    product_id: str
    product_type: str
    currency: str
    opened_on: date
    status: str


@dataclass(frozen=True)
class SyntheticCustomer:
    customer_id: str
    display_name: str
    segment: str
    seed: int
    products: tuple[SyntheticProduct, ...] = field(default_factory=tuple)
    synthetic: bool = True

    def event_payload(self) -> dict[str, Any]:
        return {
            "customer_id": self.customer_id,
            "display_name": self.display_name,
            "segment": self.segment,
            "synthetic": True,
            "products": [
                {**asdict(p), "opened_on": p.opened_on.isoformat()} for p in self.products
            ],
        }


def generate_customers(seed: int, count: int = 1, currency: str = "INR") -> list[SyntheticCustomer]:
    if count < 1:
        raise ValueError("count must be >= 1")
    if len(currency) != 3 or not currency.isalpha() or not currency.isupper():
        raise ValueError("currency must be an ISO 4217 alphabetic code")
    rng = np.random.default_rng(seed)
    faker = Faker("en_IN")
    faker.seed_instance(seed)
    customers = []
    for n in range(1, count + 1):
        customer_id = f"SIM-{seed}-{n:04d}"
        segment = str(rng.choice(SEGMENTS, p=SEGMENT_WEIGHTS))
        n_products = int(rng.integers(1, 5))
        types = rng.choice(PRODUCT_TYPES, size=n_products, replace=False)
        products = tuple(
            SyntheticProduct(
                product_id=f"{customer_id}-P{i:02d}",
                product_type=str(t),
                currency=currency,
                opened_on=EPOCH + timedelta(days=int(rng.integers(0, HORIZON_DAYS))),
                status="active" if rng.random() < 0.9 else "closed",
            )
            for i, t in enumerate(sorted(str(x) for x in types), start=1)
        )
        customers.append(
            SyntheticCustomer(
                customer_id=customer_id,
                display_name=f"{faker.name()} (synthetic)",
                segment=segment,
                seed=seed,
                products=products,
            )
        )
    return customers
