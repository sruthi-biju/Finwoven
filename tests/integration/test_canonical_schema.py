"""Migration 0003 guarantees: RLS, tenant-safe foreign keys, bitemporal non-overlap, immutable
source landing, exact money types, role privileges and the hidden simulator ground truth."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.core.settings import Settings
from app.devtools.migrate import pg_downgrade, pg_upgrade

pytestmark = pytest.mark.integration

NEW_TENANT_TABLES = {
    "source_record",
    "product_offering",
    "party",
    "party_identifier",
    "relationship_manager",
    "rm_assignment",
    "financial_profile_fact",
    "ownership_assertion",
    "account",
    "account_holder",
    "account_balance_snapshot",
    "deposit_terms",
    "txn",
    "loan",
    "loan_terms",
    "loan_schedule_item",
    "loan_repayment",
    "card",
    "card_limit",
    "card_statement",
    "wealth_holding",
    "insurance_policy",
    "interaction",
    "crm_opportunity",
    "complaint",
    "complaint_status_event",
    "data_quality_issue",
    "fx_rate",
}
PROV = ("core_banking", "SR-1", 1)


def _party(conn: psycopg.Connection, inst: uuid.UUID, key: str) -> uuid.UUID:
    party_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO party (party_id, institution_id, party_key, party_kind, display_name, status,"
        " source_system, source_record_id, source_version)"
        " VALUES (%s, %s, %s, 'person', 'Test Person (synthetic)', 'active', %s, %s, %s)",
        (party_id, inst, key, *PROV),
    )
    return party_id


def _account(conn: psycopg.Connection, inst: uuid.UUID, key: str) -> uuid.UUID:
    conn.execute(
        "INSERT INTO product_offering (institution_id, product_code, product_family, name)"
        " VALUES (%s, 'SAV-1', 'savings_account', 'Savings') ON CONFLICT DO NOTHING",
        (inst,),
    )
    account_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO account (account_id, institution_id, account_key, product_code, account_type,"
        " currency, opened_on, status, opening_balance_minor,"
        " source_system, source_record_id, source_version)"
        " VALUES (%s, %s, %s, 'SAV-1', 'savings_account', 'INR', '2026-01-01', 'active', 0,"
        " %s, %s, %s)",
        (account_id, inst, key, *PROV),
    )
    return account_id


def _holder(
    conn: psycopg.Connection,
    inst: uuid.UUID,
    account_id: uuid.UUID,
    party_id: uuid.UUID,
    valid: tuple[str, str | None],
    role: str = "primary",
) -> None:
    conn.execute(
        "INSERT INTO account_holder (institution_id, account_id, party_id, role, valid_from,"
        " valid_to, source_system, source_record_id, source_version)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (inst, account_id, party_id, role, *valid, *PROV),
    )


def test_new_tables_have_forced_rls(settings: Settings, migrator: psycopg.Connection) -> None:
    rows = migrator.execute(
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
        " WHERE relname = ANY(%s) AND relnamespace = 'public'::regnamespace",
        (list(NEW_TENANT_TABLES),),
    ).fetchall()
    assert {r[0] for r in rows} == NEW_TENANT_TABLES
    assert all(r[1] and r[2] for r in rows)


def test_money_columns_are_bigint_and_no_floats(migrator: psycopg.Connection) -> None:
    rows = migrator.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns"
        " WHERE table_schema = 'public' AND (column_name LIKE '%%\\_minor' OR data_type IN"
        " ('real', 'double precision', 'money'))"
    ).fetchall()
    assert rows, "expected money columns"
    assert [r for r in rows if r[2] != "bigint"] == []


def test_valid_time_overlap_rejected_for_current_versions(
    migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    inst = make_institution("bt")
    party = _party(migrator, inst, "CIF-1")
    acct = _account(migrator, inst, "ACC-1")
    _holder(migrator, inst, acct, party, ("2026-01-01", None))
    with pytest.raises(psycopg.errors.ExclusionViolation):
        _holder(migrator, inst, acct, party, ("2026-06-01", "2026-07-01"), role="joint")
    # Adjacent half-open intervals do not overlap.
    party2 = _party(migrator, inst, "CIF-2")
    _holder(migrator, inst, acct, party2, ("2025-01-01", "2026-01-01"), role="joint")


def test_correction_closes_system_time_then_new_version_allowed(
    migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    inst = make_institution("corr")
    party = _party(migrator, inst, "CIF-9")
    insert = (
        "INSERT INTO financial_profile_fact (institution_id, fact_key, party_id, fact_type,"
        " amount_minor, currency, verification_status, valid_from, valid_to,"
        " source_system, source_record_id, source_version)"
        " VALUES (%s, 'F-1', %s, 'annual_income', %s, 'INR', %s, '2026-01-01', NULL, %s, %s, %s)"
    )
    migrator.execute(insert, (inst, party, 1_200_000_00, "declared", *PROV))
    with pytest.raises(psycopg.errors.ExclusionViolation):
        migrator.execute(insert, (inst, party, 1_500_000_00, "verified", "core_banking", "SR-1", 2))
    migrator.execute(
        "UPDATE financial_profile_fact SET system_to = clock_timestamp()"
        " WHERE institution_id = %s AND fact_key = 'F-1' AND system_to IS NULL",
        (inst,),
    )
    migrator.execute(insert, (inst, party, 1_500_000_00, "verified", "core_banking", "SR-1", 2))
    rows = migrator.execute(
        "SELECT amount_minor, system_to IS NULL FROM financial_profile_fact"
        " WHERE institution_id = %s ORDER BY version_id",
        (inst,),
    ).fetchall()
    assert rows == [(1_200_000_00, False), (1_500_000_00, True)]  # history preserved


def test_one_primary_holder_at_a_time(
    migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    inst = make_institution("prim")
    a, b = _party(migrator, inst, "CIF-A"), _party(migrator, inst, "CIF-B")
    acct = _account(migrator, inst, "ACC-P")
    _holder(migrator, inst, acct, a, ("2026-01-01", None))
    with pytest.raises(psycopg.errors.ExclusionViolation):
        _holder(migrator, inst, acct, b, ("2026-03-01", None))
    _holder(migrator, inst, acct, b, ("2026-03-01", None), role="joint")


def test_foreign_keys_cannot_cross_institutions(
    migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    a, b = make_institution("fa"), make_institution("fb")
    party_a = _party(migrator, a, "CIF-X")
    acct_b = _account(migrator, b, "ACC-X")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        _holder(migrator, b, acct_b, party_a, ("2026-01-01", None))


def test_unknown_currency_and_unmarked_names_rejected(
    migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    inst = make_institution("chk")
    party = _party(migrator, inst, "CIF-C")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        migrator.execute(
            "INSERT INTO financial_profile_fact (institution_id, fact_key, party_id, fact_type,"
            " amount_minor, currency, verification_status, valid_from,"
            " source_system, source_record_id, source_version)"
            " VALUES (%s, 'F-2', %s, 'annual_income', 1, 'XYZ', 'declared', '2026-01-01',"
            " %s, %s, %s)",
            (inst, party, *PROV),
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        migrator.execute(
            "INSERT INTO party (party_id, institution_id, party_key, party_kind, display_name,"
            " status, source_system, source_record_id, source_version)"
            " VALUES (%s, %s, 'CIF-R', 'person', 'Real Looking Name', 'active', %s, %s, %s)",
            (uuid.uuid4(), inst, *PROV),
        )


def _land(conn: psycopg.Connection, inst: uuid.UUID, record_id: str) -> int:
    payload = {"party_key": "CIF-L"}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).digest()
    row = conn.execute(
        "INSERT INTO source_record (institution_id, source_system, source_record_id,"
        " source_version, entity_type, entity_key, event_type, schema_version, effective_at,"
        " source_emitted_at, payload, payload_sha256)"
        " VALUES (%s, 'core_banking', %s, 1, 'party', 'CIF-L', 'snapshot', 1, now(), now(), %s, %s)"
        " RETURNING source_record_pk",
        (inst, record_id, Jsonb(payload), digest),
    ).fetchone()
    assert row is not None
    return int(row[0])


def test_source_record_is_immutable_and_replay_safe(
    settings: Settings,
    migrator: psycopg.Connection,
    make_institution: Callable[[str], uuid.UUID],
) -> None:
    inst = make_institution("land")
    pk = _land(migrator, inst, "SR-L1")
    with pytest.raises(psycopg.errors.UniqueViolation):
        _land(migrator, inst, "SR-L1")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        migrator.execute(
            "UPDATE source_record SET payload = '{}'::jsonb WHERE source_record_pk = %s", (pk,)
        )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        migrator.execute("DELETE FROM source_record WHERE source_record_pk = %s", (pk,))
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        conn.execute("SELECT set_config('finwoven.institution_id', %s, true)", (str(inst),))
        conn.execute(
            "UPDATE source_record SET ingest_status = 'loaded', processed_at = now()"
            " WHERE source_record_pk = %s",
            (pk,),
        )
    status = migrator.execute(
        "SELECT ingest_status FROM source_record WHERE source_record_pk = %s", (pk,)
    ).fetchone()
    assert status == ("loaded",)


def test_app_role_is_read_only_on_facts(
    settings: Settings, make_institution: Callable[[str], uuid.UUID], migrator: psycopg.Connection
) -> None:
    inst = make_institution("ro")
    with psycopg.connect(settings.pg_conninfo("app")) as conn:
        conn.execute("SELECT set_config('finwoven.institution_id', %s, true)", (str(inst),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _party(conn, inst, "CIF-APP")
    with psycopg.connect(settings.pg_conninfo("app")) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT count(*) FROM source_record")
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        conn.execute("SELECT set_config('finwoven.institution_id', %s, true)", (str(inst),))
        _party(conn, inst, "CIF-WRK")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM party WHERE institution_id = %s", (inst,))


def test_worker_rls_blocks_writes_into_other_institution(
    settings: Settings, make_institution: Callable[[str], uuid.UUID]
) -> None:
    a, b = make_institution("wa"), make_institution("wb")
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        conn.execute("SELECT set_config('finwoven.institution_id', %s, true)", (str(a),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _party(conn, b, "CIF-OTHER")


@pytest.mark.parametrize("role", ["app", "worker"])
def test_sim_truth_hidden_from_runtime_roles(
    settings: Settings, migrated_db: str, role: str
) -> None:
    with psycopg.connect(settings.pg_conninfo(role)) as conn:  # type: ignore[arg-type]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT count(*) FROM sim_truth.record_truth")


def test_downgrade_to_0002_removes_phase1_objects(settings: Settings, migrated_db: str) -> None:
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        pg_downgrade(migrated_db, "0002")
        try:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                ).fetchall()
            }
            assert tables & NEW_TENANT_TABLES == set()
            assert "synthetic_customer" in tables
            schema = conn.execute(
                "SELECT 1 FROM pg_namespace WHERE nspname = 'sim_truth'"
            ).fetchone()
            assert schema is None
        finally:
            pg_upgrade(migrated_db)
