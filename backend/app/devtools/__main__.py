"""Entry point: `python -m app.devtools <command>` (called by scripts/dev.py)."""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.devtools")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init-db")
    p.add_argument("--skip-neo4j", action="store_true")
    p = sub.add_parser("migrate")
    p.add_argument("--database")
    p.add_argument("--skip-neo4j", action="store_true")
    args = parser.parse_args(argv)

    if args.command == "init-db":
        from app.devtools import init_db

        return init_db.run(skip_neo4j=args.skip_neo4j)
    if args.command == "migrate":
        from app.devtools import migrate

        return migrate.run(database=args.database, skip_neo4j=args.skip_neo4j)
    parser.error(f"unknown command {args.command}")  # pragma: no cover
    return 2  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
