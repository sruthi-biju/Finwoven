"""Row-level security on institution_id (ADR-017, GOV-01)."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import psycopg
import pytest

from app.core.settings import Settings
from tests_support import argon2_hash_for_tests

pytestmark = [pytest.mark.integration, pytest.mark.security]


def _seed_user(migrator: psycopg.Connection, institution_id: uuid.UUID, label: str) -> uuid.UUID:
    user_id = uuid.uuid4()
    migrator.execute(
        "INSERT INTO app_user (user_id, institution_id, username, display_name, role, password_hash)"
        " VALUES (%s, %s, %s, %s, 'rm', %s)",
        (
            user_id,
            institution_id,
            f"u-{user_id.hex[:12]}",
            f"Synthetic {label}",
            argon2_hash_for_tests(),
        ),
    )
    return user_id


def _scoped(conn: psycopg.Connection, institution_id: uuid.UUID | None) -> None:
    if institution_id is not None:
        conn.execute(
            "SELECT set_config('finwoven.institution_id', %s, true)", (str(institution_id),)
        )


@pytest.mark.parametrize("role", ["app", "worker"])
def test_rls_blocks_cross_tenant_reads(
    settings: Settings,
    migrator: psycopg.Connection,
    make_institution: Callable[[str], uuid.UUID],
    role: str,
) -> None:
    a, b = make_institution("a"), make_institution("b")
    migrator.execute(
        "INSERT INTO outbox_event (event_id, institution_id, aggregate_type, aggregate_id, event_type, payload)"
        " VALUES (%s, %s, 't', '1', 'test.event', '{}'), (%s, %s, 't', '2', 'test.event', '{}')",
        (uuid.uuid4(), a, uuid.uuid4(), b),
    )
    with psycopg.connect(settings.pg_conninfo(role)) as conn:  # type: ignore[arg-type]
        _scoped(conn, a)
        institutions = {r[0] for r in conn.execute("SELECT institution_id FROM institution")}
        assert institutions == {a}
        audit = conn.execute("SELECT count(*) FROM audit_event WHERE institution_id = %s", (b,))
        assert audit.fetchone() == (0,)


def test_app_cannot_read_other_tenant_users(
    settings: Settings, migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    a, b = make_institution("a"), make_institution("b")
    ua, ub = _seed_user(migrator, a, "a"), _seed_user(migrator, b, "b")
    with psycopg.connect(settings.pg_conninfo("app")) as conn:
        _scoped(conn, a)
        ids = {
            r[0]
            for r in conn.execute(
                "SELECT user_id FROM app_user WHERE user_id = ANY(%s)", ([ua, ub],)
            )
        }
    assert ids == {ua}


def test_rls_without_setting_returns_nothing(
    settings: Settings, migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    a = make_institution("a")
    _seed_user(migrator, a, "a")
    with psycopg.connect(settings.pg_conninfo("app")) as conn:
        for table in ("institution", "app_user", "user_session", "audit_event", "outbox_event"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,), table


def test_rls_blocks_cross_tenant_writes(
    settings: Settings, migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    a, b = make_institution("a"), make_institution("b")
    with psycopg.connect(settings.pg_conninfo("app")) as conn:
        _scoped(conn, a)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "INSERT INTO audit_event (institution_id, actor_type, action, outcome)"
                " VALUES (%s, 'system', 'test.write', 'success')",
                (b,),
            )


def test_setting_is_transaction_local(
    settings: Settings, migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    a = make_institution("a")
    with psycopg.connect(settings.pg_conninfo("app")) as conn:
        _scoped(conn, a)
        assert conn.execute("SELECT count(*) FROM institution").fetchone() == (1,)
        conn.commit()
        assert conn.execute("SELECT count(*) FROM institution").fetchone() == (0,)


@pytest.mark.parametrize("role", ["app", "worker"])
def test_app_roles_cannot_disable_rls_or_create_tables(
    settings: Settings, migrated_db: str, role: str
) -> None:
    with psycopg.connect(settings.pg_conninfo(role), autocommit=True) as conn:  # type: ignore[arg-type]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("ALTER TABLE app_user DISABLE ROW LEVEL SECURITY")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE sneaky (id int)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SET row_security = off; SELECT * FROM app_user")
        bypass = conn.execute(
            "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        assert bypass == (False, False, False, False)


def test_audit_event_is_append_only(
    settings: Settings, migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    a = make_institution("a")
    migrator.execute(
        "INSERT INTO audit_event (institution_id, actor_type, action, outcome) VALUES (%s, 'system', 't', 'success')",
        (a,),
    )
    for statement in (
        "UPDATE audit_event SET action = 'x' WHERE institution_id = %s",
        "DELETE FROM audit_event WHERE institution_id = %s",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="append-only"):
            migrator.execute(statement, (a,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        migrator.execute("TRUNCATE audit_event")
    with psycopg.connect(settings.pg_conninfo("app"), autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE audit_event SET action = 'x'")
