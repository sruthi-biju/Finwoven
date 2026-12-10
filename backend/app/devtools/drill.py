"""Timed restore drill and backup pruning (Phase 6 S5, GOV-02, handbook §14 "test backup recovery").

`dev.py drill` never touches the dev database's contents:
1. back up the dev database (the normal `backup`, timed),
2. restore it into a scratch database `finwoven_drill` created for the drill (timed),
3. check the migration revision and the row count of every table against the source,
4. drop the scratch database (unless --keep) and write var/drill/<UTC time>/report.json + .md.

The graph is not rebuilt here: Neo4j Community has one database, and rebuilding from the scratch
copy would replace the dev graph. The graph part of recovery is `dev.py graph-rebuild --all`,
timed by the GitHub bench job at benchmark scale. The drill measures this device and this data
size only; it is not an RPO/RTO commitment (those are set with the institution).

`dev.py backup --prune-days N` lists backups older than N days (by their manifest time) and
deletes them only with --yes. Folders without a manifest are never touched. A backup made before
an erasure keeps the erased rows until it is pruned (docs/governance/retention-policy.md).
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from app.core.settings import REPO_ROOT, Settings, assert_synthetic, get_settings
from app.devtools import backup as bk
from app.devtools.init_db import _superuser_conninfo

DRILL_DB = "finwoven_drill"
DRILL_ROOT = REPO_ROOT / "var" / "drill"
SCHEMAS = ("public", "sim_truth")


def _counts(settings: Settings, database: str) -> dict[str, int]:
    """Exact row counts per table, read as the migrator (whose RLS policy sees every row)."""
    out: dict[str, int] = {}
    with psycopg.connect(settings.pg_conninfo("migrator", database=database)) as conn:
        tables = conn.execute(
            "SELECT n.nspname, c.relname FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = ANY(%s) AND c.relkind IN ('r', 'p') ORDER BY 1, 2",
            (list(SCHEMAS),),
        ).fetchall()
        for schema, table in tables:
            row = conn.execute(
                sql.SQL("SELECT count(*) FROM {}.{}").format(
                    sql.Identifier(schema), sql.Identifier(table)
                )
            ).fetchone()
            out[f"{schema}.{table}"] = int(row[0]) if row else 0
    return out


def _recreate_scratch(settings: Settings) -> None:
    with psycopg.connect(_superuser_conninfo(settings), autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(DRILL_DB)))
        conn.execute(
            sql.SQL(
                "CREATE DATABASE {} OWNER finwoven_migrator ENCODING 'UTF8' TEMPLATE template0"
            ).format(sql.Identifier(DRILL_DB))
        )


def _drop_scratch(settings: Settings) -> None:
    with psycopg.connect(_superuser_conninfo(settings), autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(DRILL_DB)))


def _restore_into_scratch(settings: Settings, source: Path) -> None:
    bk._run(
        [
            bk._tool(settings, "pg_restore"),
            *bk._pg_args(settings, DRILL_DB),
            "--single-transaction",
            "--exit-on-error",
            str(source / bk.PG_FILE),
        ],
        bk._pg_env(settings),
    )


def drill(settings: Settings, *, keep: bool = False) -> dict[str, Any]:
    assert_synthetic(settings)
    if settings.pg_db == DRILL_DB:
        raise bk.BackupError("the dev database cannot be the drill's scratch database")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    t0 = time.perf_counter()
    source_counts = _counts(settings, settings.pg_db)
    target = bk.backup(settings, out=bk.BACKUP_ROOT / f"drill-{stamp}")
    backup_s = time.perf_counter() - t0
    manifest = json.loads((target / bk.MANIFEST).read_text(encoding="utf-8"))
    _recreate_scratch(settings)
    try:
        t1 = time.perf_counter()
        _restore_into_scratch(settings, target)
        restore_s = time.perf_counter() - t1
        restored_counts = _counts(settings, DRILL_DB)
        revision = bk._revision(settings, DRILL_DB)
    finally:
        if not keep:
            _drop_scratch(settings)
    mismatches = {
        t: {"source": source_counts.get(t), "restored": restored_counts.get(t)}
        for t in sorted(set(source_counts) | set(restored_counts))
        if source_counts.get(t) != restored_counts.get(t)
    }
    return {
        "made_at": datetime.now(UTC).isoformat(),
        "backup": str(target),
        "backup_bytes": sum(int(f["bytes"]) for f in manifest["files"].values()),
        "backup_seconds": round(backup_s, 2),
        "restore_seconds": round(restore_s, 2),
        "revision_source": manifest["alembic_revision"],
        "revision_restored": revision,
        "tables": len(source_counts),
        "rows": sum(source_counts.values()),
        "mismatches": mismatches,
        "passed": not mismatches and revision == manifest["alembic_revision"],
        "scratch_kept": keep,
        "graph": "not rebuilt here; time `dev.py graph-rebuild --all` (bench job does)",
    }


def markdown(report: dict[str, Any]) -> str:
    verdict = "PASSED" if report["passed"] else "FAILED"
    lines = [
        f"# Restore drill {report['made_at']} ({verdict})",
        "",
        "Measured on this device and data size only; not an RPO/RTO commitment.",
        "",
        "| Step | Result |",
        "| --- | --- |",
        f"| Backup | {report['backup_seconds']} s, {report['backup_bytes']:,} bytes |",
        f"| Restore into {DRILL_DB} | {report['restore_seconds']} s |",
        f"| Tables / rows checked | {report['tables']} / {report['rows']:,} |",
        f"| Revision | source {report['revision_source']}, restored"
        f" {report['revision_restored']} |",
        f"| Row-count mismatches | {len(report['mismatches'])} |",
        f"| Graph | {report['graph']} |",
        "",
    ]
    for table, m in report["mismatches"].items():
        lines.append(f"- `{table}`: source {m['source']}, restored {m['restored']}")
    return "\n".join(lines) + "\n"


def run_drill(*, keep: bool) -> int:
    settings = get_settings()
    if not settings.pg_superuser_password.get_secret_value():
        print("drill needs FINWOVEN_PG_SUPERUSER_PASSWORD (to create the scratch database)")
        return 2
    try:
        report = drill(settings, keep=keep)
    except (bk.BackupError, psycopg.Error) as exc:
        print(f"drill failed: {exc}", file=sys.stderr)
        return 1
    out = DRILL_ROOT / report["made_at"][:19].replace(":", "").replace("-", "")
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    text = markdown(report)
    (out / "report.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"report: {out}")
    return 0 if report["passed"] else 1


def stale_backups(root: Path, days: int, now: datetime) -> list[tuple[Path, datetime]]:
    """Backup folders (with a manifest) made more than `days` days before `now`."""
    cutoff = now - timedelta(days=days)
    found = []
    for folder in sorted(root.glob("*")):
        manifest = folder / bk.MANIFEST
        if not manifest.is_file():
            continue
        try:
            made = datetime.fromisoformat(json.loads(manifest.read_text("utf-8"))["created_at"])
        except ValueError, KeyError, json.JSONDecodeError:
            continue
        if made < cutoff:
            found.append((folder, made))
    return found


def run_prune(*, days: int, apply: bool, root: Path = bk.BACKUP_ROOT) -> int:
    if days < 1:
        print("--prune-days must be at least 1", file=sys.stderr)
        return 2
    stale = stale_backups(root, days, datetime.now(UTC))
    if not stale:
        print(f"no backups older than {days} days in {root}")
        return 0
    for folder, made in stale:
        print(f"  {'deleting' if apply else 'would delete'} {folder.name} (made {made:%Y-%m-%d})")
        if apply:
            shutil.rmtree(folder)
    if not apply:
        print("dry run: re-run with --yes to delete these backups")
    return 0
