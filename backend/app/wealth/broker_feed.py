"""Broker feed contracts and loader (wealth tracking, proposed WEALTH-08, ADR-075).

A delivery is an envelope (provider, record id and version, type, payload). Payloads are strict:
exact minor units with an ISO currency, quantities as decimal strings (never binary floats),
known sides and kinds only. The loader then checks coverage before it keeps anything:

- the provider account must be authorised for at least one customer (broker_coverage), else the
  record is quarantined ("no authorised coverage"): nothing is guessed from names or amounts;
- ownership shares on one account may not exceed 100%, else quarantined ("ambiguous ownership");
- once every authorisation on the account has ended, new deliveries are quarantined ("access
  ended"): retrieval stops, history already loaded stays for audit;
- a redelivery of the same version with other content is rejected; an older version than the
  current one is rejected; a newer version closes the current row's system interval (a
  correction), so what was known before stays queryable.

Every delivery is logged in broker_record with its outcome and reason. Runs as finwoven_worker
inside the caller's transaction (dev command, worker, tests). Behind FINWOVEN_FEATURE_WEALTH.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator

Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
Minor = Annotated[int, Field(ge=0, le=2**63 - 1, strict=True)]


def _no_float(value: object) -> object:
    if isinstance(value, float):
        raise ValueError("binary floats are not allowed; send a decimal string")
    return value


Quantity = Annotated[Decimal, BeforeValidator(_no_float), Field(max_digits=24, decimal_places=8)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TradePayload(_Strict):
    account_ref: Key
    trade_key: Key
    instrument_key: Key
    side: Literal["buy", "sell", "transfer_in", "transfer_out", "corporate_action"]
    trade_date: date
    quantity: Quantity
    price_minor: Minor
    fees_minor: Minor
    tax_minor: Minor
    net_minor: Minor
    currency: Currency
    status: Literal["booked", "cancelled"] = "booked"

    @model_validator(mode="after")
    def _shape(self) -> TradePayload:
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if self.side == "corporate_action" and self.net_minor != 0:
            raise ValueError("a corporate action adds units at zero cost")
        return self


class IncomePayload(_Strict):
    account_ref: Key
    income_key: Key
    instrument_key: Key
    kind: Literal["dividend", "interest"]
    pay_date: date
    gross_minor: Minor
    tax_minor: Minor
    net_minor: Minor
    currency: Currency
    status: Literal["paid", "reversed"] = "paid"

    @model_validator(mode="after")
    def _net(self) -> IncomePayload:
        if self.net_minor != self.gross_minor - self.tax_minor:
            raise ValueError("net_minor must equal gross_minor - tax_minor")
        return self


class StatementPayload(_Strict):
    account_ref: Key
    instrument_key: Key
    as_of: date
    quantity: Quantity

    @model_validator(mode="after")
    def _qty(self) -> StatementPayload:
        if self.quantity < 0:
            raise ValueError("quantity must not be negative")
        return self


PAYLOADS: dict[str, type[_Strict]] = {
    "trade": TradePayload,
    "income": IncomePayload,
    "statement": StatementPayload,
}


class Envelope(_Strict):
    provider_key: Key
    source_record_id: Key
    source_version: Annotated[int, Field(ge=1)]
    record_type: Literal["trade", "income", "statement"]
    published_at: datetime
    payload: dict[str, object]

    @model_validator(mode="after")
    def _utc(self) -> Envelope:
        if self.published_at.tzinfo is None:
            raise ValueError("published_at must include a UTC offset")
        return self


class Rejected(Exception):
    def __init__(self, reason: str, outcome: str = "rejected") -> None:
        super().__init__(reason)
        self.outcome = outcome


@dataclass
class LoadResult:
    accepted: int = 0
    duplicates: int = 0
    rejected: int = 0
    quarantined: int = 0
    reasons: Counter[str] = field(default_factory=Counter)
    parties: set[uuid.UUID] = field(default_factory=set)


def content_hash(env: Mapping[str, Any]) -> str:
    body = {k: env.get(k) for k in ("record_type", "payload")}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


TABLE = {"trade": "broker_trade", "income": "broker_income", "statement": "broker_statement"}
IDENTITY = {
    "trade": ("trade_key",),
    "income": ("income_key",),
    "statement": ("account_ref", "instrument_key", "as_of"),
}


class Loader:
    def __init__(self, conn: psycopg.Connection, inst: uuid.UUID) -> None:
        self.conn = conn
        self.inst = inst
        self.instruments = {
            r[0]: r[1]
            for r in conn.execute("SELECT instrument_key, currency FROM instrument").fetchall()
        }

    def _log(self, env: Envelope, digest: str, outcome: str, reason: str | None) -> int:
        row = self.conn.execute(
            "INSERT INTO broker_record (institution_id, provider_key, source_record_id,"
            " source_version, record_type, content_hash, payload, outcome, reason)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING record_id",
            (
                self.inst,
                env.provider_key,
                env.source_record_id,
                env.source_version,
                env.record_type,
                digest,
                Jsonb(env.payload),
                outcome,
                reason,
            ),
        ).fetchone()
        assert row is not None
        return int(row[0])

    def _coverage(self, env: Envelope, account_ref: str) -> list[uuid.UUID]:
        rows = self.conn.execute(
            "SELECT party_id, ownership_bps, authorised_to FROM broker_coverage"
            " WHERE provider_key = %s AND account_ref = %s",
            (env.provider_key, account_ref),
        ).fetchall()
        if not rows:
            raise Rejected("no authorised coverage", "quarantined")
        day = env.published_at.date()
        active = [r for r in rows if r[2] is None or r[2] > day]
        if not active:
            raise Rejected("access ended", "quarantined")
        if sum(int(r[1]) for r in active) > 10000:
            raise Rejected("ambiguous ownership", "quarantined")
        return [r[0] for r in rows]

    def _seen(self, env: Envelope, digest: str) -> bool:
        prior = self.conn.execute(
            "SELECT content_hash FROM broker_record WHERE provider_key = %s"
            " AND source_record_id = %s AND source_version = %s AND outcome = 'accepted'",
            (env.provider_key, env.source_record_id, env.source_version),
        ).fetchone()
        if prior is None:
            return False
        if prior[0] != digest:
            raise Rejected("conflicting redelivery: same record version, different content")
        return True

    def handle(self, raw: Mapping[str, Any], result: LoadResult) -> None:
        try:
            env = Envelope.model_validate(raw)
        except ValidationError as exc:
            result.rejected += 1
            result.reasons[f"malformed envelope: {exc.errors()[0]['msg']}"[:120]] += 1
            return
        digest = content_hash(env.model_dump(mode="json"))
        try:
            with self.conn.transaction():
                if self._seen(env, digest):
                    self._log(env, digest, "duplicate", "duplicate delivery")
                    result.duplicates += 1
                    return
                try:
                    payload = PAYLOADS[env.record_type].model_validate(env.payload)
                except ValidationError as exc:
                    raise Rejected(f"invalid {env.record_type}: {exc.errors()[0]['msg']}") from None
                values = payload.model_dump()
                parties = self._coverage(env, values["account_ref"])
                key = values["instrument_key"]
                if key not in self.instruments:
                    raise Rejected(f"unknown instrument {key}")
                if "currency" in values and values["currency"] != self.instruments[key]:
                    raise Rejected("currency differs from the instrument's currency")
                self._write(env, digest, values)
                result.accepted += 1
                result.parties.update(parties)
        except Rejected as why:
            with self.conn.transaction():
                self._log(env, digest, why.outcome, str(why)[:300])
            if why.outcome == "quarantined":
                result.quarantined += 1
            else:
                result.rejected += 1
            result.reasons[str(why).split(":")[0]] += 1

    def _write(self, env: Envelope, digest: str, values: dict[str, Any]) -> None:
        table = TABLE[env.record_type]
        ident = IDENTITY[env.record_type]
        cond = " AND ".join(f"t.{k} = %s" for k in ident)
        current = self.conn.execute(
            f"SELECT t.version_id, r.source_version FROM {table} t"  # noqa: S608 - fixed names
            " JOIN broker_record r ON r.institution_id = t.institution_id"
            " AND r.record_id = t.record_id"
            f" WHERE t.provider_key = %s AND {cond} AND t.system_to IS NULL FOR UPDATE OF t",
            [env.provider_key, *(values[k] for k in ident)],
        ).fetchone()
        if current is not None and current[1] >= env.source_version:
            raise Rejected("older or equal version than the current one")
        record = self._log(env, digest, "accepted", None)
        if current is not None:
            self.conn.execute(
                f"UPDATE {table} SET system_to = clock_timestamp()"  # noqa: S608 - fixed names
                " WHERE version_id = %s",
                (current[0],),
            )
        cols = ["institution_id", "provider_key", "record_id", *values]
        self.conn.execute(
            f"INSERT INTO {table} ({', '.join(cols)})"  # noqa: S608 - fixed names
            f" VALUES ({', '.join(['%s'] * len(cols))})",
            [self.inst, env.provider_key, record, *values.values()],
        )


def load(
    conn: psycopg.Connection, inst: uuid.UUID, envelopes: Iterable[Mapping[str, Any]]
) -> LoadResult:
    """Load one delivery in one transaction (each record in its own savepoint)."""
    result = LoadResult()
    with conn.transaction():
        conn.execute("SELECT set_config('finwoven.institution_id', %s, true)", (str(inst),))
        loader = Loader(conn, inst)
        for raw in envelopes:
            loader.handle(raw, result)
    return result
