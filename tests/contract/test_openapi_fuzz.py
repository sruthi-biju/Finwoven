"""Property-based contract tests: the running app against its own OpenAPI document.

Schemathesis generates valid and invalid requests for every documented operation and checks
that responses conform to the schema, never fail with a 5xx, and use documented status codes.
Runs against finwoven_test with real PostgreSQL and Neo4j (no mocks).
"""

from __future__ import annotations

import atexit
import uuid

import pytest
import schemathesis
import schemathesis.python.asgi as schemathesis_asgi
from anyio.from_thread import start_blocking_portal
from hypothesis import HealthCheck
from hypothesis import settings as hypothesis_settings

from app.auth import machine_tokens
from app.core.loop import loop_factory
from app.core.settings import Settings

pytestmark = pytest.mark.usefixtures("migrated_db", "neo4j_available")


def _use_app_event_loop_for_schemathesis() -> None:
    """Run the app inside schemathesis on the same event loop type as `dev.py run` does.

    schemathesis 4.35.2 serves ASGI apps from one shared anyio portal started with default
    options, which on Windows is the ProactorEventLoop that psycopg cannot use. Pre-start that
    portal with app.core.loop.loop_factory(). Uses schemathesis internals (_LOCK, _PORTAL,
    _STACK, _shutdown): re-check when upgrading schemathesis.
    """
    with schemathesis_asgi._LOCK:
        if schemathesis_asgi._PORTAL is None:
            schemathesis_asgi._PORTAL = schemathesis_asgi._STACK.enter_context(
                start_blocking_portal(backend_options={"loop_factory": loop_factory()})
            )
            atexit.register(schemathesis_asgi._shutdown)


@pytest.fixture(scope="module")
def api_schema(settings: Settings, migrated_db: str, neo4j_available: None):
    from app.main import create_app

    _use_app_event_loop_for_schemathesis()

    # Wealth on, so its routes are exercised too (with it off they only answer 404).
    app = create_app(settings.model_copy(update={"feature_wealth": True}))
    return schemathesis.openapi.from_asgi("/api/openapi.json", app)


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
