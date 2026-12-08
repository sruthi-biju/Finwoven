from __future__ import annotations

import pytest

from finwoven_sim.generator import PRODUCT_TYPES, generate_customers


def test_same_seed_same_output() -> None:
    assert generate_customers(7, 5) == generate_customers(7, 5)


def test_different_seed_different_output() -> None:
    assert generate_customers(7, 3) != generate_customers(8, 3)


def test_customers_are_labelled_synthetic_and_valid() -> None:
    for c in generate_customers(123, 20, "INR"):
        assert c.synthetic is True
        assert c.display_name.endswith("(synthetic)")
        assert c.customer_id.startswith("SIM-123-")
        assert 1 <= len(c.products) <= 4
        assert len({p.product_type for p in c.products}) == len(c.products)
        for p in c.products:
            assert p.product_type in PRODUCT_TYPES
            assert p.currency == "INR"
        payload = c.event_payload()
        assert payload["synthetic"] is True


@pytest.mark.parametrize(("count", "currency"), [(0, "INR"), (1, "inr"), (1, "RUPEE")])
def test_invalid_arguments(count: int, currency: str) -> None:
    with pytest.raises(ValueError, match=r"count|currency"):
        generate_customers(1, count, currency)


def test_payload_matches_worker_contract() -> None:
    from worker.events import CustomerUpserted

    for c in generate_customers(99, 10):
        CustomerUpserted.model_validate(c.event_payload())
