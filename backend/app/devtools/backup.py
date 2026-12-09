"""Local backup and restore (GOV-02; owner decision 2026-12-09: backups in var/backups/<ts>/).

PostgreSQL is the record and is always backed up: `pg_dump --format=custom` as finwoven_migrator
(with row security enabled, so the migrator's own RLS policy decides what it reads: every row).
Neo4j is a rebuildable projection: its dump is optional (`--with-neo4j`) because Neo4j
Community can only dump and load a stopped database. Without a graph dump, a restore rebuilds
the graph from PostgreSQL (`python -m worker.rebuild --all`, run by scripts/dev.py).

A backup folder holds `postgres.dump`, optionally `neo4j/<database>.dump`, and `manifest.json`
(time, database, migration revision, file sizes and SHA-256, a keyed fingerprint of the match
key secret). Backups contain synthetic data, password hashes and keyed identity hashes: they
stay in the git-ignored var/ folder and are never uploaded. Secrets (.env) are not included;
restoring on another device needs the same FINWOVEN_MATCH_KEY_SECRET for identity matching to
keep working, which the fingerprint lets restore check without revealing the secret.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psycopg

from app.core.settings import REPO_ROOT, Settings, assert_synthetic, get_settings

BACKUP_ROOT = REPO_ROOT / "var" / "backups"
PG_FILE = "postgres.dump"
MANIFEST = "manifest.json"
FORMAT_VERSION = 1
IS_WINDOWS = sys.platform == "win32"


class BackupError(Exception):
    """A precondition failed; the message says what to do."""


def _tool(settings: Settings, name: str) -> str:
    exe = name + (".exe" if IS_WINDOWS else "")
    if settings.pg_bin and (Path(settings.pg_bin) / exe).is_file():
        return str(Path(settings.pg_bin) / exe)
    found = shutil.which(name)
    if found is None:
        raise BackupError(f"{name} not found: set FINWOVEN_PG_BIN (the install script does)")
    return found


def _neo4j_admin(settings: Settings) -> list[str]:
    exe = "neo4j-admin" + (".bat" if IS_WINDOWS else "")
    path = Path(settings.neo4j_home) / "bin" / exe if settings.neo4j_home else None
    cmd = str(path) if path and path.is_file() else shutil.which("neo4j-admin")
    if cmd is None:
        raise BackupError("neo4j-admin not found: set FINWOVEN_NEO4J_HOME (the install does)")
    # The Linux package keeps the store owned by the neo4j user (scripts/linux/install.sh).
    if sys.platform != "win32" and Path("/var/lib/neo4j").exists() and os.geteuid() != 0:
        pairs = [f"{k}={v}" for k, v in _neo4j_vars(settings).items()]
        return ["sudo", "-n", "-u", "neo4j", "env", *pairs, cmd]
    return [cmd]


def _neo4j_vars(settings: Settings) -> dict[str, str]:
    """JAVA_HOME (ADR-028) and NEO4J_CONF: neo4j-admin must read the service's configuration,
    or it looks for the database under its own install folder."""
    out: dict[str, str] = {}
    if settings.java_home:
        out["JAVA_HOME"] = settings.java_home
    if settings.neo4j_conf:
        out["NEO4J_CONF"] = str(Path(settings.neo4j_conf).parent)
    return out


def _neo4j_env(settings: Settings) -> dict[str, str]:
    return {**os.environ, **_neo4j_vars(settings)}


def neo4j_running(settings: Settings) -> bool:
    url = urlparse(settings.neo4j_uri)
    try:
        with socket.create_connection((url.hostname or "127.0.0.1", url.port or 7687), 2):
            return True
    except OSError:
        return False


def _stop_hint() -> str:
    if IS_WINDOWS:
        return "In PowerShell (not Command Prompt) as Administrator: Stop-Service neo4j"
    return "sudo systemctl stop neo4j"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def secret_fingerprint(settings: Settings) -> str | None:
    secret = settings.match_key_secret.get_secret_value()
    if not secret:
        return None
    mac = hmac.new(secret.encode(), b"finwoven-backup-fingerprint-v1", hashlib.sha256)
    return mac.hexdigest()[:16]


def _pg_env(settings: Settings) -> dict[str, str]:
    env = dict(os.environ)
    env["PGPASSWORD"] = settings.pg_password("migrator")
    return env


def _pg_args(settings: Settings, database: str) -> list[str]:
    return [
        "--host",
        settings.pg_host,
        "--port",
        str(settings.pg_port),
        "--username",
        "finwoven_migrator",
        "--dbname",
        database,
        "--no-password",
    ]


def _revision(settings: Settings, database: str) -> str | None:
    with psycopg.connect(settings.pg_conninfo("migrator", database=database)) as conn:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    return str(row[0]) if row else None


def _run(cmd: list[str], env: dict[str, str]) -> None:
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)  # noqa: S603 - fixed tool paths and arguments, no shell
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-5:]
        raise BackupError(f"{Path(cmd[0]).name} failed:\n  " + "\n  ".join(tail))


def _neo4j_dump(settings: Settings, target: Path) -> Path:
    if neo4j_running(settings):
        raise BackupError(f"Neo4j is running; Community edition dumps only offline. {_stop_hint()}")
    db = settings.neo4j_database
    staging = Path(tempfile.mkdtemp(prefix="finwoven-neo4j-"))
    try:
        staging.chmod(0o777)  # the neo4j service user writes here on Linux
        _run(
            [
                *_neo4j_admin(settings),
                "database",
                "dump",
                db,
                f"--to-path={staging}",
                "--overwrite-destination=true",
            ],
            _neo4j_env(settings),
        )
        target.mkdir(parents=True, exist_ok=True)
        out = target / f"{db}.dump"
        shutil.copyfile(staging / f"{db}.dump", out)
        return out
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _neo4j_load(settings: Settings, dump: Path) -> None:
    if neo4j_running(settings):
        raise BackupError(f"Neo4j is running; Community edition loads only offline. {_stop_hint()}")
    staging = Path(tempfile.mkdtemp(prefix="finwoven-neo4j-"))
    try:
        staging.chmod(0o777)
        copy = staging / dump.name
        shutil.copyfile(dump, copy)
        copy.chmod(0o644)
        _run(
            [
                *_neo4j_admin(settings),
                "database",
                "load",
                settings.neo4j_database,
                f"--from-path={staging}",
                "--overwrite-destination=true",
            ],
            _neo4j_env(settings),
        )
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def backup(
    settings: Settings, *, out: Path | None = None, with_neo4j: bool = False, database: str = ""
) -> Path:
    assert_synthetic(settings)
    database = database or settings.pg_db
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = out or BACKUP_ROOT / stamp
    if target.exists() and any(target.iterdir()):
        raise BackupError(f"{target} is not empty")
    target.mkdir(parents=True, exist_ok=True)
    files: dict[str, dict[str, Any]] = {}
    pg_file = target / PG_FILE
    _run(
        [
            _tool(settings, "pg_dump"),
            *_pg_args(settings, database),
            "--format=custom",
            "--enable-row-security",
            f"--file={pg_file}",
        ],
        _pg_env(settings),
    )
    files[PG_FILE] = {"bytes": pg_file.stat().st_size, "sha256": _sha256(pg_file)}
    if with_neo4j:
        dump = _neo4j_dump(settings, target / "neo4j")
        rel = dump.relative_to(target).as_posix()
        files[rel] = {"bytes": dump.stat().st_size, "sha256": _sha256(dump)}
    manifest = {
        "format": FORMAT_VERSION,
        "created_at": datetime.now(UTC).isoformat(),
        "data_mode": settings.data_mode,
        "postgres_database": database,
        "alembic_revision": _revision(settings, database),
        "neo4j_database": settings.neo4j_database if with_neo4j else None,
        "match_key_fingerprint": secret_fingerprint(settings),
        "files": files,
    }
    (target / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return target


def _worker_alive(settings: Settings, database: str) -> bool:
    with psycopg.connect(settings.pg_conninfo("migrator", database=database)) as conn:
        row = conn.execute(
            "SELECT leased_until > now() FROM job_lease WHERE name = 'outbox-projector'"
        ).fetchone()
    return bool(row and row[0])


def restore(
    settings: Settings, source: Path, *, with_neo4j: bool = False, database: str = ""
) -> dict[str, Any]:
    """Replace the database's contents with the backup. Returns the manifest. Destructive: the
    caller must have the person's confirmation (scripts/dev.py requires --yes)."""
    assert_synthetic(settings)
    database = database or settings.pg_db
    manifest_path = source / MANIFEST
    if not manifest_path.is_file():
        raise BackupError(f"{source} has no {MANIFEST}")
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != FORMAT_VERSION or manifest.get("data_mode") != "synthetic":
        raise BackupError("unsupported backup (format or data mode)")
    for name, meta in manifest["files"].items():
        path = source / name
        if not path.is_file() or _sha256(path) != meta["sha256"]:
            raise BackupError(f"{name} is missing or does not match its checksum")
    fingerprint = secret_fingerprint(settings)
    if manifest.get("match_key_fingerprint") not in (None, fingerprint):
        raise BackupError(
            "FINWOVEN_MATCH_KEY_SECRET differs from the one used when the backup was made;"
            " identity matching would not recognise restored match keys. Use the same secret."
        )
    if _worker_alive(settings, database):
        raise BackupError("the worker is running: stop `dev.py run`/`demo`/`worker` first")
    graph_dump = next((n for n in manifest["files"] if n.startswith("neo4j/")), None)
    if with_neo4j and graph_dump is None:
        raise BackupError("this backup has no Neo4j dump; restore without --with-neo4j")
    _run(
        [
            _tool(settings, "pg_restore"),
            *_pg_args(settings, database),
            "--clean",
            "--if-exists",
            "--single-transaction",
            "--exit-on-error",
            str(source / PG_FILE),
        ],
        _pg_env(settings),
    )
    if with_neo4j and graph_dump is not None:
        _neo4j_load(settings, source / graph_dump)
    return manifest


def latest(root: Path = BACKUP_ROOT) -> Path | None:
    found = sorted(p for p in root.glob("*") if (p / MANIFEST).is_file())
    return found[-1] if found else None


def run_backup(*, out: str | None, with_neo4j: bool, database: str | None) -> int:
    settings = get_settings()
    try:
        target = backup(
            settings,
            out=Path(out) if out else None,
            with_neo4j=with_neo4j,
            database=database or "",
        )
    except BackupError as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        return 1
    manifest = json.loads((target / MANIFEST).read_text(encoding="utf-8"))
    for name, meta in manifest["files"].items():
        print(f"  {name}: {meta['bytes']:,} bytes  sha256 {meta['sha256'][:16]}...")
    print(f"backup written to {target}")
    if not with_neo4j:
        print("graph not included: a restore rebuilds it from PostgreSQL (graph-rebuild)")
    return 0


def run_restore(*, source: str | None, with_neo4j: bool, database: str | None) -> int:
    settings = get_settings()
    path = Path(source) if source else latest()
    if path is None:
        print("no backup found in var/backups", file=sys.stderr)
        return 1
    try:
        manifest = restore(settings, path, with_neo4j=with_neo4j, database=database or "")
    except BackupError as exc:
        print(f"restore failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"restored {path} (made {manifest['created_at']}, revision {manifest['alembic_revision']})"
    )
    return 0
