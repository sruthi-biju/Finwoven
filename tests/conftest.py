"""Shared test fixtures.

Safety guards (handbook GOV-02, CLAUDE.md):
- Integration tests only ever touch a PostgreSQL database whose name ends in `_test`.
- Neo4j tests write only nodes carrying a `test-<run id>` institution namespace and delete them.

Services: integration tests skip when PostgreSQL/Neo4j are unreachable, unless
FINWOVEN_TEST_REQUIRE_SERVICES=1 (set by `dev.py verify` and CI), in which case they fail.
"""

from __future__ import annotations

import os
import socket
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from urllib.parse import urlparse

import psycopg
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.settings import Settings
from finwoven_sim.params import SimParams

REQUIRE_SERVICES = os.environ.get("FINWOVEN_TEST_REQUIRE_SERVICES") == "1"
RUN_ID = uuid.uuid4().hex[:12]


def _reachable(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False


def _need(service: str, host: str, port: int) -> None:
    if _reachable(host, port):
        return
    message = f"{service} not reachable at {host}:{port}"
    if REQUIRE_SERVICES:
        pytest.fail(message)
    pytest.skip(message)


@pytest.fixture(scope="session")
def settings() -> Settings:
    s = Settings(env="test")
    test_db = s.pg_test_db
    if not test_db.endswith("_test"):
        raise RuntimeError(f"refusing to run tests against {test_db!r}: name must end in _test")
    return s.model_copy(
        update={
            "pg_db": test_db,
            "allowed_origins": "https://testserver",
            "login_max_attempts": 3,
            "login_window_seconds": 60,
        }
    )


@pytest.fixture(scope="session")
def pg_available(settings: Settings) -> None:
    _need("PostgreSQL", settings.pg_host, settings.pg_port)


@pytest.fixture(scope="session")
def neo4j_available(settings: Settings) -> None:
    parsed = urlparse(settings.neo4j_uri)
    _need("Neo4j", parsed.hostname or "127.0.0.1", parsed.port or 7687)


@pytest.fixture(scope="session")
def migrated_db(settings: Settings, pg_available: None) -> str:
    from app.devtools.migrate import pg_upgrade

    pg_upgrade(settings.pg_db)
    return settings.pg_db


@pytest.fixture
def migrator(settings: Settings, migrated_db: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        yield conn


def connect_as(settings: Settings, role: str) -> psycopg.Connection:
    return psycopg.connect(settings.pg_conninfo(role))  # type: ignore[arg-type]


@pytest.fixture
def make_institution(migrator: psycopg.Connection) -> Callable[[str], uuid.UUID]:
    """Create synthetic institutions for a test. Rows are unique per run; audit rows that
    reference them are append-only, so institutions are not deleted."""

    def _make(label: str = "inst") -> uuid.UUID:
        institution_id = uuid.uuid4()
        code = f"t-{RUN_ID}-{label}-{institution_id.hex[:6]}"[:40]
        migrator.execute(
            "INSERT INTO institution (institution_id, code, name) VALUES (%s, %s, %s)",
            (institution_id, code, f"Test institution {label}"),
        )
        return institution_id

    return _make


@pytest.fixture
def seed_institution(
    settings: Settings, migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> Callable[..., uuid.UUID]:
    """A fresh institution holding a loaded tiny lifecycle simulation (default defect rates).
    Its party.changed events are marked processed, so each test enqueues only what it needs."""
    from app.ingestion.load import load
    from finwoven_sim.lifecycle import simulate
    from finwoven_sim.store import store

    def _seed(label: str = "seeded", seed: int = 7, params: SimParams | None = None) -> uuid.UUID:
        inst = make_institution(label)
        store(settings, inst, simulate(seed, "tiny", params=params), database=settings.pg_db)
        with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
            load(conn, inst)
        migrator.execute(
            "UPDATE outbox_event SET processed_at = now() WHERE institution_id = %s"
            " AND processed_at IS NULL",
            (inst,),
        )
        return inst

    return _seed


@pytest.fixture
async def app_client(settings: Settings, migrated_db: str) -> AsyncIterator[AsyncClient]:
    from app.main import create_app

    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="https://testserver",
            headers={"origin": "https://testserver"},
        ) as client:
            yield client


@pytest.fixture
async def wealth_client(settings: Settings, migrated_db: str) -> AsyncIterator[AsyncClient]:
    """The app with FINWOVEN_FEATURE_WEALTH on (Phase 5)."""
    from app.main import create_app

    app = create_app(settings.model_copy(update={"feature_wealth": True}))
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="https://testserver",
            headers={"origin": "https://testserver"},
        ) as client:
            yield client


TEST_PASSWORD = "correct horse battery staple (synthetic)"


@pytest.fixture
def make_user(migrator: psycopg.Connection) -> Callable[..., dict[str, object]]:
    from app.auth.passwords import hash_password

    hashed = hash_password(TEST_PASSWORD)

    def _make(
        institution_id: uuid.UUID,
        role: str = "rm",
        active: bool = True,
        *,
        rm_key: str | None = None,
        branch_code: str | None = None,
    ) -> dict[str, object]:
        """rm_key / branch_code give an RM or manager their customer scope (Phase 4)."""
        user_id = uuid.uuid4()
        username = f"u-{user_id.hex[:16]}"
        migrator.execute(
            "INSERT INTO app_user (user_id, institution_id, username, display_name, role, "
            "password_hash, is_active, rm_key, branch_code)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                user_id,
                institution_id,
                username,
                f"Synthetic {role}",
                role,
                hashed,
                active,
                rm_key,
                branch_code,
            ),
        )
        return {
            "user_id": user_id,
            "username": username,
            "password": TEST_PASSWORD,
            "institution_id": institution_id,
            "role": role,
        }

    return _make


@pytest.fixture
def rm_of(migrator: psycopg.Connection) -> Callable[[uuid.UUID, str], tuple[str, str]]:
    """(rm_key, branch_code) of the RM a customer is assigned to today."""

    def _rm(institution_id: uuid.UUID, party_key: str) -> tuple[str, str]:
        row = migrator.execute(
            "SELECT r.rm_key, r.branch_code FROM rm_assignment a"
            " JOIN relationship_manager r USING (institution_id, rm_id)"
            " JOIN party p USING (institution_id, party_id)"
            " WHERE a.institution_id = %s AND p.party_key = %s AND a.system_to IS NULL"
            " AND a.valid_from <= CURRENT_DATE AND (a.valid_to IS NULL OR a.valid_to > CURRENT_DATE)",
            (institution_id, party_key),
        ).fetchone()
        assert row is not None, f"{party_key} has no RM today"
        return str(row[0]), str(row[1])

    return _rm


if os.name == "nt":  # psycopg async needs a selector loop on Windows

    @pytest.fixture(scope="session")
    def event_loop_policy() -> object:
        import asyncio

        return asyncio.WindowsSelectorEventLoopPolicy()  # type: ignore[attr-defined]
