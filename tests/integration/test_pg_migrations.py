from __future__ import annotations

import psycopg
import pytest

from app.core.settings import Settings
from app.devtools.migrate import pg_downgrade, pg_upgrade

pytestmark = pytest.mark.integration

EXPECTED_TABLES = {
    "schema_info",
    "institution",
    "app_user",
    "user_session",
    "audit_event",
    "outbox_event",
    "job_lease",
    "projection_checkpoint",
}
RLS_TABLES = {
    "institution",
    "app_user",
    "user_session",
    "audit_event",
    "outbox_event",
    "party",
    "identity_review_case",
    "identity_case_record",
    "party_merge",
    "match_key",
}


def _tables(conn: psycopg.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
    ).fetchall()
    return {r[0] for r in rows}


def test_up_down_up_and_rerun_is_noop(settings: Settings, migrated_db: str) -> None:
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        assert _tables(conn) >= EXPECTED_TABLES
        pg_downgrade(migrated_db, "base")
        assert _tables(conn) & EXPECTED_TABLES == set()
        pg_upgrade(migrated_db)
        before = conn.execute("SELECT version_num FROM alembic_version").fetchall()
        pg_upgrade(migrated_db)  # re-run is a no-op
        after = conn.execute("SELECT version_num FROM alembic_version").fetchall()
        assert before == after
        assert _tables(conn) >= EXPECTED_TABLES
        assert "synthetic_customer" not in _tables(conn)  # retired in 0004


def test_rls_enabled_and_forced(settings: Settings, migrated_db: str) -> None:
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        rows = conn.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname = ANY(%s)",
            (list(RLS_TABLES),),
        ).fetchall()
    assert {r[0] for r in rows} == RLS_TABLES
    assert all(r[1] and r[2] for r in rows)


def test_timestamps_are_timestamptz(settings: Settings, migrated_db: str) -> None:
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        bad = conn.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND data_type = 'timestamp without time zone'"
        ).fetchall()
    assert bad == []


def test_schema_info_is_synthetic_and_guarded(settings: Settings, migrated_db: str) -> None:
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        assert conn.execute("SELECT value FROM schema_info WHERE key = 'data_mode'").fetchone() == (
            "synthetic",
        )
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE schema_info SET value = 'real' WHERE key = 'data_mode'")
