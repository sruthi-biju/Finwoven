"""Central temporal service (CORE-05): the handbook §5 salary example, half-open boundaries,
no visibility gaps at a correction, sequenced updates, and the verified-version rule."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg
import pytest
from psycopg import sql

from app.core import temporal
from app.core.settings import Settings
from app.ingestion.landing import set_scope

pytestmark = pytest.mark.integration

LAKH = 100_000 * 100  # one lakh rupees in paise
JAN = datetime(2026, 1, 2, 9, tzinfo=UTC)
JUL15 = datetime(2026, 7, 15, 9, tzinfo=UTC)


@pytest.fixture
def scope(
    settings: Settings, make_institution: Callable[[str], uuid.UUID]
) -> Iterator[tuple[psycopg.Connection, uuid.UUID, uuid.UUID]]:
    """A worker connection inside one transaction (rolled back) with one synthetic party."""
    inst = make_institution("temporal")
    party = uuid.uuid4()
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:  # type: ignore[arg-type]
        set_scope(conn, inst)
        conn.execute(
            "INSERT INTO party (party_id, institution_id, party_key, party_kind, display_name,"
            " status, source_system, source_record_id, source_version)"
            " VALUES (%s, %s, 'CIF0000001', 'person', 'Test Person (synthetic)', 'active',"
            " 'core_banking', 'cb.party.CIF0000001', 1)",
            (party, inst),
        )
        yield conn, inst, party
        conn.rollback()


def _inserter(conn: psycopg.Connection, inst: uuid.UUID) -> Callable[[str, dict[str, Any]], None]:
    def insert(table: str, values: dict[str, Any]) -> None:
        cols = ("institution_id", *values)
        conn.execute(
            sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(table),
                sql.SQL(", ").join(map(sql.Identifier, cols)),
                sql.SQL(", ").join(sql.Placeholder() * len(cols)),
            ),
            (inst, *values.values()),
        )

    return insert


def _income(
    party: uuid.UUID,
    record: str,
    amount_lakh: int,
    valid_from: date,
    valid_to: date | None = None,
    status: str = "verified",
    version: int = 1,
) -> dict[str, Any]:
    return {
        "fact_key": record.rsplit(".", 1)[-1],
        "party_id": party,
        "fact_type": "annual_income",
        "amount_minor": amount_lakh * LAKH,
        "currency": "INR",
        "verification_status": status,
        "valid_from": valid_from,
        "valid_to": valid_to,
        "source_system": "core_banking",
        "source_record_id": record,
        "source_version": version,
    }


def _write(
    conn: psycopg.Connection, inst: uuid.UUID, values: dict[str, Any], ts: datetime
) -> temporal.Superseded:
    with conn.transaction():
        return temporal.supersede(
            conn,
            inst,
            "financial_profile_fact",
            values,
            record={
                "source_system": values["source_system"],
                "source_record_id": values["source_record_id"],
            },
            insert=_inserter(conn, inst),
            ts=ts,
        )


def _income_at(
    conn: psycopg.Connection, party: uuid.UUID, valid_at: date, known_at: datetime
) -> list[int]:
    rows = conn.execute(
        "SELECT f.amount_minor FROM financial_profile_fact f WHERE f.party_id = %(party)s"
        " AND f.fact_type = 'annual_income' AND " + temporal.as_of("f", style="pyformat"),
        {"party": party, "valid_at": valid_at, "known_at": known_at},
    ).fetchall()
    return [r[0] // LAKH for r in rows]


def test_handbook_salary_example(scope: tuple[psycopg.Connection, uuid.UUID, uuid.UUID]) -> None:
    """Salary 12 lakh known from January; on July 15 it is verified that it became 18 lakh on
    June 1. As known June 20 it was 12 lakh on June 20; as known July 20 it was 18 lakh."""
    conn, inst, party = scope
    _write(conn, inst, _income(party, "cb.fact.INC1", 12, date(2026, 1, 1), status="declared"), JAN)
    done = _write(conn, inst, _income(party, "cb.fact.INC2", 18, date(2026, 6, 1)), JUL15)
    assert done.trimmed == 1 and len(done.replaced) == 1

    jun20 = date(2026, 6, 20)
    assert _income_at(conn, party, jun20, datetime(2026, 6, 20, tzinfo=UTC)) == [12]
    assert _income_at(conn, party, jun20, datetime(2026, 7, 20, tzinfo=UTC)) == [18]
    # The January-June part survives as its own corrected interval.
    assert _income_at(conn, party, date(2026, 3, 1), datetime(2026, 7, 20, tzinfo=UTC)) == [12]
    # Nothing is deleted: the original version is closed at July 15, not removed.
    rows = conn.execute(
        "SELECT valid_from, valid_to, system_from, system_to, amount_minor / %s"
        " FROM financial_profile_fact WHERE party_id = %s ORDER BY system_from, valid_from",
        (LAKH, party),
    ).fetchall()
    assert rows == [
        (date(2026, 1, 1), None, JAN, JUL15, 12),
        (date(2026, 1, 1), date(2026, 6, 1), JUL15, None, 12),
        (date(2026, 6, 1), None, JUL15, None, 18),
    ]


def test_boundaries_are_half_open(scope: tuple[psycopg.Connection, uuid.UUID, uuid.UUID]) -> None:
    conn, inst, party = scope
    _write(conn, inst, _income(party, "cb.fact.INC1", 12, date(2026, 1, 1), status="declared"), JAN)
    _write(conn, inst, _income(party, "cb.fact.INC2", 18, date(2026, 6, 1)), JUL15)
    later = datetime(2026, 8, 1, tzinfo=UTC)
    assert _income_at(conn, party, date(2026, 5, 31), later) == [12]
    assert _income_at(conn, party, date(2026, 6, 1), later) == [18]  # valid_from included
    assert _income_at(conn, party, date(2025, 12, 31), later) == []  # before validity
    # System time: the correction is visible from exactly July 15, and at every instant one
    # version applies (no gap between closing the old row and inserting the new ones).
    june3 = date(2026, 6, 3)
    assert _income_at(conn, party, june3, JUL15 - timedelta(microseconds=1)) == [12]
    assert _income_at(conn, party, june3, JUL15) == [18]
    assert _income_at(conn, party, date(2026, 2, 1), JUL15) == [12]
    assert _income_at(conn, party, june3, JAN - timedelta(microseconds=1)) == []


def test_sequenced_update_inside_an_interval(
    scope: tuple[psycopg.Connection, uuid.UUID, uuid.UUID],
) -> None:
    """A fact for March only splits the open January version into January-March and April on."""
    conn, inst, party = scope
    _write(conn, inst, _income(party, "cb.fact.INC1", 12, date(2026, 1, 1)), JAN)
    done = _write(
        conn, inst, _income(party, "cb.fact.INC2", 15, date(2026, 3, 1), date(2026, 4, 1)), JUL15
    )
    assert done.trimmed == 2
    now = datetime(2026, 8, 1, tzinfo=UTC)
    assert _income_at(conn, party, date(2026, 2, 15), now) == [12]
    assert _income_at(conn, party, date(2026, 3, 15), now) == [15]
    assert _income_at(conn, party, date(2026, 4, 1), now) == [12]


def test_record_correction_replaces_itself(
    scope: tuple[psycopg.Connection, uuid.UUID, uuid.UUID],
) -> None:
    conn, inst, party = scope
    _write(conn, inst, _income(party, "cb.fact.INC1", 12, date(2026, 1, 1)), JAN)
    done = _write(
        conn, inst, _income(party, "cb.fact.INC1", 13, date(2026, 1, 1), version=2), JUL15
    )
    assert done.closed_own == 1 and done.replaced == []
    assert _income_at(conn, party, date(2026, 3, 1), datetime(2026, 7, 1, tzinfo=UTC)) == [12]
    assert _income_at(conn, party, date(2026, 3, 1), datetime(2026, 8, 1, tzinfo=UTC)) == [13]


def test_unverified_never_replaces_verified(
    scope: tuple[psycopg.Connection, uuid.UUID, uuid.UUID],
) -> None:
    conn, inst, party = scope
    _write(conn, inst, _income(party, "cb.fact.INC1", 12, date(2026, 1, 1)), JAN)
    with pytest.raises(temporal.TemporalConflict):
        _write(
            conn,
            inst,
            _income(party, "crm.fact.INC9", 30, date(2026, 5, 1), status="declared"),
            JUL15,
        )
    # The refused write left nothing behind.
    count = conn.execute(
        "SELECT count(*) FROM financial_profile_fact WHERE party_id = %s", (party,)
    ).fetchone()
    assert count == (1,)
    assert _income_at(conn, party, date(2026, 6, 1), datetime(2026, 8, 1, tzinfo=UTC)) == [12]


def test_database_still_refuses_overlap(
    scope: tuple[psycopg.Connection, uuid.UUID, uuid.UUID],
) -> None:
    """Writers that bypass the service are stopped by the EXCLUDE constraint (ADR-029)."""
    conn, inst, party = scope
    _write(conn, inst, _income(party, "cb.fact.INC1", 12, date(2026, 1, 1)), JAN)
    with pytest.raises(psycopg.errors.ExclusionViolation), conn.transaction():
        _inserter(conn, inst)(
            "financial_profile_fact", _income(party, "cb.fact.INC2", 18, date(2026, 6, 1))
        )
