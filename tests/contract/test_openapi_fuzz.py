"""Property-based contract tests: the running app against its own OpenAPI document.

Schemathesis generates valid and invalid requests for every documented operation and checks
that responses conform to the schema, never fail with a 5xx, and use documented status codes.
Runs against finwoven_test with real PostgreSQL and Neo4j (no mocks).
"""

from __future__ import annotations

import uuid

import pytest
import schemathesis
from hypothesis import HealthCheck
from hypothesis import settings as hypothesis_settings

from app.auth import machine_tokens
from app.core.settings import Settings

pytestmark = pytest.mark.usefixtures("migrated_db", "neo4j_available")


@pytest.fixture(scope="module")
def api_schema(settings: Settings, migrated_db: str, neo4j_available: None):
    from app.main import create_app

    return schemathesis.openapi.from_asgi("/api/openapi.json", create_app(settings))


@pytest.fixture(scope="module")
def machine_token(settings: Settings) -> str:
    # A random institution: RLS shows it nothing, which is what the fuzzer should see.
    return machine_tokens.issue(
        settings,
        institution_id=uuid.uuid4(),
        subject="contract-fuzz",
        scopes={"customer:read", "health:read"},
        minutes=10,
    )


schema = schemathesis.pytest.from_fixture("api_schema")

_FUZZ = hypothesis_settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)


@schema.parametrize()
@_FUZZ
def test_anonymous_requests_conform(case: schemathesis.Case) -> None:
    case.call_and_validate()


@schema.parametrize()
@_FUZZ
def test_machine_client_requests_conform(case: schemathesis.Case, machine_token: str) -> None:
    case.call_and_validate(headers={"authorization": f"Bearer {machine_token}"})
