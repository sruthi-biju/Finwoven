"""Ingestion into the canonical model: every record decided, issues match injected defects,
identity only through CIF or verified cross-references, idempotent re-run, outbox events."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
import pytest

from app.core.settings import Settings
from app.ingestion.load import load
from finwoven_sim.lifecycle import simulate
from finwoven_sim.params import SimParams, hand_set_provenance
from finwoven_sim.store import store

pytestmark = pytest.mark.integration

# Which truth defect kind each rule is evidence of.
RULE_KIND = {
    "landing.duplicate_delivery": "duplicate_delivery",
    "landing.conflicting_duplicate": "conflicting_duplicate",
    "contract.invalid": "missing_field",
    "reference.orphan": "orphan_reference",
    "reference.unknown_currency": "unknown_currency",
    "identity.unverified_xref": "unverified_xref",
    "identity.xref_conflict": "xref_conflict",
    "reference.parent_not_loaded": "parent_not_loaded",
    "temporal.backdated_correction": "backdated_correction",
    "timeliness.late_arrival": "late_arrival",
    "identity.matched_link": "missing_xref",
    "identity.candidate_match": "partial_identity",
    "identity.possible_duplicate": "duplicate_onboarding",
}


@pytest.fixture(scope="module")
def loaded(settings: Settings, migrated_db: str) -> Iterator[uuid.UUID]:
    inst = uuid.uuid4()
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO institution (institution_id, code, name) VALUES (%s, %s, %s)",
            (inst, f"t-load-{inst.hex[:10]}", "Load test institution"),
        )
    # Raise defect rates so every kind appears at tiny scale.
    rates = {k: max(v, 0.05) for k, v in SimParams().defect_rates.items()}
    params = SimParams(defect_rates=rates, provenance=hand_set_provenance())
    store(settings, inst, simulate(5, "tiny", params=params))
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        load(conn, inst)
    yield inst
    # The outbox is shared by every test institution; take this module's events out of the
    # queue so worker tests that claim batches only see their own.
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        conn.execute(
            "UPDATE outbox_event SET processed_at = now() WHERE institution_id = %s"
            " AND processed_at IS NULL",
            (inst,),
        )


def test_every_record_is_decided(migrator: psycopg.Connection, loaded: uuid.UUID) -> None:
    rows = dict(
        migrator.execute(
            "SELECT ingest_status, count(*) FROM source_record WHERE institution_id = %s"
            " GROUP BY 1",
            (loaded,),
        ).fetchall()
    )
    assert rows.get("received", 0) == 0
    assert rows["loaded"] > 0 and rows["rejected"] > 0
    unexplained = migrator.execute(
        "SELECT count(*) FROM source_record s WHERE s.institution_id = %s"
        " AND s.ingest_status = 'rejected' AND NOT EXISTS (SELECT 1 FROM data_quality_issue d"
        " WHERE d.source_record_pk = s.source_record_pk AND d.severity <> 'info')",
        (loaded,),
    ).fetchone()
    assert unexplained == (0,)


def test_issues_are_evidence_of_injected_defects(
    migrator: psycopg.Connection, loaded: uuid.UUID
) -> None:
    rows = migrator.execute(
        "SELECT d.rule_code, t.defect_kinds FROM data_quality_issue d"
        " JOIN source_record s ON s.source_record_pk = d.source_record_pk"
        " JOIN sim_truth.record_truth t ON t.institution_id = s.institution_id"
        "  AND t.source_system = s.source_system AND t.source_record_id = s.source_record_id"
        "  AND t.source_version = s.source_version"
        " WHERE d.institution_id = %s",
        (loaded,),
    ).fetchall()
    assert rows
    wrong = [(rule, kinds) for rule, kinds in rows if RULE_KIND[rule] not in kinds]
    assert wrong == []
    assert {RULE_KIND[r] for r, _ in rows} >= {
        "duplicate_delivery",
        "missing_field",
        "orphan_reference",
        "unknown_currency",
        "late_arrival",
    }


def test_no_party_linked_through_unverified_reference(
    migrator: psycopg.Connection, loaded: uuid.UUID
) -> None:
    linked = migrator.execute(
        "SELECT count(*) FROM loan l JOIN source_record s"
        "  ON s.institution_id = l.institution_id AND s.source_system = l.source_system"
        "  AND s.source_record_id = l.source_record_id AND s.source_version = l.source_version"
        " JOIN party_identifier i ON i.institution_id = l.institution_id"
        "  AND i.id_source_system = 'loans' AND i.source_party_key = s.payload->>'borrower_source_key'"
        "  AND i.system_to IS NULL"
        " WHERE l.institution_id = %s AND NOT i.verified",
        (loaded,),
    ).fetchone()
    assert linked == (0,)


def test_rerun_is_a_no_op_and_outbox_has_party_events(
    settings: Settings, migrator: psycopg.Connection, loaded: uuid.UUID
) -> None:
    def counts() -> tuple[int, int]:
        row = migrator.execute(
            "SELECT (SELECT count(*) FROM txn WHERE institution_id = %s),"
            " (SELECT count(*) FROM data_quality_issue WHERE institution_id = %s)",
            (loaded, loaded),
        ).fetchone()
        assert row is not None
        return int(row[0]), int(row[1])

    before = counts()
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        again = load(conn, loaded)
    assert (again.loaded, again.rejected) == (0, 0)
    assert counts() == before
    events = migrator.execute(
        "SELECT count(DISTINCT aggregate_id) FROM outbox_event WHERE institution_id = %s"
        " AND event_type = 'party.changed'",
        (loaded,),
    ).fetchone()
    parties = migrator.execute(
        "SELECT count(*) FROM party WHERE institution_id = %s", (loaded,)
    ).fetchone()
    assert events == parties


def test_corrections_keep_history(migrator: psycopg.Connection, loaded: uuid.UUID) -> None:
    rows = migrator.execute(
        "SELECT fact_key, count(*) FILTER (WHERE system_to IS NULL),"
        " count(*) FILTER (WHERE system_to IS NOT NULL)"
        " FROM financial_profile_fact WHERE institution_id = %s GROUP BY 1",
        (loaded,),
    ).fetchall()
    assert rows
    assert all(current == 1 for _, current, _ in rows)
    assert any(history > 0 for _, _, history in rows)


def test_unlinkable_records_are_held_on_review_cases(
    settings: Settings, migrator: psycopg.Connection, loaded: uuid.UUID
) -> None:
    """Unverified or conflicting cross-references never link silently and never drop records:
    the records wait as `held` on an open review case (handbook §4 identity step 3)."""
    held = migrator.execute(
        "SELECT s.source_record_pk, c.reason, c.status FROM source_record s"
        " LEFT JOIN identity_case_record r ON r.institution_id = s.institution_id"
        "  AND r.source_record_pk = s.source_record_pk"
        " LEFT JOIN identity_review_case c ON c.institution_id = r.institution_id"
        "  AND c.case_id = r.case_id"
        " WHERE s.institution_id = %s AND s.ingest_status = 'held'",
        (loaded,),
    ).fetchall()
    assert held, "elevated defect rates must produce held records"
    assert all(status == "open" for _, _, status in held)
    truth = dict(
        migrator.execute(
            "SELECT s.source_record_pk, t.defect_kinds FROM source_record s"
            " JOIN sim_truth.record_truth t ON t.institution_id = s.institution_id"
            "  AND t.source_system = s.source_system AND t.source_record_id = s.source_record_id"
            "  AND t.source_version = s.source_version"
            " WHERE s.institution_id = %s AND s.ingest_status = 'held'",
            (loaded,),
        ).fetchall()
    )
    identity_kinds = {"unverified_xref", "xref_conflict", "parent_not_loaded", "partial_identity"}
    assert all(identity_kinds & set(truth[pk]) for pk, _, _ in held)
    reasons = dict(
        migrator.execute(
            "SELECT reason, count(*) FROM identity_review_case WHERE institution_id = %s"
            " GROUP BY 1",
            (loaded,),
        ).fetchall()
    )
    assert reasons.get("unverified_xref", 0) > 0
    conflicts = migrator.execute(
        "SELECT count(*) FROM identity_review_case WHERE institution_id = %s"
        " AND reason = 'xref_conflict'"
        " AND (current_party_id IS NULL OR candidate_party_id = current_party_id)",
        (loaded,),
    ).fetchone()
    assert conflicts == (0,)  # a conflict names both parties
    # Re-running ingestion leaves held records waiting and opens no duplicate cases.
    before = sum(reasons.values())
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        load(conn, loaded)
    after = migrator.execute(
        "SELECT count(*) FROM identity_review_case WHERE institution_id = %s", (loaded,)
    ).fetchone()
    assert after == (before,)
