"""Backup and restore drill (GOV-02): a PostgreSQL backup of a seeded scratch database restores
to identical content after the data changed, refuses tampered files and a different match-key
secret, and never touches the dev or test databases."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from pydantic import SecretStr

from app.core.settings import Settings
from app.devtools import backup
from app.devtools.init_db import _superuser_conninfo, ensure_database, harden_schema
from app.devtools.migrate import pg_upgrade
from app.ingestion.load import load
from finwoven_sim.lifecycle import simulate
from finwoven_sim.store import store

pytestmark = pytest.mark.integration

# Content fingerprint: row counts plus an order-independent digest of key columns.
FINGERPRINT = """
    SELECT (SELECT count(*) FROM party), (SELECT count(*) FROM source_record),
           (SELECT count(*) FROM account_holder), (SELECT count(*) FROM data_quality_issue),
           (SELECT count(*) FROM outbox_event),
           (SELECT md5(string_agg(party_key || status, ',' ORDER BY party_key)) FROM party),
           (SELECT md5(string_agg(payload_sha256::text, ',' ORDER BY source_record_pk))
              FROM source_record)
"""


@pytest.fixture(scope="module")
def scratch(settings: Settings, migrated_db: str) -> Iterator[tuple[str, uuid.UUID]]:
    if not settings.pg_superuser_password.get_secret_value():
        pytest.skip("FINWOVEN_PG_SUPERUSER_PASSWORD not set")
    name = f"finwoven_drill_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(_superuser_conninfo(settings), autocommit=True) as conn:
        ensure_database(conn, name)
    harden_schema(settings, name)
    pg_upgrade(name)
    inst = uuid.uuid4()
    with psycopg.connect(settings.pg_conninfo("migrator", database=name), autocommit=True) as c:
        c.execute(
            "INSERT INTO institution (institution_id, code, name) VALUES (%s, 'drill', 'Drill')",
            (inst,),
        )
    store(settings, inst, simulate(3, "tiny"), database=name)
    with psycopg.connect(settings.pg_conninfo("worker", database=name), autocommit=True) as c:
        load(c, inst)
    yield name, inst
    with psycopg.connect(_superuser_conninfo(settings), autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def _fingerprint(settings: Settings, database: str) -> tuple[object, ...]:
    with psycopg.connect(_superuser_conninfo(settings, database)) as conn:
        row = conn.execute(FINGERPRINT).fetchone()
    assert row is not None
    return tuple(row)


def test_backup_then_restore_returns_identical_content(
    settings: Settings, scratch: tuple[str, uuid.UUID], tmp_path: Path
) -> None:
    db, inst = scratch
    before = _fingerprint(settings, db)
    assert before[0] > 0 and before[1] > 0
    target = backup.backup(settings, out=tmp_path / "b1", database=db)
    manifest = json.loads((target / backup.MANIFEST).read_text(encoding="utf-8"))
    assert manifest["postgres_database"] == db
    assert manifest["alembic_revision"] and manifest["neo4j_database"] is None
    assert set(manifest["files"]) == {backup.PG_FILE}

    # Damage the data after the backup: changed statuses and an extra event.
    with psycopg.connect(_superuser_conninfo(settings, db), autocommit=True) as conn:
        conn.execute("UPDATE party SET status = 'closed' WHERE status <> 'merged'")
        conn.execute(
            "INSERT INTO outbox_event (event_id, institution_id, aggregate_type, aggregate_id,"
            " event_type, payload) VALUES (%s, %s, 'party', 'x', 'party.changed', '{}')",
            (uuid.uuid4(), inst),
        )
    assert _fingerprint(settings, db) != before

    backup.restore(settings, target, database=db)
    assert _fingerprint(settings, db) == before
    # Roles and RLS survive the restore: the app role sees only its institution's rows.
    with psycopg.connect(settings.pg_conninfo("app", database=db)) as conn:
        assert conn.execute("SELECT count(*) FROM party").fetchone() == (0,)  # no scope set
        conn.execute("SELECT set_config('finwoven.institution_id', %s, true)", (str(inst),))
        assert conn.execute("SELECT count(*) FROM party").fetchone() == (before[0],)


def test_restore_refuses_tampering_and_a_different_secret(
    settings: Settings, scratch: tuple[str, uuid.UUID], tmp_path: Path
) -> None:
    db, _ = scratch
    target = backup.backup(settings, out=tmp_path / "b2", database=db)
    with pytest.raises(backup.BackupError, match="no Neo4j dump"):
        backup.restore(settings, target, database=db, with_neo4j=True)
    other = settings.model_copy(update={"match_key_secret": SecretStr("x" * 40)})
    with pytest.raises(backup.BackupError, match="MATCH_KEY_SECRET"):
        backup.restore(other, target, database=db)
    with (target / backup.PG_FILE).open("ab") as fh:
        fh.write(b"tampered")
    with pytest.raises(backup.BackupError, match="checksum"):
        backup.restore(settings, target, database=db)
    with pytest.raises(backup.BackupError, match="not empty"):
        backup.backup(settings, out=target, database=db)
