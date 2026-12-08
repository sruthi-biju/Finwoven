"""`python -m finwoven_sim --seed 42 --count 1` (called by `dev.py seed`)."""

from __future__ import annotations

import argparse
import sys

from app.core.settings import get_settings
from app.devtools.seed_users import DEMO_INSTITUTION_ID
from finwoven_sim.generator import generate_customers
from finwoven_sim.writer import write_customers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="finwoven_sim")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--currency", default="INR")
    args = parser.parse_args(argv)
    settings = get_settings()
    customers = generate_customers(args.seed, args.count, args.currency)
    result = write_customers(settings, DEMO_INSTITUTION_ID, customers)
    print(f"synthetic customers: {result.inserted} written, {result.skipped} already present")
    for c in customers:
        print(f"  {c.customer_id} ({c.segment}, {len(c.products)} products)")
    print("the worker projects them to Neo4j (dev.py run or dev.py worker)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
