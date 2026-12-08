"""A Neo4j outage surfaces as a 503 problem, not a generic 500 (graph is a projection)."""

from __future__ import annotations

import time

import pytest

from app.core.problems import Problem
from app.core.settings import Settings
from app.graph.driver import GraphReader, create_driver


async def test_unreachable_graph_raises_503_problem() -> None:
    # Port 1 on loopback: nothing listens there, so the connection is refused at once.
    settings = Settings(_env_file=None, neo4j_uri="bolt://127.0.0.1:1", neo4j_retry_seconds=0)
    driver = create_driver(settings)
    try:
        started = time.monotonic()
        with pytest.raises(Problem) as info:
            await GraphReader(driver, "neo4j").run(
                "customer.graph", institution_id="x", customer_id="y"
            )
        assert time.monotonic() - started < 10
    finally:
        await driver.close()
    assert info.value.status == 503
    assert info.value.title == "Graph unavailable"
    assert info.value.headers["retry-after"] == "10"
