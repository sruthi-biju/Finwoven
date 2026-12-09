from __future__ import annotations

import pytest
from neo4j import READ_ACCESS, GraphDatabase

from app.core.settings import Settings
from app.devtools.migrate import load_cypher_migrations, neo4j_downgrade, neo4j_upgrade
from app.graph.queries import read_query

pytestmark = [pytest.mark.integration, pytest.mark.neo4j]

V0001 = {"customer_key", "product_key", "applied_event_id", "finwoven_migration_version"}
V0002 = {
    "party_key",
    "relationship_manager_key",
    "account_key",
    "product_offering_key",
    "product_holding_key",
    "deposit_key",
    "loan_key",
    "card_key",
    "policy_key",
    "wealth_holding_key",
    "complaint_key",
    "interaction_key",
    "financial_profile_fact_key",
    "ownership_assertion_key",
}
RETIRED_IN_V0003 = {"customer_key", "product_key"}
EXPECTED = (V0001 | V0002) - RETIRED_IN_V0003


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


def _state(settings: Settings) -> tuple[set[str], list[int]]:
    auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
    with GraphDatabase.driver(settings.neo4j_uri, auth=auth) as driver:
        with driver.session(database=settings.neo4j_database, default_access_mode=READ_ACCESS) as s:
            names = {r["name"] for r in s.run(read_query("schema.constraints")).data()}
            versions = [r["version"] for r in s.run(read_query("migrations.applied")).data()]
    return names, versions


def test_down_then_up_restores_ontology_constraints(
    settings: Settings, neo4j_available: None
) -> None:
    neo4j_upgrade(settings)
    try:
        assert neo4j_downgrade(settings, target=1) == [
            "V0003__party_projection",
            "V0002__ontology_v0",
        ]
        names, versions = _state(settings)
        assert names & V0002 == set()
        assert names >= V0001
        assert versions == [1]
        assert neo4j_downgrade(settings, target=1) == []  # nothing left above V0001
    finally:
        neo4j_upgrade(settings)
    names, versions = _state(settings)
    assert names >= EXPECTED
    assert versions == [m.version for m in load_cypher_migrations()]
