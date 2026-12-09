from __future__ import annotations

import pytest
from neo4j import READ_ACCESS, GraphDatabase

from app.core.settings import Settings
from app.devtools.migrate import load_cypher_migrations, neo4j_upgrade
from app.graph.queries import read_query

pytestmark = [pytest.mark.integration, pytest.mark.neo4j]

EXPECTED = {"customer_key", "product_key", "applied_event_id", "finwoven_migration_version"}


def test_files_parse() -> None:
    migrations = load_cypher_migrations()
    assert [m.version for m in migrations] == sorted(m.version for m in migrations)
    assert migrations[0].version == 1
    assert all(m.statements for m in migrations)


def test_upgrade_applies_constraints_once(settings: Settings, neo4j_available: None) -> None:
    neo4j_upgrade(settings)
    assert neo4j_upgrade(settings) == []  # second run is a no-op
    auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
    with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as driver:
        with driver.session(database=settings.neo4j_database, default_access_mode=READ_ACCESS) as s:
            names = {r["name"] for r in s.run(read_query("schema.constraints")).data()}
            applied = s.run(read_query("migrations.applied")).data()
    assert names >= EXPECTED
    assert [r["version"] for r in applied] == [m.version for m in load_cypher_migrations()]
