"""Synthetic marketing consent feed (Phase 3, owner decision D1 2026-12-09): loaded as a
bitemporal canonical fact, withdrawals keep history, and some persons have no consent at all
(which the engines must read as unknown, never as consent)."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import psycopg
import pytest

pytestmark = pytest.mark.integration


def test_consent_feed_loads_with_history(
    migrator: psycopg.Connection, seed_institution: Callable[..., uuid.UUID]
) -> None:
    inst = seed_institution("consent", seed=7)
    persons = migrator.execute(
        "SELECT count(*) FROM party WHERE institution_id = %s AND party_kind = 'person'", (inst,)
    ).fetchone()
    with_consent = migrator.execute(
        "SELECT count(DISTINCT party_id) FROM marketing_consent WHERE institution_id = %s",
        (inst,),
    ).fetchone()
    assert persons is not None and with_consent is not None
    assert 0 < with_consent[0] < persons[0]  # some persons have no consent records at all
    orgs = migrator.execute(
        "SELECT count(*) FROM marketing_consent m JOIN party p USING (institution_id, party_id)"
        " WHERE m.institution_id = %s AND p.party_kind = 'organization'",
        (inst,),
    ).fetchone()
    assert orgs == (0,)
    # A withdrawal closes the earlier record's valid interval instead of overwriting it.
    closed = migrator.execute(
        "SELECT count(*) FROM marketing_consent WHERE institution_id = %s"
        " AND system_to IS NULL AND valid_to IS NOT NULL",
        (inst,),
    ).fetchone()
    assert closed is not None and closed[0] >= 1
    overlaps = migrator.execute(
        "SELECT count(*) FROM marketing_consent a JOIN marketing_consent b"
        " ON a.institution_id = b.institution_id AND a.party_id = b.party_id"
        " AND a.channel = b.channel AND a.version_id < b.version_id"
        " AND a.system_to IS NULL AND b.system_to IS NULL"
        " AND daterange(a.valid_from, a.valid_to, '[)') && daterange(b.valid_from, b.valid_to, '[)')"
        " WHERE a.institution_id = %s",
        (inst,),
    ).fetchone()
    assert overlaps == (0,)
    issues = migrator.execute(
        "SELECT count(*) FROM data_quality_issue d JOIN source_record s"
        " ON s.institution_id = d.institution_id AND s.source_record_pk = d.source_record_pk"
        " WHERE d.institution_id = %s AND s.entity_type = 'marketing_consent'"
        " AND d.rule_code = 'temporal.superseded_other_record'",
        (inst,),
    ).fetchone()
    assert issues == (0,)
