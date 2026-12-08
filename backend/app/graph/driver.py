"""Neo4j access for the API: read-access sessions only (ADR-018)."""

from __future__ import annotations

from typing import Any

from neo4j import READ_ACCESS, AsyncDriver, AsyncGraphDatabase, AsyncManagedTransaction
from neo4j.exceptions import ServiceUnavailable, SessionExpired

from app.core.logging import get_logger
from app.core.problems import Problem
from app.core.settings import Settings
from app.graph.queries import read_query

log = get_logger(__name__)


def create_driver(settings: Settings) -> AsyncDriver:
    return AsyncGraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password.get_secret_value()),
        max_connection_pool_size=10,
        connection_acquisition_timeout=5.0,
        connection_timeout=3.0,
        max_transaction_retry_time=settings.neo4j_retry_seconds,
    )


class GraphReader:
    """Runs allowlisted read queries in read-access sessions. It cannot write."""

    def __init__(self, driver: AsyncDriver, database: str) -> None:
        self._driver = driver
        self._database = database

    async def run(self, name: str, **params: Any) -> list[dict[str, Any]]:
        cypher = read_query(name)
        async with self._driver.session(
            database=self._database, default_access_mode=READ_ACCESS
        ) as session:

            async def work(tx: AsyncManagedTransaction) -> list[dict[str, Any]]:
                result = await tx.run(cypher, params)
                return [record.data() async for record in result]

            try:
                return await session.execute_read(work)
            except (ServiceUnavailable, SessionExpired) as exc:
                # The graph is a rebuildable projection: say it is unavailable (503) instead
                # of failing with a generic 500. PostgreSQL-backed reads keep working.
                log.warning("graph.unavailable", query=name, error=type(exc).__name__)
                raise Problem(
                    503,
                    "The relationship graph is temporarily unavailable. Try again shortly.",
                    title="Graph unavailable",
                    headers={"retry-after": "10"},
                ) from exc
