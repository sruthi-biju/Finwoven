"""Research feed loader (Phase 5B, WEALTH-02, handbook §18.5 event pipeline).

feed -> envelope check -> source check (registered, verified, rights) -> dedup by record id and
version, and by content hash -> payload validation -> sector/issuer mapping (unmapped is
rejected, never guessed) -> stage rules -> bitemporal versions. Every delivery is recorded in
research_record as accepted, duplicate or rejected with its reason, so nothing is silently lost.

Writes never edit or delete: a new version closes the system interval of the current versions it
overlaps and re-inserts the parts outside its valid interval, with one database timestamp. A
correction that keeps the original release date therefore replaces the value for the same
business dates, and a replay at an earlier knowledge time still shows what was known then.

Runs as finwoven_worker inside the caller's transaction (dev command, worker, tests).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from app.market_intelligence.contracts import (
    PAYLOADS,
    Catalog,
    ClassificationPayload,
    Envelope,
    EventPayload,
    ExposurePayload,
    MetricPayload,
    PricePayload,
    SentimentPayload,
    TermsPayload,
)

# Versioned tables and the columns that identify one fact in each.
KEYS: dict[str, tuple[str, ...]] = {
    "sector_metric_version": ("metric_key",),
    "market_event_version": ("event_key",),
    "issuer_sector": ("issuer_key",),
    "instrument_terms_version": ("instrument_key",),
    "instrument_exposure_version": ("instrument_key",),
}
_SYSTEM = frozenset({"version_id", "system_from", "system_to"})


class Rejected(Exception):
    """A delivery that is recorded but not used; the message is the stored reason."""


@dataclass
class LoadResult:
    accepted: int = 0
    duplicates: int = 0
    rejected: int = 0
    reasons: Counter[str] = field(default_factory=Counter)
    sectors: set[str] = field(default_factory=set)


def canonical_hash(env: Mapping[str, Any]) -> str:
    body = {k: env.get(k) for k in ("record_type", "payload", "excerpt")}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def set_scope(conn: psycopg.Connection, inst: uuid.UUID) -> None:
    conn.execute("SELECT set_config('finwoven.institution_id', %s, true)", (str(inst),))


def register_catalog(conn: psycopg.Connection, inst: uuid.UUID, catalog: Catalog) -> None:
    """Sources, sectors (parents first), issuers and instruments; existing keys are kept.
    A source is verified only when the catalog states how (verified_note)."""
    for s in catalog.sources:
        conn.execute(
            "INSERT INTO research_source (institution_id, source_key, name, kind, rights_note,"
            " excerpts_allowed, synthetic, verified_at, verified_note, freshness_days) VALUES"
            " (%s, %s, %s, %s, %s, %s, %s,"
            " CASE WHEN %s::text IS NULL THEN NULL ELSE clock_timestamp() END, %s, %s)"
            " ON CONFLICT (institution_id, source_key) DO NOTHING",
            (
                inst,
                s.source_key,
                s.name,
                s.kind,
                s.rights_note,
                s.excerpts_allowed,
                s.synthetic,
                s.verified_note,
                s.verified_note,
                s.freshness_days,
            ),
        )
    for sec in sorted(catalog.sectors, key=lambda x: x.parent_key is not None):
        conn.execute(
            "INSERT INTO sector (institution_id, sector_key, parent_key, name, description,"
            " synthetic) VALUES (%s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (institution_id, sector_key) DO NOTHING",
            (inst, sec.sector_key, sec.parent_key, sec.name, sec.description, sec.synthetic),
        )
    for i in catalog.issuers:
        conn.execute(
            "INSERT INTO issuer (institution_id, issuer_key, name, listed, synthetic)"
            " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (institution_id, issuer_key) DO NOTHING",
            (inst, i.issuer_key, i.name, i.listed, i.synthetic),
        )
    for ins in catalog.instruments:
        conn.execute(
            "INSERT INTO instrument (institution_id, instrument_key, issuer_key, name, family,"
            " currency, synthetic) VALUES (%s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (institution_id, instrument_key) DO NOTHING",
            (
                inst,
                ins.instrument_key,
                ins.issuer_key,
                ins.name,
                ins.family,
                ins.currency,
                ins.synthetic,
            ),
        )


def _insert(conn: psycopg.Connection, table: str, values: dict[str, Any], ts: datetime) -> None:
    cols = list(values)
    # JSON columns come back from SELECT * as dicts; send them back as jsonb.
    params = [Jsonb(v) if isinstance(v, dict) else v for v in values.values()]
    conn.execute(
        f"INSERT INTO {table} ({', '.join(cols)}, system_from)"  # noqa: S608 - fixed names
        f" VALUES ({', '.join(['%s'] * len(cols))}, %s)",
        [*params, ts],
    )


def supersede(conn: psycopg.Connection, table: str, values: dict[str, Any]) -> int:
    """Record a new version (see module doc); returns how many versions it replaced."""
    keys = KEYS[table]
    ts = conn.execute("SELECT clock_timestamp()").fetchone()[0]  # type: ignore[index]
    cond = " AND ".join(f"{k} = %s" for k in keys)
    lo: date = values["valid_from"]
    hi: date | None = values.get("valid_to")
    old = (
        conn.cursor(row_factory=dict_row)
        .execute(
            f"SELECT * FROM {table} WHERE {cond} AND system_to IS NULL"  # noqa: S608
            " AND daterange(valid_from, valid_to, '[)') && daterange(%s, %s, '[)')"
            " ORDER BY valid_from FOR UPDATE",
            [*(values[k] for k in keys), lo, hi],
        )
        .fetchall()
    )
    if old:
        conn.execute(
            f"UPDATE {table} SET system_to = %s WHERE version_id = ANY(%s)",  # noqa: S608
            (ts, [r["version_id"] for r in old]),
        )
    for r in old:
        kept = {k: v for k, v in r.items() if k not in _SYSTEM}
        if r["valid_from"] < lo:
            _insert(conn, table, {**kept, "valid_to": lo}, ts)
        if hi is not None and (r["valid_to"] is None or r["valid_to"] > hi):
            _insert(conn, table, {**kept, "valid_from": hi}, ts)
    _insert(conn, table, values, ts)
    return len(old)


class Loader:
    def __init__(self, conn: psycopg.Connection, inst: uuid.UUID) -> None:
        self.conn = conn
        self.inst = inst
        cur = conn.cursor(row_factory=dict_row)
        self.sources = {
            r["source_key"]: r
            for r in cur.execute(
                "SELECT source_id, source_key, verified_at, excerpts_allowed FROM research_source"
            ).fetchall()
        }
        self.sectors = {r[0] for r in conn.execute("SELECT sector_key FROM sector").fetchall()}
        self.issuers = {r[0] for r in conn.execute("SELECT issuer_key FROM issuer").fetchall()}
        self.instruments = {
            r[0] for r in conn.execute("SELECT instrument_key FROM instrument").fetchall()
        }

    def _record(self, env: Envelope, digest: str, outcome: str, reason: str | None) -> int:
        src = self.sources.get(env.source_key)
        row = self.conn.execute(
            "INSERT INTO research_record (institution_id, source_key, source_id, source_record_id,"
            " source_version, record_type, content_hash, payload, excerpt, outcome, reason)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING record_id",
            (
                self.inst,
                env.source_key,
                src["source_id"] if src else None,
                env.source_record_id,
                env.source_version,
                env.record_type,
                digest,
                Jsonb(env.payload),
                env.excerpt if outcome == "accepted" else None,
                outcome,
                reason,
            ),
        ).fetchone()
        assert row is not None
        return int(row[0])

    def _check_source(self, env: Envelope) -> None:
        src = self.sources.get(env.source_key)
        if src is None:
            raise Rejected("unregistered source")
        if src["verified_at"] is None:
            raise Rejected("unverified source")
        if env.excerpt and not src["excerpts_allowed"]:
            raise Rejected("excerpt not permitted by the source's rights")

    def _seen(self, env: Envelope, digest: str) -> bool:
        """True for a duplicate delivery; raises for a conflicting redelivery."""
        prior = self.conn.execute(
            "SELECT content_hash FROM research_record WHERE source_key = %s"
            " AND source_record_id = %s AND source_version = %s AND outcome = 'accepted'",
            (env.source_key, env.source_record_id, env.source_version),
        ).fetchone()
        if prior is not None:
            if prior[0] != digest:
                raise Rejected("conflicting redelivery: same record version, different content")
            return True
        same = self.conn.execute(
            "SELECT 1 FROM research_record WHERE content_hash = %s AND outcome = 'accepted'"
            " LIMIT 1",
            (digest,),
        ).fetchone()
        return same is not None

    def _map(self, sector_key: str, issuer_key: str | None = None) -> None:
        if sector_key not in self.sectors:
            raise Rejected(f"unmapped sector {sector_key}")
        if issuer_key is not None and issuer_key not in self.issuers:
            raise Rejected(f"unknown issuer {issuer_key}")

    def handle(self, raw: Mapping[str, Any], result: LoadResult) -> None:
        try:
            env = Envelope.model_validate(raw)
        except ValidationError as exc:
            # Not storable: the envelope itself is malformed.
            result.rejected += 1
            result.reasons[f"malformed envelope: {exc.errors()[0]['msg']}"[:120]] += 1
            return
        digest = canonical_hash(env.model_dump(mode="json"))
        try:
            with self.conn.transaction():
                self._check_source(env)
                if self._seen(env, digest):
                    self._record(env, digest, "duplicate", "duplicate delivery")
                    result.duplicates += 1
                    return
                try:
                    payload = PAYLOADS[env.record_type].model_validate(env.payload)
                except ValidationError as exc:
                    raise Rejected(f"invalid {env.record_type}: {exc.errors()[0]['msg']}") from None
                self._write(env, payload, digest, result)
                result.accepted += 1
        except Rejected as why:
            with self.conn.transaction():
                self._record(env, digest, "rejected", str(why)[:300])
            result.rejected += 1
            result.reasons[str(why).split(":")[0]] += 1

    def _write(self, env: Envelope, payload: Any, digest: str, result: LoadResult) -> None:
        if isinstance(payload, MetricPayload):
            self._map(payload.sector_key)
            record = self._record(env, digest, "accepted", None)
            start = payload.released_on if payload.kind == "historical" else payload.issued_at
            assert start is not None
            values = payload.model_dump()
            values["valid_from"] = start.date() if isinstance(start, datetime) else start
            supersede(
                self.conn,
                "sector_metric_version",
                {"institution_id": self.inst, "record_id": record, **values},
            )
            result.sectors.add(payload.sector_key)
        elif isinstance(payload, EventPayload):
            self._map(payload.sector_key, payload.issuer_key)
            current = self.conn.execute(
                "SELECT stage FROM market_event_version WHERE event_key = %s"
                " AND system_to IS NULL ORDER BY valid_from DESC LIMIT 1",
                (payload.event_key,),
            ).fetchone()
            if current and current[0] == "withdrawn" and payload.stage != "withdrawn":
                raise Rejected("event was withdrawn; a new event key is needed")
            record = self._record(env, digest, "accepted", None)
            supersede(
                self.conn,
                "market_event_version",
                {
                    "institution_id": self.inst,
                    "record_id": record,
                    "published_at": env.published_at,
                    "valid_from": env.published_at.date(),
                    **payload.model_dump(),
                },
            )
            result.sectors.add(payload.sector_key)
        elif isinstance(payload, SentimentPayload):
            self._map(payload.sector_key)
            record = self._record(env, digest, "accepted", None)
            self.conn.execute(
                "UPDATE sentiment_window SET system_to = clock_timestamp() WHERE sector_key = %s"
                " AND window_start = %s AND window_end = %s AND system_to IS NULL",
                (payload.sector_key, payload.window_start, payload.window_end),
            )
            values = payload.model_dump()
            cols = ["institution_id", "record_id", *values]
            self.conn.execute(
                f"INSERT INTO sentiment_window ({', '.join(cols)})"  # noqa: S608 - fixed names
                f" VALUES ({', '.join(['%s'] * len(cols))})",
                [self.inst, record, *values.values()],
            )
            result.sectors.add(payload.sector_key)
        elif isinstance(payload, ClassificationPayload):
            self._map(payload.sector_key, payload.issuer_key)
            record = self._record(env, digest, "accepted", None)
            supersede(
                self.conn,
                "issuer_sector",
                {
                    "institution_id": self.inst,
                    "record_id": record,
                    "issuer_key": payload.issuer_key,
                    "sector_key": payload.sector_key,
                    "valid_from": payload.valid_from,
                },
            )
            result.sectors.add(payload.sector_key)
        elif isinstance(payload, TermsPayload):
            self._instrument(payload.instrument_key)
            record = self._record(env, digest, "accepted", None)
            supersede(
                self.conn,
                "instrument_terms_version",
                {"institution_id": self.inst, "record_id": record, **payload.model_dump()},
            )
        elif isinstance(payload, ExposurePayload):
            self._instrument(payload.instrument_key)
            for key in payload.sectors:
                self._map(key)
            for key in payload.issuers:
                self._map(next(iter(payload.sectors)), key)
            record = self._record(env, digest, "accepted", None)
            values = payload.model_dump()
            supersede(
                self.conn,
                "instrument_exposure_version",
                {
                    "institution_id": self.inst,
                    "record_id": record,
                    **values,
                    "sectors": Jsonb(values["sectors"]),
                    "issuers": Jsonb(values["issuers"]),
                },
            )

        elif isinstance(payload, PricePayload):
            self._price(env, payload, digest)

    def _price(self, env: Envelope, payload: PricePayload, digest: str) -> None:
        """A dated price (wealth tracking, ADR-076); a redelivery for the same instrument and
        date closes the previous observation's system interval (a correction)."""
        self._instrument(payload.instrument_key)
        if env.published_at.date() < payload.price_date:
            raise Rejected("price published before its date")
        currency = self.conn.execute(
            "SELECT currency FROM instrument WHERE instrument_key = %s",
            (payload.instrument_key,),
        ).fetchone()
        if currency is None or currency[0] != payload.currency:
            raise Rejected("price currency differs from the instrument's currency")
        record = self._record(env, digest, "accepted", None)
        self.conn.execute(
            "UPDATE price_observation SET system_to = clock_timestamp()"
            " WHERE instrument_key = %s AND price_date = %s AND system_to IS NULL",
            (payload.instrument_key, payload.price_date),
        )
        self.conn.execute(
            "INSERT INTO price_observation (institution_id, instrument_key, price_date, kind,"
            " price_minor, currency, source_key, record_id, published_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                self.inst,
                payload.instrument_key,
                payload.price_date,
                payload.kind,
                payload.price_minor,
                payload.currency,
                env.source_key,
                record,
                env.published_at,
            ),
        )

    def _instrument(self, key: str) -> None:
        if key not in self.instruments:
            raise Rejected(f"unknown instrument {key}")


def load(
    conn: psycopg.Connection,
    inst: uuid.UUID,
    envelopes: Iterable[Mapping[str, Any]],
    catalog: Catalog | None = None,
) -> LoadResult:
    """Load one delivery in one transaction (each record in its own savepoint)."""
    result = LoadResult()
    with conn.transaction():
        set_scope(conn, inst)
        if catalog is not None:
            register_catalog(conn, inst, catalog)
        loader = Loader(conn, inst)
        for raw in envelopes:
            loader.handle(raw, result)
    return result
