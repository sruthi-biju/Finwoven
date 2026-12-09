"""Wealth fact-find storage (Phase 5A, WEALTH-01): bitemporal writes and as-of reads.

Writes never edit or delete: a new version closes the system interval of the current versions it
overlaps and re-inserts the parts outside its valid interval (the same sequenced update as
app.core.temporal.supersede, here on the async API connection). One database timestamp is used
for every row of a write. A version that is not verified never replaces a verified fact.

Reads take a bitemporal point (valid_at, known_at): what applied on that business date as the
platform knew it then. Table and column names come from the constants below, never from input.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.temporal import AsOf, as_of
from app.suitability.engine import Consent, Fact, Goal, Policy, Questionnaire

# Versioned wealth tables, the columns that identify one fact, and the columns a write may set.
KEYS: dict[str, tuple[str, ...]] = {
    "wealth_consent": ("party_id", "purpose"),
    "investor_fact": ("party_id", "fact_type"),
    "investor_goal": ("goal_key",),
    "questionnaire_response": ("party_id",),
}
_COMMON = ("institution_id", "party_id", "valid_from", "valid_to", "source", "recorded_by", "note")
COLUMNS: dict[str, frozenset[str]] = {
    "wealth_consent": frozenset((*_COMMON, "purpose", "status", "expires_on")),
    "investor_fact": frozenset(
        (
            *_COMMON,
            "fact_type",
            "amount_minor",
            "currency",
            "count_value",
            "flag_value",
            "verification_status",
        )
    ),
    "investor_goal": frozenset(
        (
            *_COMMON,
            "goal_key",
            "kind",
            "label",
            "target_amount_minor",
            "currency",
            "target_date",
            "priority",
            "status",
        )
    ),
    "questionnaire_response": frozenset(
        (*_COMMON, "questionnaire_id", "answers", "customer_confirmed", "review_due")
    ),
}
_SYSTEM = frozenset({"version_id", "system_from", "system_to"})


class VerifiedConflict(Exception):
    """The write would replace a verified version with one that is not verified."""


async def _insert(conn: AsyncConnection, table: str, values: dict[str, Any], ts: datetime) -> int:
    cols = [c for c in values if c in COLUMNS[table]]
    if len(cols) != len(values):
        raise ValueError(f"unexpected columns for {table}: {set(values) - COLUMNS[table]}")
    marks = ", ".join(f"CAST(:{c} AS jsonb)" if c == "answers" else f":{c}" for c in cols)
    row = (
        await conn.execute(
            text(
                f"INSERT INTO {table} ({', '.join(cols)}, system_from)"  # noqa: S608 - fixed names
                f" VALUES ({marks}, :system_from) RETURNING version_id"
            ),
            {**values, "system_from": ts},
        )
    ).one()
    return int(row.version_id)


async def supersede(conn: AsyncConnection, table: str, values: dict[str, Any]) -> dict[str, Any]:
    """Record a new version (see module doc). Returns the new version id, the ids it replaced
    and how many trimmed copies were re-inserted."""
    keys = KEYS[table]
    ts = (await conn.execute(text("SELECT clock_timestamp()"))).scalar_one()
    cond = " AND ".join(f"{k} = :k_{k}" for k in keys)
    rows = (
        await conn.execute(
            text(
                f"SELECT * FROM {table} WHERE {cond} AND system_to IS NULL"  # noqa: S608
                " AND daterange(valid_from, valid_to, '[)') && daterange(:lo, :hi, '[)')"
                " ORDER BY valid_from FOR UPDATE"
            ),
            {
                **{f"k_{k}": values[k] for k in keys},
                "lo": values["valid_from"],
                "hi": values.get("valid_to"),
            },
        )
    ).all()
    old = [dict(r._mapping) for r in rows]
    if (
        table == "investor_fact"
        and values.get("verification_status") != "verified"
        and any(r["verification_status"] == "verified" for r in old)
    ):
        raise VerifiedConflict(table)
    if old:
        await conn.execute(
            text(
                f"UPDATE {table} SET system_to = :ts WHERE version_id = ANY(:ids)"  # noqa: S608
            ),
            {"ts": ts, "ids": [r["version_id"] for r in old]},
        )
    lo: date = values["valid_from"]
    hi: date | None = values.get("valid_to")
    trimmed = 0
    for r in old:
        kept = {k: v for k, v in r.items() if k not in _SYSTEM}
        if table == "questionnaire_response":
            kept["answers"] = json.dumps(kept["answers"])
        if r["valid_from"] < lo:
            await _insert(conn, table, {**kept, "valid_to": lo}, ts)
            trimmed += 1
        if hi is not None and (r["valid_to"] is None or r["valid_to"] > hi):
            await _insert(conn, table, {**kept, "valid_from": hi}, ts)
            trimmed += 1
    version_id = await _insert(conn, table, values, ts)
    return {
        "version_id": version_id,
        "replaced": [r["version_id"] for r in old],
        "trimmed": trimmed,
    }


# ---------------------------------------------------------------- reads at a bitemporal point


async def load_consent(conn: AsyncConnection, party: str, point: AsOf) -> dict[str, Any] | None:
    row = (
        await conn.execute(
            text(
                "SELECT version_id, status, expires_on, valid_from, valid_to, system_from, source,"  # noqa: S608 - fixed predicate
                " note FROM wealth_consent c WHERE c.party_id = :party"
                f" AND c.purpose = 'wealth_fact_find' AND {as_of('c')}"
            ),
            {"party": party, **point.params()},
        )
    ).first()
    return dict(row._mapping) if row else None


async def load_facts(conn: AsyncConnection, party: str, point: AsOf) -> list[dict[str, Any]]:
    rows = (
        await conn.execute(
            text(
                "SELECT version_id, fact_type, amount_minor, currency, count_value, flag_value,"  # noqa: S608 - fixed predicate
                " verification_status, valid_from, valid_to, system_from, source, note"
                f" FROM investor_fact f WHERE f.party_id = :party AND {as_of('f')}"
                " ORDER BY fact_type"
            ),
            {"party": party, **point.params()},
        )
    ).all()
    return [dict(r._mapping) for r in rows]


async def load_goals(conn: AsyncConnection, party: str, point: AsOf) -> list[dict[str, Any]]:
    rows = (
        await conn.execute(
            text(
                "SELECT version_id, goal_key, kind, label, target_amount_minor, currency,"  # noqa: S608 - fixed predicate
                " target_date, priority, status, valid_from, valid_to, system_from, source, note"
                f" FROM investor_goal g WHERE g.party_id = :party AND {as_of('g')}"
                " ORDER BY target_date, priority, goal_key"
            ),
            {"party": party, **point.params()},
        )
    ).all()
    return [dict(r._mapping) for r in rows]


async def load_response(conn: AsyncConnection, party: str, point: AsOf) -> dict[str, Any] | None:
    row = (
        await conn.execute(
            text(
                "SELECT r.version_id, r.questionnaire_id, q.version AS questionnaire_version,"  # noqa: S608 - fixed predicate
                " q.status AS questionnaire_status, q.definition, r.answers,"
                " r.customer_confirmed, r.review_due, r.valid_from, r.valid_to, r.system_from,"
                " r.source, r.note"
                " FROM questionnaire_response r JOIN questionnaire_version q"
                "   ON q.institution_id = r.institution_id"
                "  AND q.questionnaire_id = r.questionnaire_id"
                f" WHERE r.party_id = :party AND {as_of('r')}"
            ),
            {"party": party, **point.params()},
        )
    ).first()
    return dict(row._mapping) if row else None


async def load_policy(conn: AsyncConnection, known_at: datetime) -> dict[str, Any] | None:
    """The policy approved at `known_at` (so a replay uses the policy then in force)."""
    row = (
        await conn.execute(
            text(
                "SELECT policy_id, version, label, thresholds, approval_basis FROM"
                " suitability_policy WHERE approved_at IS NOT NULL AND approved_at <= :k"
                " AND (retired_at IS NULL OR retired_at > :k)"
                " ORDER BY approved_at DESC LIMIT 1"
            ),
            {"k": known_at},
        )
    ).first()
    return dict(row._mapping) if row else None


async def load_stress(
    conn: AsyncConnection, party: str, point: AsOf
) -> tuple[bool | None, int | None]:
    """Repayment stress from core intelligence: the latest decision snapshot computed by
    `known_at` for a business date on or before `valid_at`. Unknown (None) when there is no
    snapshot or the feature is not known; never guessed."""
    row = (
        await conn.execute(
            text(
                "SELECT snapshot_id, features->'missed_repayments' AS missed"
                " FROM decision_snapshot WHERE party_id = :party AND valid_at <= :valid_at"
                " AND computed_at <= :known_at ORDER BY computed_at DESC LIMIT 1"
            ),
            {"party": party, **point.params()},
        )
    ).first()
    if row is None or not isinstance(row.missed, dict) or row.missed.get("status") != "known":
        return None, (row.snapshot_id if row else None)
    return bool(row.missed.get("value")), row.snapshot_id


# ---------------------------------------------------------------- rows -> engine inputs


def to_consent(row: dict[str, Any] | None) -> Consent | None:
    if row is None:
        return None
    return Consent(row["status"], row["valid_from"], row["expires_on"])


def to_facts(rows: list[dict[str, Any]]) -> dict[str, Fact]:
    return {
        r["fact_type"]: Fact(
            fact_type=r["fact_type"],
            verification_status=r["verification_status"],
            valid_from=r["valid_from"],
            amount_minor=r["amount_minor"],
            currency=r["currency"],
            count_value=r["count_value"],
            flag_value=r["flag_value"],
            version_id=r["version_id"],
        )
        for r in rows
    }


def to_goals(rows: list[dict[str, Any]]) -> list[Goal]:
    return [
        Goal(
            goal_key=r["goal_key"],
            kind=r["kind"],
            label=r["label"],
            target_amount_minor=r["target_amount_minor"],
            currency=r["currency"],
            target_date=r["target_date"],
            priority=r["priority"],
            status=r["status"],
            version_id=r["version_id"],
        )
        for r in rows
    ]


def to_questionnaire(row: dict[str, Any] | None) -> Questionnaire | None:
    if row is None:
        return None
    return Questionnaire(
        definition=row["definition"],
        status=row["questionnaire_status"],
        answers=row["answers"],
        customer_confirmed=row["customer_confirmed"],
        review_due=row["review_due"],
        version_id=row["version_id"],
        questionnaire_id=row["questionnaire_id"],
    )


def to_policy(row: dict[str, Any] | None) -> Policy | None:
    if row is None:
        return None
    return Policy.from_thresholds(
        row["thresholds"],
        policy_id=row["policy_id"],
        version=row["version"],
        approval_basis=row["approval_basis"],
    )


async def reproject(conn: AsyncConnection, institution_id: Any, party: str) -> None:
    """Queue a party.changed event so the worker re-projects the customer (goals, plans and
    declared interest appear in the graph); same transaction as the change."""
    await conn.execute(
        text(
            "INSERT INTO outbox_event (event_id, institution_id, aggregate_type,"
            " aggregate_id, event_type, payload) VALUES (:eid, :inst, 'party', :agg,"
            " 'party.changed', CAST(:payload AS jsonb))"
        ),
        {
            "eid": uuid.uuid4(),
            "inst": institution_id,
            "agg": str(party),
            "payload": json.dumps({"party_id": str(party)}),
        },
    )
