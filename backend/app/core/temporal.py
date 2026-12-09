"""Central temporal service (CORE-05, handbook §5).

One place for the two bitemporal operations every other module needs:

* **Reads "as of"**: `as_of(alias)` is the SQL predicate for "what applied on business date V,
  as the platform knew it at instant K". Valid time is a half-open `date` interval
  `[valid_from, valid_to)`; system time is a half-open `timestamptz` interval
  `[system_from, system_to)`; NULL ends are open. `AsOf.resolve` validates the two points.
* **Writes**: `supersede` records new knowledge about a fact without editing or deleting any
  row. It closes the system interval of every current version it replaces and inserts the
  replacements with *one* system timestamp, so there is no instant at which the fact is
  invisible. It is a sequenced update: inside the new valid interval the new knowledge wins;
  outside it, the replaced versions are re-inserted trimmed (the handbook's salary example).

Per-fact serialization: the current versions that overlap the new interval are locked
(`FOR UPDATE`) before they are replaced, and each versioned table has a partial EXCLUDE
constraint (ADR-029) so two writers that both find no current row cannot both commit
overlapping versions: the second fails with an exclusion violation and nothing is written.

Rule: a version that is not `verified` never replaces a `verified` one (handbook §5: conflicting
unverified assertions must not be presented as resolved truth). That write is refused with
`TemporalConflict` and the caller reports it.

Table and column names come from the constant `FACT_KEYS` table, never from input.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

# Versioned tables and the columns that identify one fact in each (the same columns as the
# table's `<table>_no_current_overlap` constraint).
FACT_KEYS: dict[str, tuple[str, ...]] = {
    "rm_assignment": ("party_id",),
    "financial_profile_fact": ("party_id", "fact_type"),
    "ownership_assertion": ("subject_party_id", "object_party_id", "relation"),
    "account_holder": ("account_id", "party_id"),
    "deposit_terms": ("account_id",),
    "loan_terms": ("loan_id",),
    "card_limit": ("card_id",),
    "wealth_holding": ("holding_key",),
    "insurance_policy": ("policy_key",),
    "marketing_consent": ("party_id", "channel"),
}

# Columns never copied when a version is re-inserted trimmed.
_SYSTEM_COLUMNS = frozenset({"version_id", "institution_id", "system_from", "system_to"})


class TemporalConflict(Exception):
    """The write would replace a verified version with one that is not verified."""

    def __init__(self, table: str, version_ids: list[int]) -> None:
        super().__init__(f"{table}: would replace verified version(s)")
        self.table = table
        self.version_ids = version_ids


@dataclass(frozen=True)
class AsOf:
    """A bitemporal point: business date `valid_at`, knowledge instant `known_at` (UTC)."""

    valid_at: date
    known_at: datetime

    @classmethod
    def resolve(cls, valid_at: date | None, known_at: datetime | None, *, now: datetime) -> AsOf:
        """Defaults: today (UTC) and now. `known_at` must carry a time zone and must not be in
        the future: the platform cannot report knowledge it does not have yet."""
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        if known_at is None:
            known_at = now
        elif known_at.tzinfo is None:
            raise ValueError("known_at must include a UTC offset")
        known_at = known_at.astimezone(UTC)
        if known_at > now:
            raise ValueError("known_at is in the future")
        return cls(valid_at or now.astimezone(UTC).date(), known_at)

    def params(self) -> dict[str, Any]:
        return {"valid_at": self.valid_at, "known_at": self.known_at}


def as_of(alias: str, *, style: str = "named") -> str:
    """SQL predicate selecting the version of a bitemporal row visible at (valid_at, known_at).

    `style="named"` uses `:valid_at`/`:known_at` (SQLAlchemy text); `"pyformat"` uses
    `%(valid_at)s`/`%(known_at)s` (psycopg). `alias` is a fixed table alias, never input."""
    if not alias.isidentifier():
        raise ValueError("alias must be a plain identifier")
    if style == "named":
        v, k = ":valid_at", ":known_at"
    elif style == "pyformat":
        v, k = "%(valid_at)s", "%(known_at)s"
    else:
        raise ValueError("style must be 'named' or 'pyformat'")
    return (
        f"{alias}.valid_from <= {v} AND ({alias}.valid_to IS NULL OR {alias}.valid_to > {v}) "
        f"AND {alias}.system_from <= {k} AND ({alias}.system_to IS NULL OR {alias}.system_to > {k})"
    )


def system_now(conn: psycopg.Connection) -> datetime:
    """The database clock; one value is used for every row of one write."""
    row = conn.execute("SELECT clock_timestamp()").fetchone()
    assert row is not None
    ts: datetime = row[0]
    return ts


def close(
    conn: psycopg.Connection,
    inst: uuid.UUID,
    table: str,
    where: dict[str, Any],
    ts: datetime,
) -> list[dict[str, Any]]:
    """End the system time of the current version(s) matching `where`; returns them."""
    cond = sql.SQL(" AND ").join(
        sql.SQL("{} = {}").format(sql.Identifier(k), sql.Placeholder()) for k in where
    )
    cur = conn.cursor(row_factory=dict_row)
    return cur.execute(
        sql.SQL(
            "UPDATE {} SET system_to = %s WHERE institution_id = %s AND {}"
            " AND system_to IS NULL RETURNING *"
        ).format(sql.Identifier(table), cond),
        (ts, inst, *where.values()),
    ).fetchall()


@dataclass
class Superseded:
    """What one `supersede` call did, for issues and tests."""

    closed_own: int = 0
    replaced: list[int] = field(default_factory=list)  # version ids of other records
    trimmed: int = 0  # replaced versions re-inserted with a shorter valid interval


def supersede(
    conn: psycopg.Connection,
    inst: uuid.UUID,
    table: str,
    values: dict[str, Any],
    *,
    record: dict[str, Any] | None,
    insert: Any,
    ts: datetime | None = None,
) -> Superseded:
    """Record a new version of a fact (see module doc).

    `record` identifies the source record's own earlier versions (closed first: a corrected
    record replaces itself wholesale); None for snapshot tables whose fact key is the record.
    `insert(table, values)` writes one row; the service sets `system_from`. Must run inside a
    transaction (or savepoint) so a refused write leaves nothing behind."""
    keys = FACT_KEYS[table]
    ts = ts or system_now(conn)
    done = Superseded()
    if record:
        done.closed_own = len(close(conn, inst, table, record, ts))
    lo: date = values["valid_from"]
    hi: date | None = values.get("valid_to")
    fact = sql.SQL(" AND ").join(
        sql.SQL("{} = {}").format(sql.Identifier(k), sql.Placeholder()) for k in keys
    )
    cur = conn.cursor(row_factory=dict_row)
    rows = cur.execute(
        sql.SQL(
            "SELECT * FROM {} WHERE institution_id = %s AND {} AND system_to IS NULL"
            " AND daterange(valid_from, valid_to, '[)') && daterange(%s, %s, '[)')"
            " ORDER BY valid_from FOR UPDATE"
        ).format(sql.Identifier(table), fact),
        (inst, *(values[k] for k in keys), lo, hi),
    ).fetchall()
    if rows and "verification_status" in values and values["verification_status"] != "verified":
        verified = [r["version_id"] for r in rows if r.get("verification_status") == "verified"]
        if verified:
            raise TemporalConflict(table, verified)
    if rows:
        cur.execute(
            sql.SQL(
                "UPDATE {} SET system_to = %s WHERE institution_id = %s AND version_id = ANY(%s)"
            ).format(sql.Identifier(table)),
            (ts, inst, [r["version_id"] for r in rows]),
        )
    for old in rows:
        done.replaced.append(old["version_id"])
        kept = {k: v for k, v in old.items() if k not in _SYSTEM_COLUMNS}
        if old["valid_from"] < lo:
            insert(table, {**kept, "valid_to": lo, "system_from": ts})
            done.trimmed += 1
        if hi is not None and (old["valid_to"] is None or old["valid_to"] > hi):
            insert(table, {**kept, "valid_from": hi, "system_from": ts})
            done.trimmed += 1
    insert(table, {**values, "system_from": ts})
    return done
