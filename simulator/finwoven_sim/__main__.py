"""Simulator entry points (called by `dev.py seed`).

python -m finwoven_sim lifecycle --seed 42 --scale standard
python -m finwoven_sim lifecycle --seed 42 --scale tiny      (quick check: 24 customers)
python -m finwoven_sim wealth --seed 42      (synthetic wealth fact-finds, after lifecycle)
python -m finwoven_sim derive --uci FILE --ibm-aml FILE
"""

from __future__ import annotations

import argparse
import sys

from app.core.settings import get_settings
from app.devtools.seed_users import DEMO_INSTITUTION_ID


def lifecycle(argv: list[str]) -> int:
    from finwoven_sim.lifecycle import simulate
    from finwoven_sim.params import SCALES
    from finwoven_sim.store import AlreadySeededError, store

    parser = argparse.ArgumentParser(prog="finwoven_sim lifecycle")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scale", choices=sorted(SCALES), default="standard")
    args = parser.parse_args(argv)
    sim = simulate(args.seed, args.scale)
    print(
        f"simulated {len(sim.emissions)} source records ({args.scale}, seed {args.seed}, "
        f"{sim.window_start} to {sim.window_end})"
    )
    try:
        result = store(get_settings(), DEMO_INSTITUTION_ID, sim)
    except AlreadySeededError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if not result.created or result.landing is None:
        print("already landed for this seed and scale (nothing new)")
        return ingest_run()
    lr = result.landing
    print(
        f"landed {lr.landed}, duplicate deliveries {lr.duplicates}, conflicting duplicates "
        f"{lr.conflicts}, rejected envelopes {lr.rejected}"
    )
    return ingest_run()


def wealth(argv: list[str]) -> int:
    from finwoven_sim.store import DataModeGuardError
    from finwoven_sim.wealth import fact_finds

    parser = argparse.ArgumentParser(prog="finwoven_sim wealth")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)
    try:
        result = fact_finds(get_settings(), DEMO_INSTITUTION_ID, seed=args.seed)
    except DataModeGuardError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if not result.created:
        print("wealth fact-finds already simulated (nothing new)")
        return 0
    defects = ", ".join(f"{k} {v}" for k, v in sorted(result.defects.items())) or "none"
    print(f"simulated {result.profiles} wealth fact-finds; injected defects: {defects}")
    return 0


def ingest_run() -> int:
    from app.devtools.ingest import run

    print("loading into the canonical tables ...")
    return run()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "lifecycle":
        return lifecycle(args[1:])
    if args and args[0] == "wealth":
        return wealth(args[1:])
    if args and args[0] == "derive":
        from finwoven_sim.derive import main as derive_main

        return derive_main(args[1:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
