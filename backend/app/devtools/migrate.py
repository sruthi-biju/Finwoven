"""`dev.py migrate`: Alembic (PostgreSQL, migrator role) then versioned Cypher (Neo4j).

Neo4j files are named V<NNNN>__<name>.cypher, applied once in order, recorded as
(:FinwovenMigration {version, name, checksum}); a changed checksum for an applied file fails.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config
from neo4j import WRITE_ACCESS, GraphDatabase

from app.core.settings import REPO_ROOT, Settings, get_settings
from app.graph.queries import read_query, write_query

ALEMBIC_INI = REPO_ROOT / "backend" / "alembic.ini"
NEO4J_DIR = REPO_ROOT / "migrations" / "neo4j"
_FILE = re.compile(r"^V(\d{4})__([a-z0-9_]+)\.cypher$")


@dataclass(frozen=True)
class CypherMigration:
    version: int
    name: str
    statements: tuple[str, ...]
    checksum: str


def alembic_config(database: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations" / "postgres"))
    cfg.attributes["database"] = database
    return cfg


def pg_upgrade(database: str, revision: str = "head") -> None:
    command.upgrade(alembic_config(database), revision)


def pg_downgrade(database: str, revision: str = "base") -> None:
    command.downgrade(alembic_config(database), revision)


def load_cypher_migrations(directory: Path = NEO4J_DIR) -> list[CypherMigration]:
    migrations: list[CypherMigration] = []
    for path in sorted(directory.glob("*.cypher")):
        match = _FILE.match(path.name)
        if not match:
            raise SystemExit(f"bad Neo4j migration file name: {path.name}")
        text = path.read_text(encoding="utf-8")
        body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))
        statements = tuple(s.strip() for s in body.split(";") if s.strip())
        migrations.append(
            CypherMigration(
                version=int(match.group(1)),
                name=match.group(2),
                statements=statements,
                checksum=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            )
        )
    versions = [m.version for m in migrations]
    if len(set(versions)) != len(versions):
        raise SystemExit("duplicate Neo4j migration versions")
    return migrations


def neo4j_upgrade(settings: Settings) -> list[str]:
    applied_now: list[str] = []
    auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
    with (
        GraphDatabase.driver(settings.neo4j_uri, auth=auth) as driver,
        driver.session(database=settings.neo4j_database, default_access_mode=WRITE_ACCESS) as s,
    ):
        rows = s.run(read_query("migrations.applied")).data()
        done = {int(r["version"]) for r in rows}
        checksums = {int(r["version"]): r["checksum"] for r in rows}
        for mig in load_cypher_migrations():
            if mig.version in done:
                if checksums.get(mig.version) != mig.checksum:
                    raise SystemExit(f"Neo4j migration V{mig.version:04d} changed after apply")
                continue
            for statement in mig.statements:
                s.run(statement).consume()
            s.run(
                write_query("migrations.record"),
                {"version": mig.version, "name": mig.name, "checksum": mig.checksum},
            ).consume()
            applied_now.append(f"V{mig.version:04d}__{mig.name}")
    return applied_now


def run(*, database: str | None = None, skip_neo4j: bool = False) -> int:
    settings = get_settings()
    target = database or settings.pg_db
    pg_upgrade(target)
    print(f"postgres: {target} at head")
    if not skip_neo4j:
        applied = neo4j_upgrade(settings)
        print(f"neo4j: applied {', '.join(applied) if applied else 'nothing (up to date)'}")
    return 0
