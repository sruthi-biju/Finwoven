"""Static checks on Neo4j migration files (no database needed)."""

from __future__ import annotations

import re

from app.devtools.migrate import load_cypher_migrations

_CREATE = re.compile(r"CREATE CONSTRAINT (\w+) IF NOT EXISTS")
_DROP = re.compile(r"DROP CONSTRAINT (\w+) IF EXISTS")
RUNNER_OWNED = {"finwoven_migration_version"}


def test_every_up_has_a_down_that_drops_what_it_creates() -> None:
    migrations = load_cypher_migrations()
    assert [m.version for m in migrations] == list(range(1, len(migrations) + 1))
    for mig in migrations:
        created = {n for s in mig.statements for n in _CREATE.findall(s)}
        dropped = {n for s in mig.down_statements for n in _DROP.findall(s)}
        assert created - RUNNER_OWNED == dropped, f"V{mig.version:04d}"


def test_ontology_constraints_are_tenant_scoped() -> None:
    v2 = next(m for m in load_cypher_migrations() if m.name == "ontology_v0")
    assert v2.statements
    assert all("n.institution_id" in s for s in v2.statements)
