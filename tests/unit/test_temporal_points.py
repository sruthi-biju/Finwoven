"""AsOf point validation and the as-of SQL predicate (CORE-05)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from app.core.temporal import AsOf, as_of

NOW = datetime(2026, 7, 20, 10, 30, tzinfo=UTC)


def test_defaults_are_today_and_now() -> None:
    point = AsOf.resolve(None, None, now=NOW)
    assert point == AsOf(date(2026, 7, 20), NOW)


def test_known_at_is_converted_to_utc() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    point = AsOf.resolve(date(2026, 6, 20), datetime(2026, 7, 20, 9, 0, tzinfo=ist), now=NOW)
    assert point.known_at == datetime(2026, 7, 20, 3, 30, tzinfo=UTC)
    assert point.known_at.tzinfo == UTC


@pytest.mark.parametrize(
    ("known_at", "message"),
    [
        (NOW.replace(tzinfo=None), "UTC offset"),
        (NOW + timedelta(seconds=1), "in the future"),
    ],
    ids=["naive", "future"],
)
def test_bad_known_at_is_refused(known_at: datetime, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        AsOf.resolve(None, known_at, now=NOW)


def test_future_valid_date_is_allowed() -> None:
    """Valid time may be in the future (a scheduled change); knowledge time may not."""
    assert AsOf.resolve(date(2027, 1, 1), None, now=NOW).valid_at == date(2027, 1, 1)


def test_predicate_is_half_open_on_both_axes() -> None:
    sql = as_of("f")
    assert "f.valid_from <= :valid_at" in sql and "f.valid_to > :valid_at" in sql
    assert "f.system_from <= :known_at" in sql and "f.system_to > :known_at" in sql
    assert "%(valid_at)s" in as_of("f", style="pyformat")


@pytest.mark.parametrize("alias", ["f; DROP TABLE x", "1f", "f.x"])
def test_predicate_refuses_non_identifier_alias(alias: str) -> None:
    with pytest.raises(ValueError, match="plain identifier"):
        as_of(alias)
