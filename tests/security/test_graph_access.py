"""API graph access is read-only and allowlisted (ADR-018, GOV-01)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import neo4j.exceptions
import pytest
from neo4j import READ_ACCESS, AsyncDriver

from app.core.settings import Settings
from app.graph.driver import GraphReader, create_driver
from app.graph.queries import READ_QUERIES, WRITE_QUERIES, write_query

pytestmark = pytest.mark.security


def test_read_and_write_allowlists_do_not_overlap() -> None:
    assert not set(READ_QUERIES) & set(WRITE_QUERIES)
    for cypher in READ_QUERIES.values():
        upper = cypher.upper()
        for keyword in ("CREATE ", "MERGE ", "DELETE ", "SET ", "REMOVE ", "DROP ", "LOAD CSV"):
            assert keyword not in upper


def test_api_package_has_no_cypher_outside_allowlist() -> None:
    """Cypher keywords may appear only in graph/queries.py inside the backend app package."""
    import pathlib

    import app

    root = pathlib.Path(app.__file__).parent
    offenders = []
    for path in root.rglob("*.py"):
        if path.name == "queries.py" and path.parent.name == "graph":
            continue
        text = path.read_text(encoding="utf-8")
        if any(k in text for k in ("MATCH (", "MERGE (", "DETACH DELETE")):
            offenders.append(str(path))
    assert offenders == []


@pytest.fixture
async def driver(settings: Settings, neo4j_available: None) -> AsyncIterator[AsyncDriver]:
    d = create_driver(settings)
    yield d
    await d.close()


async def test_reader_refuses_unlisted_and_write_names() -> None:
    reader = GraphReader(driver=None, database="neo4j")  # type: ignore[arg-type]
    with pytest.raises(PermissionError):
        await reader.run("MATCH (n) DETACH DELETE n")
    with pytest.raises(PermissionError):
        await reader.run("customer.upsert")


@pytest.mark.integration
@pytest.mark.neo4j
async def test_api_graph_write_rejected_in_read_session(
    settings: Settings, driver: AsyncDriver
) -> None:
    async with driver.session(
        database=settings.neo4j_database, default_access_mode=READ_ACCESS
    ) as s:

        async def work(tx):  # type: ignore[no-untyped-def]
            await (
                await tx.run(
                    write_query("migrations.record"),
                    {"version": -1, "name": "should_fail", "checksum": "x"},
                )
            ).consume()

        with pytest.raises(neo4j.exceptions.Neo4jError):
            await s.execute_read(work)
