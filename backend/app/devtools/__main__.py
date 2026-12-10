"""Entry point: `python -m app.devtools <command>` (called by scripts/dev.py)."""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:  # noqa: PLR0911, PLR0912, PLR0915 - one return per subcommand
    parser = argparse.ArgumentParser(prog="app.devtools")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init-db")
    p.add_argument("--skip-neo4j", action="store_true")
    p = sub.add_parser("migrate")
    p.add_argument("--database")
    p.add_argument("--skip-neo4j", action="store_true")
    p = sub.add_parser("seed-users")
    p.add_argument("--database")
    p.add_argument("--reset-passwords", action="store_true")
    p = sub.add_parser("token")
    p.add_argument("--institution-id", required=True)
    p.add_argument("--subject", default="local-machine-client")
    p.add_argument("--scope", action="append", default=[], dest="scopes")
    p.add_argument("--minutes", type=int, default=5)
    sub.add_parser("openapi")
    p = sub.add_parser("contracts")
    p.add_argument("--check", action="store_true")
    p = sub.add_parser("reconcile")
    p.add_argument("--institution-id")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("ingest")
    p.add_argument("--institution-id")
    p.add_argument("--database")
    p = sub.add_parser("backup")
    p.add_argument("--out")
    p.add_argument("--with-neo4j", action="store_true")
    p.add_argument("--database")
    p.add_argument("--prune-days", type=int)
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("drill")
    p.add_argument("--keep", action="store_true")
    p = sub.add_parser("restore")
    p.add_argument("--from", dest="source")
    p.add_argument("--with-neo4j", action="store_true")
    p.add_argument("--database")
    p = sub.add_parser("neo4j-running")
    sub.add_parser("reset-dev")
    p = sub.add_parser("llm-check")
    p.add_argument("--models", action="store_true")
    p = sub.add_parser("bench")
    p.add_argument("--setup", action="store_true")
    p.add_argument("--base-url", default="http://127.0.0.1:8000")
    p.add_argument("--sessions", type=int, default=20)
    p.add_argument("--duration", type=int, default=300)
    p.add_argument("--think-ms", type=int, default=1000)
    p.add_argument("--probe-seconds", type=int, default=15)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--wait-idle", type=int, default=0)
    args = parser.parse_args(argv)

    if args.command == "init-db":
        from app.devtools import init_db

        return init_db.run(skip_neo4j=args.skip_neo4j)
    if args.command == "migrate":
        from app.devtools import migrate

        return migrate.run(database=args.database, skip_neo4j=args.skip_neo4j)
    if args.command == "seed-users":
        from app.devtools import seed_users

        return seed_users.run(database=args.database, reset_passwords=args.reset_passwords)
    if args.command == "token":
        from app.devtools import token

        return token.run(
            institution_id=args.institution_id,
            subject=args.subject,
            scopes=args.scopes,
            minutes=args.minutes,
        )
    if args.command == "contracts":
        from app.devtools import contracts

        return contracts.run(check=args.check)
    if args.command == "reconcile":
        from app.devtools import reconcile

        return reconcile.run(institution_id=args.institution_id, as_json=args.json)
    if args.command == "ingest":
        from app.devtools import ingest

        return ingest.run(institution_id=args.institution_id, database=args.database)
    if args.command == "backup" and args.prune_days is not None:
        from app.devtools import drill

        return drill.run_prune(days=args.prune_days, apply=args.yes)
    if args.command == "drill":
        from app.devtools import drill

        return drill.run_drill(keep=args.keep)
    if args.command == "backup":
        from app.devtools import backup

        return backup.run_backup(out=args.out, with_neo4j=args.with_neo4j, database=args.database)
    if args.command == "restore":
        from app.devtools import backup

        return backup.run_restore(
            source=args.source, with_neo4j=args.with_neo4j, database=args.database
        )
    if args.command == "neo4j-running":  # exit 0 if the Bolt port answers
        from app.core.settings import get_settings
        from app.devtools import backup

        return 0 if backup.neo4j_running(get_settings()) else 1
    if args.command == "reset-dev":
        from app.devtools import reset

        return reset.run()
    if args.command == "bench":
        from app.devtools import bench

        if args.setup:
            return bench.setup(args.sessions)
        return bench.run(
            base_url=args.base_url,
            sessions=args.sessions,
            duration=args.duration,
            think_ms=args.think_ms,
            probe_seconds=args.probe_seconds,
            seed=args.seed,
            wait_idle_s=args.wait_idle,
        )
    if args.command == "llm-check":
        from app.devtools import llm_check

        return llm_check.run(models=args.models)
    if args.command == "openapi":
        from app.devtools import openapi

        return openapi.run()
    parser.error(f"unknown command {args.command}")  # pragma: no cover
    return 2  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
