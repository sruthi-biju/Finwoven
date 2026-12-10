"""Simulator entry points (called by `dev.py seed`).

python -m finwoven_sim lifecycle --seed 42 --scale standard
python -m finwoven_sim lifecycle --seed 42 --scale tiny      (quick check: 24 customers)
python -m finwoven_sim wealth --seed 42      (synthetic wealth fact-finds, after lifecycle)
python -m finwoven_sim research --seed 42    (synthetic sector research fixtures)
python -m finwoven_sim education --seed 42   (synthetic education journeys, after wealth)
python -m finwoven_sim tracking --seed 42    (synthetic broker records and prices, after research)
python -m finwoven_sim workbook PATH         (synthetic stand-ins shaped like a securities workbook)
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


def research(argv: list[str]) -> int:
    import asyncio
    from datetime import UTC, datetime

    import psycopg

    from app.core.db import create_engine_for
    from app.market_intelligence.loader import load
    from finwoven_sim.research import feed, simulate_interests
    from worker.research import refresh_dossiers

    parser = argparse.ArgumentParser(prog="finwoven_sim research")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)
    settings = get_settings()
    catalog, deliveries = feed(datetime.now(UTC).date(), args.seed)
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        for n, delivery in enumerate(deliveries, 1):
            r = load(conn, DEMO_INSTITUTION_ID, delivery, catalog)
            reasons = ", ".join(f"{k} {v}" for k, v in sorted(r.reasons.items())) or "none"
            print(
                f"delivery {n}: accepted {r.accepted}, duplicates {r.duplicates},"
                f" rejected {r.rejected} ({reasons})"
            )

    with psycopg.connect(settings.pg_conninfo("migrator")) as conn:
        print(
            f"recorded {simulate_interests(conn, DEMO_INSTITUTION_ID, args.seed)} simulated"
            " interest reactions"
        )

    async def refresh() -> int:
        engine = create_engine_for(settings, "worker")
        try:
            return await refresh_dossiers(engine, DEMO_INSTITUTION_ID)
        finally:
            await engine.dispose()

    print(f"refreshed {asyncio.run(refresh())} sector dossiers")
    return 0


def education(argv: list[str]) -> int:
    import psycopg

    from finwoven_sim.education import simulate_education

    parser = argparse.ArgumentParser(prog="finwoven_sim education")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)
    with psycopg.connect(get_settings().pg_conninfo("migrator")) as conn:
        r = simulate_education(conn, DEMO_INSTITUTION_ID, args.seed)
    if not r.created:
        print("education journeys already simulated, or no content and forms (run seed-users)")
        return 0
    defects = ", ".join(f"{k} {v}" for k, v in sorted(r.defects.items())) or "none"
    print(
        f"simulated education for {r.customers} customers: {r.sessions} sessions,"
        f" {r.attempts} checks, {r.choices} choices; defects: {defects}"
    )
    return 0


def tracking(argv: list[str]) -> int:
    from finwoven_sim.tracking import simulate_tracking

    parser = argparse.ArgumentParser(prog="finwoven_sim tracking")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)
    r = simulate_tracking(get_settings(), DEMO_INSTITUTION_ID, seed=args.seed)
    if not r.created:
        print(r.note, file=sys.stderr)
        return 1
    cases = ", ".join(f"{k} {v}" for k, v in sorted(r.cases.items())) or "none"
    print(
        f"tracking for {r.customers} customers: {r.prices} prices, broker records accepted"
        f" {r.accepted}, quarantined {r.quarantined}, rejected {r.rejected}; cases: {cases}"
    )
    return 0


def workbook(argv: list[str]) -> int:
    """Synthetic stand-ins shaped like a securities workbook (owner's choice 2026-12-10): no real
    name, ticker or price is loaded; the import report lists every rejected row."""
    import json
    from datetime import UTC, datetime
    from pathlib import Path

    import psycopg

    from app.market_intelligence.contracts import Catalog
    from app.market_intelligence.loader import load
    from app.wealth import workbook_import as wi

    parser = argparse.ArgumentParser(prog="finwoven_sim workbook")
    parser.add_argument("path", type=Path)
    parser.add_argument("--sheet", default="Securities")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--report-only", action="store_true", help="print the report, load nothing")
    args = parser.parse_args(argv)
    try:
        rows = wi.read_sheet(args.path, args.sheet)
    except (wi.WorkbookError, OSError, KeyError) as exc:
        print(f"cannot read the workbook: {exc}", file=sys.stderr)
        return 1
    real = wi.securities_import(rows, as_of=datetime.now(UTC))
    fake = wi.stand_ins(real, seed=args.seed)
    report = fake.as_dict()
    report["label"] = "Synthetic stand-ins shaped like the workbook; stale for every decision."
    print(json.dumps({k: v for k, v in report.items() if k != "rejected_rows"}, indent=2))
    for r in report["rejected_rows"]:
        print(f"  row {r['row']}: {r['reason']}")
    if args.report_only:
        return 0
    with psycopg.connect(get_settings().pg_conninfo("worker")) as conn:
        res = load(conn, DEMO_INSTITUTION_ID, fake.envelopes,
                   Catalog.model_validate(wi.stand_in_catalog(fake)))
    print(f"loaded {res.accepted} prices, duplicates {res.duplicates}, rejected {res.rejected}")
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
    if args and args[0] == "research":
        return research(args[1:])
    if args and args[0] == "education":
        return education(args[1:])
    if args and args[0] == "tracking":
        return tracking(args[1:])
    if args and args[0] == "workbook":
        return workbook(args[1:])
    if args and args[0] == "derive":
        from finwoven_sim.derive import main as derive_main

        return derive_main(args[1:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
