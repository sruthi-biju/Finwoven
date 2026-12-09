"""Load landed source records into the canonical model (CORE-01, handbook §4-§6).

Runs as finwoven_worker in one institution's RLS scope. Records are processed in arrival order
(source_emitted_at, then landing order). For each record:

1. Its payload is validated against the contract for (source_system, entity_type).
2. It is linked to a party only through the enterprise customer ID (CIF) or a *verified*
   cross-reference. Nothing is matched by name (probabilistic matching is Phase 2).
3. Canonical rows are written with provenance. Versioned facts close the previous version's
   system time and insert a new version; nothing is deleted. Overlapping valid intervals are
   refused by the database and recorded as issues.
4. Anything that cannot be loaded becomes a data_quality_issue and the record is marked
   `rejected`; a record whose parent has not arrived yet is retried at the end of the run and
   only then reported as an orphan.

Each chunk commits canonical rows, record statuses, issues and `party.changed` outbox events in
one transaction (transactional outbox). Re-running only processes records still `received`.
Issue details hold field names and reasons, never payload values.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any

import psycopg
from psycopg import sql
from pydantic import ValidationError

from app.core import temporal
from app.identity.matching import PartyKeys, decide
from app.ingestion import contracts as c
from app.ingestion.landing import set_scope

ID_NAMESPACE = uuid.UUID("5d0c7f0a-2b7e-4a39-9a8e-1f6f3f7c2d10")
CHUNK = 5_000
LATE_AFTER = timedelta(days=7)
MULTI_WRITE = frozenset({"loan", "cross_reference"})

# Data-quality rule codes (docs/ontology/ontology-v0.md). Reconciliation maps them to the
# simulator's defect kinds.
CONTRACT_INVALID = "contract.invalid"
ORPHAN = "reference.orphan"
PARENT_NOT_LOADED = "reference.parent_not_loaded"
UNKNOWN_CURRENCY = "reference.unknown_currency"
UNKNOWN_PRODUCT = "reference.unknown_product"
CURRENCY_MISMATCH = "consistency.currency_mismatch"
UNVERIFIED_XREF = "identity.unverified_xref"
XREF_CONFLICT = "identity.xref_conflict"
MATCHED_LINK = "identity.matched_link"
CANDIDATE_MATCH = "identity.candidate_match"
POSSIBLE_DUPLICATE = "identity.possible_duplicate"
OVERLAP = "temporal.overlap"
SUPERSEDED_OTHER = "temporal.superseded_other_record"
BACKDATED = "temporal.backdated_correction"
LATE = "timeliness.late_arrival"


class Reject(Exception):
    def __init__(self, rule: str, details: dict[str, Any], severity: str = "error") -> None:
        super().__init__(rule)
        self.rule, self.details, self.severity = rule, details, severity


class Hold(Exception):
    """The record cannot be linked until a person answers an identity question (handbook §4:
    ambiguous links go to review). It waits as `held` on a review case instead of being dropped.
    Either `case` (reason, source system, source key, candidate party, current party) opens or
    reuses a case, or `case_id` names the case a held parent already waits on."""

    def __init__(
        self,
        rule: str,
        details: dict[str, Any],
        *,
        severity: str = "warning",
        case: tuple[str, str, str, uuid.UUID | None, uuid.UUID | None] | None = None,
        case_id: int | None = None,
    ) -> None:
        super().__init__(rule)
        self.rule, self.details, self.severity = rule, details, severity
        self.case, self.case_id = case, case_id


class Defer(Exception):
    """A referenced parent has not been loaded yet; retry at the end of the run."""

    def __init__(self, ref: str, details: dict[str, Any]) -> None:
        super().__init__(ref)
        self.details = details


@dataclass
class LoadResult:
    loaded: int = 0
    rejected: int = 0
    superseded: int = 0
    held: int = 0
    issues: dict[str, int] = field(default_factory=dict)
    parties_changed: int = 0

    def count(self, rule: str) -> None:
        self.issues[rule] = self.issues.get(rule, 0) + 1


@dataclass
class _Record:
    pk: int
    source_system: str
    source_record_id: str
    source_version: int
    entity_type: str
    entity_key: str
    event_type: str
    effective_at: datetime
    emitted_at: datetime
    payload: dict[str, Any]

    @property
    def prov(self) -> dict[str, Any]:
        return {
            "source_system": self.source_system,
            "source_record_id": self.source_record_id,
            "source_version": self.source_version,
        }


def stable_id(institution_id: uuid.UUID, entity: str, key: str) -> uuid.UUID:
    return uuid.uuid5(ID_NAMESPACE, f"{institution_id}:{entity}:{key}")


def _jsonable(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    return value


def _token_bytes(tokens: c.IdentityTokens) -> dict[str, bytes]:
    return {k: bytes.fromhex(v) for k, v in tokens.model_dump().items() if v is not None}


class Loader:
    def __init__(self, conn: psycopg.Connection, institution_id: uuid.UUID) -> None:
        self.conn = conn
        self.inst = institution_id
        self.result = LoadResult()
        self.changed_parties: set[uuid.UUID] = set()
        # Deferred records per entity, in arrival order: later records about the same entity
        # (newer versions, follow-on intervals) wait behind the first, so history keeps its order.
        self.waiting: dict[tuple[str, str, str], list[int]] = {}
        self._sql: dict[tuple[str, tuple[str, ...]], sql.Composed] = {}
        self.handlers: dict[str, Callable[[_Record, Any], None]] = {
            "party": self.party,
            "relationship_manager": self.relationship_manager,
            "rm_assignment": self.rm_assignment,
            "profile_fact": self.profile_fact,
            "ownership_assertion": self.ownership_assertion,
            "account": self.account,
            "account_holder": self.account_holder,
            "balance_snapshot": self.balance_snapshot,
            "deposit_terms": self.deposit_terms,
            "transaction": self.transaction,
            "cross_reference": self.cross_reference,
            "source_customer": self.source_customer,
            "loan": self.loan,
            "loan_schedule_item": self.loan_schedule_item,
            "loan_repayment": self.loan_repayment,
            "card": self.card,
            "card_limit": self.card_limit,
            "card_statement": self.card_statement,
            "wealth_holding": self.wealth_holding,
            "insurance_policy": self.insurance_policy,
            "interaction": self.interaction,
            "marketing_consent": self.marketing_consent,
            "crm_opportunity": self.crm_opportunity,
            "complaint": self.complaint,
            "complaint_status": self.complaint_status,
        }

    # ------------------------------------------------------------------ caches
    def warm(self) -> None:
        q = self.conn.execute
        self.currencies = {r[0] for r in q("SELECT code FROM currency")}
        self.products = {r[0] for r in q("SELECT product_code FROM product_offering")}
        self.parties = {r[0]: r[1] for r in q("SELECT party_key, party_id FROM party")}
        self.rms = {r[0]: r[1] for r in q("SELECT rm_key, rm_id FROM relationship_manager")}
        self.accounts = {
            r[0]: (r[1], r[2]) for r in q("SELECT account_key, account_id, currency FROM account")
        }
        self.loans = {r[0]: r[1] for r in q("SELECT loan_key, loan_id FROM loan")}
        self.cards = {r[0]: r[1] for r in q("SELECT card_key, card_id FROM card")}
        self.complaints = {
            r[0]: r[1] for r in q("SELECT complaint_key, complaint_id FROM complaint")
        }
        self.identifiers: dict[tuple[str, str], tuple[uuid.UUID, bool]] = {
            (r[0], r[1]): (r[2], r[3])
            for r in q(
                "SELECT id_source_system, source_party_key, party_id, verified"
                " FROM party_identifier WHERE system_to IS NULL"
            )
        }
        self.holders: dict[uuid.UUID, set[uuid.UUID]] = {}
        for account_id, party_id in q(
            "SELECT account_id, party_id FROM account_holder WHERE system_to IS NULL"
        ):
            self.holders.setdefault(account_id, set()).add(party_id)
        self.versions: dict[tuple[str, str], int] = {
            (r[0], r[1]): r[2]
            for r in q(
                "SELECT source_system, source_record_id, max(source_version) FROM source_record"
                " WHERE ingest_status IN ('loaded', 'superseded') GROUP BY 1, 2"
            )
        }
        # Entities whose records wait on an identity review case, and the open cases by key.
        self.held_entities: dict[tuple[str, str, str], int] = {
            (r[0], r[1], r[2]): int(r[3])
            for r in q(
                "SELECT s.source_system, s.entity_type, s.entity_key, c.case_id"
                " FROM source_record s JOIN identity_case_record c"
                " ON c.institution_id = s.institution_id"
                " AND c.source_record_pk = s.source_record_pk"
                " WHERE s.ingest_status = 'held'"
            )
        }
        self.cases: dict[tuple[str, str, str], int] = {
            (r[0], r[1], r[2]): int(r[3])
            for r in q(
                "SELECT id_source_system, source_party_key, reason, case_id"
                " FROM identity_review_case WHERE status = 'open'"
            )
        }
        self.rejected_entities: set[tuple[str, str, str]] = {
            (r[0], r[1], r[2])
            for r in q(
                "SELECT source_system, entity_type, entity_key FROM source_record"
                " WHERE ingest_status = 'rejected'"
            )
        }

    # ------------------------------------------------------------------ sql helpers
    def _insert_sql(self, table: str, cols: tuple[str, ...]) -> sql.Composed:
        key = (table, cols)
        if key not in self._sql:
            self._sql[key] = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(table),
                sql.SQL(", ").join(map(sql.Identifier, ("institution_id", *cols))),
                sql.SQL(", ").join(sql.Placeholder() * (len(cols) + 1)),
            )
        return self._sql[key]

    def insert(self, table: str, values: dict[str, Any]) -> None:
        cols = tuple(values)
        self.conn.execute(
            self._insert_sql(table, cols), (self.inst, *(_jsonable(values[k]) for k in cols))
        )

    def close_current(self, table: str, where: dict[str, Any]) -> list[dict[str, Any]]:
        """End system time of the current version(s) matching `where`; returns them."""
        return temporal.close(self.conn, self.inst, table, where, temporal.system_now(self.conn))

    def versioned(
        self, table: str, where: dict[str, Any], values: dict[str, Any], rec: _Record
    ) -> None:
        """Record a version of a fact through the temporal service: the source record's own
        earlier versions are replaced, and inside the new valid interval the new knowledge
        replaces other records' versions of the same fact (trimmed outside it)."""
        self._supersede(table, values, rec, record=where)

    def terms_version(
        self, table: str, key: dict[str, Any], values: dict[str, Any], rec: _Record
    ) -> None:
        """Snapshot without its own interval: valid from the envelope's effective date. A later
        business change keeps the old terms as history ending at that date; a correction
        replaces the current version for its original validity."""
        effective = rec.effective_at.date()
        start = effective
        prev = self.conn.execute(
            sql.SQL(
                "SELECT valid_from FROM {} WHERE institution_id = %s AND {} AND system_to IS NULL"
                " AND valid_to IS NULL"
            ).format(
                sql.Identifier(table),
                sql.SQL(" AND ").join(
                    sql.SQL("{} = {}").format(sql.Identifier(k), sql.Placeholder()) for k in key
                ),
            ),
            (self.inst, *key.values()),
        ).fetchone()
        if prev is not None and (rec.event_type == "correction" or effective <= prev[0]):
            start = prev[0]
        self._supersede(table, {**values, "valid_from": start, "valid_to": None}, rec, record=None)

    def _supersede(
        self,
        table: str,
        values: dict[str, Any],
        rec: _Record,
        *,
        record: dict[str, Any] | None,
    ) -> None:
        try:
            with self.conn.transaction():
                done = temporal.supersede(
                    self.conn, self.inst, table, values, record=record, insert=self.insert
                )
        except psycopg.errors.ExclusionViolation:
            raise Reject(OVERLAP, {"table": table}) from None
        except temporal.TemporalConflict:
            raise Reject(
                OVERLAP, {"table": table, "reason": "would replace a verified version"}
            ) from None
        if done.replaced and record is not None:
            self.issue(
                rec,
                SUPERSEDED_OTHER,
                "info",
                {"table": table, "versions": len(done.replaced), "trimmed": done.trimmed},
            )

    def event(self, table: str, key: dict[str, Any], values: dict[str, Any], rec: _Record) -> None:
        if rec.source_version > 1:
            self.close_current(table, key)
        self.insert(table, values)

    def upsert(self, table: str, conflict: str, values: dict[str, Any]) -> None:
        cols = tuple(values)
        updates = sql.SQL(", ").join(
            sql.SQL("{0} = EXCLUDED.{0}").format(sql.Identifier(k)) for k in cols if k != conflict
        )
        query = sql.SQL(
            "INSERT INTO {t} ({cols}) VALUES ({vals}) ON CONFLICT (institution_id, {k})"
            " DO UPDATE SET {u}, updated_at = now(), ingested_at = now()"
            " WHERE {t}.source_record_id <> EXCLUDED.source_record_id"
            " OR {t}.source_version <= EXCLUDED.source_version"
        ).format(
            t=sql.Identifier(table),
            cols=sql.SQL(", ").join(map(sql.Identifier, ("institution_id", *cols))),
            vals=sql.SQL(", ").join(sql.Placeholder() * (len(cols) + 1)),
            k=sql.Identifier(conflict),
            u=updates,
        )
        self.conn.execute(query, (self.inst, *(_jsonable(values[k]) for k in cols)))

    # ------------------------------------------------------------------ resolution
    def currency(self, code: str, field_name: str = "currency") -> str:
        if code not in self.currencies:
            raise Reject(UNKNOWN_CURRENCY, {"field": field_name})
        return code

    def product(self, code: str) -> str:
        if code not in self.products:
            raise Reject(UNKNOWN_PRODUCT, {"field": "product_code"})
        return code

    def parent(
        self,
        cache: dict[str, Any],
        key: str,
        *,
        system: str,
        entity_type: str,
        field_name: str,
    ) -> Any:
        if key in cache:
            return cache[key]
        held = self.held_entities.get((system, entity_type, key))
        if held is not None:
            raise Hold(
                PARENT_NOT_LOADED, {"field": field_name, "parent": entity_type}, case_id=held
            )
        if (system, entity_type, key) in self.rejected_entities:
            raise Reject(PARENT_NOT_LOADED, {"field": field_name, "parent": entity_type})
        raise Defer(field_name, {"field": field_name, "parent": entity_type})

    def party_by_cif(self, key: str, field_name: str = "party_key") -> uuid.UUID:
        if key in self.parties:
            found: uuid.UUID = self.parties[key]
            return found
        raise Defer(field_name, {"field": field_name, "parent": "party"})

    def party_by_source_key(self, system: str, key: str, field_name: str) -> uuid.UUID:
        link = self.identifiers.get((system, key))
        if link is None:
            case_id = self.cases.get((system, key, "candidate_match"))
            if case_id is not None:
                raise Hold(CANDIDATE_MATCH, {"field": field_name}, case_id=case_id)
            raise Defer(field_name, {"field": field_name, "parent": "cross_reference"})
        party_id, verified = link
        if not verified:
            raise Hold(
                UNVERIFIED_XREF,
                {"field": field_name},
                case=("unverified_xref", system, key, party_id, None),
            )
        return party_id

    def account(self, rec: _Record, p: c.AccountRecord) -> None:
        self.product(p.product_code)
        self.currency(p.currency)
        account_id = stable_id(self.inst, "account", p.account_key)
        self.upsert(
            "account",
            "account_key",
            {
                "account_id": account_id,
                "account_key": p.account_key,
                "product_code": p.product_code,
                "account_type": p.account_type,
                "currency": p.currency,
                "opened_on": p.opened_on,
                "closed_on": p.closed_on,
                "status": p.status,
                "opening_balance_minor": p.opening_balance_minor,
                **rec.prov,
            },
        )
        self.accounts[p.account_key] = (account_id, p.currency)
        self.changed_parties.update(self.holders.get(account_id, set()))

    def _account(self, key: str, field_name: str = "account_key") -> tuple[uuid.UUID, str]:
        found: tuple[uuid.UUID, str] = self.parent(
            self.accounts,
            key,
            system="core_banking",
            entity_type="account",
            field_name=field_name,
        )
        return found

    # ------------------------------------------------------------------ parties
    def party(self, rec: _Record, p: c.PartyRecord) -> None:
        party_id = stable_id(self.inst, "party", p.party_key)
        self.upsert(
            "party",
            "party_key",
            {
                "party_id": party_id,
                "party_key": p.party_key,
                "party_kind": p.party_kind,
                "display_name": p.display_name,
                "status": p.status,
                "segment": p.segment,
                "customer_since": p.customer_since,
                "registration_number": p.registration_number,
                **rec.prov,
            },
        )
        self.parties[p.party_key] = party_id
        self.changed_parties.add(party_id)
        if p.identity_tokens is not None:
            keys = _token_bytes(p.identity_tokens)
            self.store_match_keys(rec, rec.source_system, p.party_key, party_id, keys)
            others = [c for c in self.candidates(keys) if c.party_id != party_id]
            found = decide(keys, others)
            if found.outcome != "none":  # never merged automatically: a person decides
                self.issue(rec, POSSIBLE_DUPLICATE, "warning", {"rule": found.rule})
                self.open_case(
                    rec,
                    (
                        "possible_duplicate",
                        rec.source_system,
                        p.party_key,
                        found.party_ids[0],
                        party_id,
                    ),
                    {"rule": found.rule, "matched": list(found.matched)},
                )

    def relationship_manager(self, rec: _Record, p: c.RelationshipManagerRecord) -> None:
        rm_id = stable_id(self.inst, "rm", p.rm_key)
        self.upsert(
            "relationship_manager",
            "rm_key",
            {
                "rm_id": rm_id,
                "rm_key": p.rm_key,
                "display_name": p.display_name,
                "branch_code": p.branch_code,
                **rec.prov,
            },
        )
        self.rms[p.rm_key] = rm_id

    def cross_reference(self, rec: _Record, p: c.CrossReference) -> None:
        party_id = self.party_by_cif(p.party_key)
        existing = self.identifiers.get((p.source_system.value, p.source_party_key))
        if existing and existing[0] != party_id and existing[1] and p.verified:
            raise Hold(
                XREF_CONFLICT,
                {"field": "party_key", "reason": "verified link to a different party exists"},
                severity="error",
                case=(
                    "xref_conflict",
                    p.source_system.value,
                    p.source_party_key,
                    party_id,
                    existing[0],
                ),
            )
        self.close_current(
            "party_identifier",
            {"id_source_system": p.source_system.value, "source_party_key": p.source_party_key},
        )
        self.insert(
            "party_identifier",
            {
                "party_id": party_id,
                "id_source_system": p.source_system.value,
                "source_party_key": p.source_party_key,
                "verified": p.verified,
                **rec.prov,
            },
        )
        self.identifiers[(p.source_system.value, p.source_party_key)] = (party_id, p.verified)
        if not p.verified:  # stored as evidence, never used to link records until reviewed
            self.issue(rec, UNVERIFIED_XREF, "info", {"field": "verified"})
            self.open_case(
                rec, ("unverified_xref", p.source_system.value, p.source_party_key, party_id, None)
            )

    def source_customer(self, rec: _Record, p: c.SourceCustomer) -> None:
        """A product system's customer: keep its match keys; if no cross-reference links it,
        try the approved match rules (auto-link only on R1, otherwise a review case)."""
        system, key = rec.source_system, p.source_party_key
        keys = _token_bytes(p.identity_tokens)
        self.store_match_keys(rec, system, key, None, keys)
        if (system, key) in self.identifiers or any(
            (system, key, reason) in self.cases for reason in ("unverified_xref", "candidate_match")
        ):
            return  # already linked, or a person is already deciding
        found = decide(keys, self.candidates(keys))
        if found.outcome == "auto_link" and found.party_id is not None:
            self.insert(
                "party_identifier",
                {
                    "party_id": found.party_id,
                    "id_source_system": system,
                    "source_party_key": key,
                    "verified": True,
                    "link_method": "matched",
                    **rec.prov,
                },
            )
            self.identifiers[(system, key)] = (found.party_id, True)
            self.changed_parties.add(found.party_id)
            self.issue(rec, MATCHED_LINK, "info", {"rule": found.rule})
        elif found.outcome == "review":
            self.issue(rec, CANDIDATE_MATCH, "warning", {"rule": found.rule})
            self.open_case(
                rec,
                ("candidate_match", system, key, found.party_ids[0], None),
                {
                    "rule": found.rule,
                    "matched": list(found.matched),
                    "candidates": [str(x) for x in found.party_ids],
                },
            )

    def store_match_keys(
        self,
        rec: _Record,
        system: str,
        subject_key: str,
        party_id: uuid.UUID | None,
        keys: dict[str, bytes],
    ) -> None:
        for kind, digest in keys.items():
            self.close_current(
                "match_key",
                {"id_source_system": system, "subject_key": subject_key, "key_kind": kind},
            )
            self.conn.execute(
                "INSERT INTO match_key (institution_id, id_source_system, subject_key, party_id,"
                " key_kind, key_hash, source_system, source_record_id, source_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    self.inst,
                    system,
                    subject_key,
                    party_id,
                    kind,
                    digest,
                    rec.source_system,
                    rec.source_record_id,
                    rec.source_version,
                ),
            )

    def candidates(self, keys: dict[str, bytes]) -> list[PartyKeys]:
        """Every unmerged party sharing at least one current match key with `keys`."""
        if not keys:
            return []
        rows = self.conn.execute(
            "WITH hit AS (SELECT DISTINCT m.party_id FROM match_key m"
            "  JOIN unnest(%s::text[], %s::bytea[]) AS k(kind, hash)"
            "  ON m.key_kind = k.kind AND m.key_hash = k.hash"
            "  WHERE m.system_to IS NULL AND m.party_id IS NOT NULL)"
            " SELECT m.party_id, m.key_kind, m.key_hash FROM match_key m"
            " JOIN hit USING (party_id) JOIN party p ON p.party_id = m.party_id"
            " WHERE m.system_to IS NULL AND p.status <> 'merged'",
            (list(keys), list(keys.values())),
            prepare=False,
        ).fetchall()
        found: dict[uuid.UUID, PartyKeys] = {}
        for party_id, kind, digest in rows:
            found.setdefault(party_id, PartyKeys(party_id)).keys[kind] = bytes(digest)
        return sorted(found.values(), key=lambda c: str(c.party_id))

    def rm_assignment(self, rec: _Record, p: c.RmAssignment) -> None:
        party_id = self.party_by_cif(p.party_key)
        rm_id = self.parent(
            self.rms,
            p.rm_key,
            system="core_banking",
            entity_type="relationship_manager",
            field_name="rm_key",
        )
        self.versioned(
            "rm_assignment",
            {"source_system": rec.source_system, "source_record_id": rec.source_record_id},
            {
                "party_id": party_id,
                "rm_id": rm_id,
                "valid_from": p.valid_from,
                "valid_to": p.valid_to,
                **rec.prov,
            },
            rec,
        )
        self.changed_parties.add(party_id)

    def profile_fact(self, rec: _Record, p: c.FinancialProfileFact) -> None:
        party_id = self.party_by_cif(p.party_key)
        self.currency(p.currency)
        self.versioned(
            "financial_profile_fact",
            {"source_system": rec.source_system, "source_record_id": rec.source_record_id},
            {
                "fact_key": p.fact_key,
                "party_id": party_id,
                "fact_type": p.fact_type,
                "amount_minor": p.amount_minor,
                "currency": p.currency,
                "verification_status": p.verification_status,
                "valid_from": p.valid_from,
                "valid_to": p.valid_to,
                **rec.prov,
            },
            rec,
        )
        self.changed_parties.add(party_id)

    def marketing_consent(self, rec: _Record, p: c.MarketingConsent) -> None:
        party_id = self.party_by_cif(p.party_key)
        self.versioned(
            "marketing_consent",
            {"source_system": rec.source_system, "source_record_id": rec.source_record_id},
            {
                "consent_key": p.consent_key,
                "party_id": party_id,
                "channel": p.channel,
                "purpose": p.purpose,
                "status": p.status,
                "valid_from": p.valid_from,
                "valid_to": p.valid_to,
                **rec.prov,
            },
            rec,
        )
        self.changed_parties.add(party_id)

    def ownership_assertion(self, rec: _Record, p: c.OwnershipAssertion) -> None:
        subject = self.party_by_cif(p.subject_party_key, "subject_party_key")
        obj = self.party_by_cif(p.object_party_key, "object_party_key")
        self.versioned(
            "ownership_assertion",
            {"source_system": rec.source_system, "source_record_id": rec.source_record_id},
            {
                "assertion_key": p.assertion_key,
                "subject_party_id": subject,
                "object_party_id": obj,
                "relation": p.relation,
                "share_bps": p.share_bps,
                "verification_status": p.verification_status,
                "valid_from": p.valid_from,
                "valid_to": p.valid_to,
                **rec.prov,
            },
            rec,
        )
        self.changed_parties.update({subject, obj})

    # ------------------------------------------------------------------ accounts
    def account_holder(self, rec: _Record, p: c.AccountHolder) -> None:
        account_id, _ = self._account(p.account_key)
        party_id = self.party_by_cif(p.party_key)
        self.versioned(
            "account_holder",
            {"source_system": rec.source_system, "source_record_id": rec.source_record_id},
            {
                "account_id": account_id,
                "party_id": party_id,
                "role": p.role,
                "valid_from": p.valid_from,
                "valid_to": p.valid_to,
                **rec.prov,
            },
            rec,
        )
        self.holders.setdefault(account_id, set()).add(party_id)
        self.changed_parties.add(party_id)

    def balance_snapshot(self, rec: _Record, p: c.AccountBalanceSnapshot) -> None:
        account_id, account_currency = self._account(p.account_key)
        self.currency(p.currency)
        if p.currency != account_currency:
            raise Reject(CURRENCY_MISMATCH, {"field": "currency"})
        self.event(
            "account_balance_snapshot",
            {"account_id": account_id, "as_of": p.as_of},
            {
                "account_id": account_id,
                "as_of": p.as_of,
                "ledger_balance_minor": p.ledger_balance_minor,
                "currency": p.currency,
                **rec.prov,
            },
            rec,
        )

    def deposit_terms(self, rec: _Record, p: c.DepositTerms) -> None:
        account_id, _ = self._account(p.account_key)
        self.currency(p.currency)
        self.terms_version(
            "deposit_terms",
            {"account_id": account_id},
            {
                "account_id": account_id,
                "principal_minor": p.principal_minor,
                "currency": p.currency,
                "rate_bps": p.rate_bps,
                "start_date": p.start_date,
                "maturity_date": p.maturity_date,
                "compounding": p.compounding,
                **rec.prov,
            },
            rec,
        )

    def transaction(self, rec: _Record, p: c.TransactionRecord) -> None:
        account_id, account_currency = self._account(p.account_key)
        self.currency(p.currency)
        if p.currency != account_currency:
            raise Reject(CURRENCY_MISMATCH, {"field": "currency"})
        self.event(
            "txn",
            {"txn_key": p.txn_key},
            {
                "txn_key": p.txn_key,
                "account_id": account_id,
                "posted_at": p.posted_at,
                "value_date": p.value_date,
                "amount_minor": p.amount_minor,
                "currency": p.currency,
                "channel": p.channel,
                "category": p.category,
                "reverses_txn_key": p.reverses_txn_key,
                **rec.prov,
            },
            rec,
        )

    # ------------------------------------------------------------------ loans
    def loan(self, rec: _Record, p: c.LoanRecord) -> None:
        party_id = self.party_by_source_key("loans", p.borrower_source_key, "borrower_source_key")
        self.product(p.product_code)
        self.currency(p.currency)
        loan_id = stable_id(self.inst, "loan", p.loan_key)
        self.upsert(
            "loan",
            "loan_key",
            {
                "loan_id": loan_id,
                "loan_key": p.loan_key,
                "borrower_party_id": party_id,
                "product_code": p.product_code,
                "loan_type": p.loan_type,
                "status": p.status,
                **rec.prov,
            },
        )
        self.loans[p.loan_key] = loan_id
        terms = {
            "principal_minor": p.principal_minor,
            "currency": p.currency,
            "rate_bps": p.rate_bps,
            "tenor_months": p.tenor_months,
            "disbursed_on": p.disbursed_on,
            "installment_minor": p.installment_minor,
        }
        current = self.conn.execute(
            "SELECT principal_minor, currency, rate_bps, tenor_months, disbursed_on,"
            " installment_minor FROM loan_terms WHERE loan_id = %s AND system_to IS NULL"
            " AND valid_to IS NULL",
            (loan_id,),
        ).fetchone()
        if current is None or tuple(current) != tuple(terms.values()):
            self.terms_version(
                "loan_terms", {"loan_id": loan_id}, {"loan_id": loan_id, **terms, **rec.prov}, rec
            )
        self.changed_parties.add(party_id)

    def _loan(self, key: str) -> uuid.UUID:
        found: uuid.UUID = self.parent(
            self.loans, key, system="loans", entity_type="loan", field_name="loan_key"
        )
        return found

    def loan_schedule_item(self, rec: _Record, p: c.LoanScheduleItem) -> None:
        loan_id = self._loan(p.loan_key)
        self.currency(p.currency)
        self.event(
            "loan_schedule_item",
            {"loan_id": loan_id, "installment_no": p.installment_no},
            {
                "loan_id": loan_id,
                "installment_no": p.installment_no,
                "due_date": p.due_date,
                "principal_minor": p.principal_minor,
                "interest_minor": p.interest_minor,
                "currency": p.currency,
                **rec.prov,
            },
            rec,
        )

    def loan_repayment(self, rec: _Record, p: c.LoanRepayment) -> None:
        loan_id = self._loan(p.loan_key)
        self.currency(p.currency)
        self.event(
            "loan_repayment",
            {"repayment_key": p.repayment_key},
            {
                "repayment_key": p.repayment_key,
                "loan_id": loan_id,
                "installment_no": p.installment_no,
                "paid_on": p.paid_on,
                "principal_minor": p.principal_minor,
                "interest_minor": p.interest_minor,
                "late_fee_minor": p.late_fee_minor,
                "currency": p.currency,
                **rec.prov,
            },
            rec,
        )

    # ------------------------------------------------------------------ cards
    def card(self, rec: _Record, p: c.CardRecord) -> None:
        party_id = self.party_by_source_key(
            "cards", p.cardholder_source_key, "cardholder_source_key"
        )
        self.product(p.product_code)
        self.currency(p.currency)
        card_id = stable_id(self.inst, "card", p.card_key)
        self.upsert(
            "card",
            "card_key",
            {
                "card_id": card_id,
                "card_key": p.card_key,
                "cardholder_party_id": party_id,
                "product_code": p.product_code,
                "card_type": p.card_type,
                "last4": p.last4,
                "currency": p.currency,
                "issued_on": p.issued_on,
                "status": p.status,
                **rec.prov,
            },
        )
        self.cards[p.card_key] = card_id
        self.changed_parties.add(party_id)

    def _card(self, key: str) -> uuid.UUID:
        found: uuid.UUID = self.parent(
            self.cards, key, system="cards", entity_type="card", field_name="card_key"
        )
        return found

    def card_limit(self, rec: _Record, p: c.CardLimit) -> None:
        card_id = self._card(p.card_key)
        self.currency(p.currency)
        self.versioned(
            "card_limit",
            {"source_system": rec.source_system, "source_record_id": rec.source_record_id},
            {
                "card_id": card_id,
                "limit_minor": p.limit_minor,
                "currency": p.currency,
                "valid_from": p.valid_from,
                "valid_to": p.valid_to,
                **rec.prov,
            },
            rec,
        )

    def card_statement(self, rec: _Record, p: c.CardStatementRecord) -> None:
        card_id = self._card(p.card_key)
        self.currency(p.currency)
        self.event(
            "card_statement",
            {"statement_key": p.statement_key},
            {
                "statement_key": p.statement_key,
                "card_id": card_id,
                "period_end": p.period_end,
                "spend_minor": p.spend_minor,
                "payments_minor": p.payments_minor,
                "closing_balance_minor": p.closing_balance_minor,
                "minimum_due_minor": p.minimum_due_minor,
                "paid_in_full": p.paid_in_full,
                "currency": p.currency,
                **rec.prov,
            },
            rec,
        )

    # ------------------------------------------------------------------ wealth, insurance
    def wealth_holding(self, rec: _Record, p: c.WealthHolding) -> None:
        party_id = self.party_by_source_key("wealth", p.investor_source_key, "investor_source_key")
        self.currency(p.currency)
        self.versioned(
            "wealth_holding",
            {"source_system": rec.source_system, "source_record_id": rec.source_record_id},
            {
                "holding_key": p.holding_key,
                "investor_party_id": party_id,
                "instrument_type": p.instrument_type,
                "instrument_ref": p.instrument_ref,
                "units": p.units,
                "cost_basis_minor": p.cost_basis_minor,
                "currency": p.currency,
                "valid_from": p.valid_from,
                "valid_to": p.valid_to,
                **rec.prov,
            },
            rec,
        )
        self.changed_parties.add(party_id)

    def insurance_policy(self, rec: _Record, p: c.InsurancePolicy) -> None:
        party_id = self.party_by_source_key(
            "insurance", p.policyholder_source_key, "policyholder_source_key"
        )
        self.currency(p.currency)
        self.terms_version(
            "insurance_policy",
            {"policy_key": p.policy_key},
            {
                "policy_key": p.policy_key,
                "policyholder_party_id": party_id,
                "policy_type": p.policy_type,
                "sum_assured_minor": p.sum_assured_minor,
                "premium_minor": p.premium_minor,
                "premium_frequency": p.premium_frequency,
                "currency": p.currency,
                "start_date": p.start_date,
                "end_date": p.end_date,
                "status": p.status,
                **rec.prov,
            },
            rec,
        )
        self.changed_parties.add(party_id)

    # ------------------------------------------------------------------ CRM, complaints
    def _rm(self, key: str | None) -> uuid.UUID | None:
        if key is None:
            return None
        found: uuid.UUID = self.parent(
            self.rms,
            key,
            system="core_banking",
            entity_type="relationship_manager",
            field_name="rm_key",
        )
        return found

    def interaction(self, rec: _Record, p: c.InteractionRecord) -> None:
        party_id = self.party_by_cif(p.party_key)
        self.event(
            "interaction",
            {"interaction_key": p.interaction_key},
            {
                "interaction_key": p.interaction_key,
                "party_id": party_id,
                "rm_id": self._rm(p.rm_key),
                "occurred_at": p.occurred_at,
                "channel": p.channel,
                "topic": p.topic,
                "outcome": p.outcome,
                **rec.prov,
            },
            rec,
        )

    def crm_opportunity(self, rec: _Record, p: c.CrmOpportunity) -> None:
        party_id = self.party_by_cif(p.party_key)
        self.product(p.product_code)
        self.event(
            "crm_opportunity",
            {"opportunity_key": p.opportunity_key},
            {
                "opportunity_key": p.opportunity_key,
                "party_id": party_id,
                "rm_id": self._rm(p.rm_key),
                "product_code": p.product_code,
                "stage": p.stage,
                "opened_at": p.opened_at,
                "closed_at": p.closed_at,
                **rec.prov,
            },
            rec,
        )

    def complaint(self, rec: _Record, p: c.ComplaintRecord) -> None:
        party_id = self.party_by_source_key(
            "complaints", p.complainant_source_key, "complainant_source_key"
        )
        if p.product_code is not None:
            self.product(p.product_code)
        complaint_id = stable_id(self.inst, "complaint", p.complaint_key)
        self.upsert(
            "complaint",
            "complaint_key",
            {
                "complaint_id": complaint_id,
                "complaint_key": p.complaint_key,
                "party_id": party_id,
                "opened_at": p.opened_at,
                "category": p.category,
                "severity": p.severity,
                "channel": p.channel,
                "product_code": p.product_code,
                **rec.prov,
            },
        )
        self.complaints[p.complaint_key] = complaint_id
        self.changed_parties.add(party_id)

    def complaint_status(self, rec: _Record, p: c.ComplaintStatusEvent) -> None:
        complaint_id = self.parent(
            self.complaints,
            p.complaint_key,
            system="complaints",
            entity_type="complaint",
            field_name="complaint_key",
        )
        self.event(
            "complaint_status_event",
            {"source_system": rec.source_system, "source_record_id": rec.source_record_id},
            {"complaint_id": complaint_id, "status": p.status, "status_at": p.at, **rec.prov},
            rec,
        )

    # ------------------------------------------------------------------ driver
    def issue(self, rec: _Record, rule: str, severity: str, details: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT INTO data_quality_issue (institution_id, source_record_pk, rule_code,"
            " severity, details) VALUES (%s, %s, %s, %s, %s)"
            " ON CONFLICT (institution_id, source_record_pk, rule_code)"
            " WHERE source_record_pk IS NOT NULL DO NOTHING",
            (
                self.inst,
                rec.pk,
                rule,
                severity,
                json.dumps({**details, "entity_type": rec.entity_type}),
            ),
        )
        self.result.count(rule)

    def open_case(
        self,
        rec: _Record,
        case: tuple[str, str, str, uuid.UUID | None, uuid.UUID | None],
        evidence: dict[str, Any] | None = None,
    ) -> int:
        """Open (or reuse) the review case for one source key and reason."""
        reason, system, key, candidate, current = case
        found = self.cases.get((system, key, reason))
        if found is not None:
            return found
        row = self.conn.execute(
            "INSERT INTO identity_review_case (institution_id, id_source_system,"
            " source_party_key, reason, candidate_party_id, current_party_id, evidence)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (institution_id, id_source_system, source_party_key, reason)"
            " WHERE status = 'open' DO UPDATE SET evidence = identity_review_case.evidence"
            " RETURNING case_id",
            (
                self.inst,
                system,
                key,
                reason,
                candidate,
                current,
                json.dumps({"first_source_record_id": rec.source_record_id, **(evidence or {})}),
            ),
        ).fetchone()
        assert row is not None
        self.cases[(system, key, reason)] = int(row[0])
        return int(row[0])

    def _held(self, rec: _Record, hold: Hold) -> str:
        self.issue(rec, hold.rule, hold.severity, hold.details)
        if hold.case_id is not None:
            case_id = hold.case_id
        else:
            assert hold.case is not None
            case_id = self.open_case(rec, hold.case)
        self.conn.execute(
            "INSERT INTO identity_case_record (institution_id, case_id, source_record_pk)"
            " VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (self.inst, case_id, rec.pk),
        )
        self._unqueue(rec)
        self.observe(rec)
        self.held_entities[(rec.source_system, rec.entity_type, rec.entity_key)] = case_id
        self.result.held += 1
        return "held"

    def observe(self, rec: _Record) -> None:
        """Informational rules that never block loading."""
        if rec.event_type == "event" and rec.emitted_at - rec.effective_at > LATE_AFTER:
            self.issue(rec, LATE, "info", {"reason": "arrived more than 7 days after the event"})
        if rec.event_type == "correction" and rec.emitted_at - rec.effective_at > timedelta(days=1):
            self.issue(
                rec, BACKDATED, "info", {"reason": "correction effective before it was sent"}
            )

    def handle(self, rec: _Record, *, final: bool) -> str:  # noqa: PLR0911 - one per outcome
        """Returns the record's new ingest status, or '' if it stays received (deferred)."""
        record = (rec.source_system, rec.source_record_id)
        entity = (rec.source_system, rec.entity_type, rec.entity_key)
        queue = self.waiting.get(entity)
        if not final and queue and queue[0] != rec.pk:
            if rec.pk not in queue:
                queue.append(rec.pk)
            return ""  # an earlier record about this entity is waiting: keep the order
        seen = self.versions.get(record, 0)
        if rec.source_version < seen:
            self.observe(rec)  # a late correction is still worth flagging
            self.result.superseded += 1
            return "superseded"
        try:
            model = c.contract_for(c.SourceSystem(rec.source_system), rec.entity_type)
            payload = model.model_validate(rec.payload)
        except ValidationError as exc:
            fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
            self.issue(rec, CONTRACT_INVALID, "error", {"fields": fields})
            return self._rejected(rec)
        try:
            if rec.entity_type in MULTI_WRITE:  # all-or-nothing when a handler writes twice
                with self.conn.transaction():
                    self.handlers[rec.entity_type](rec, payload)
            else:  # single write; Reject/Defer are raised before it
                self.handlers[rec.entity_type](rec, payload)
        except Reject as r:
            self.issue(rec, r.rule, r.severity, r.details)
            return self._rejected(rec)
        except Hold as h:
            return self._held(rec, h)
        except Defer as d:
            if not final:
                queue = self.waiting.setdefault(entity, [])
                if rec.pk not in queue:
                    queue.append(rec.pk)
                return ""
            self.issue(rec, ORPHAN, "error", d.details)
            return self._rejected(rec)
        self.observe(rec)
        self._unqueue(rec)
        self.versions[record] = rec.source_version
        self.result.loaded += 1
        return "loaded"

    def _unqueue(self, rec: _Record) -> None:
        entity = (rec.source_system, rec.entity_type, rec.entity_key)
        queue = self.waiting.get(entity)
        if queue and rec.pk in queue:
            queue.remove(rec.pk)
            if not queue:
                del self.waiting[entity]

    def _rejected(self, rec: _Record) -> str:
        self._unqueue(rec)
        self.observe(rec)
        self.rejected_entities.add((rec.source_system, rec.entity_type, rec.entity_key))
        self.result.rejected += 1
        return "rejected"

    def flush(self, statuses: list[tuple[int, str]]) -> None:
        if statuses:
            self.conn.execute(
                "UPDATE source_record s SET ingest_status = u.status, processed_at = now()"
                " FROM unnest(%s::bigint[], %s::text[]) AS u(pk, status)"
                " WHERE s.institution_id = %s AND s.source_record_pk = u.pk",
                ([p for p, _ in statuses], [s for _, s in statuses], self.inst),
                prepare=False,
            )
        if self.changed_parties:
            with self.conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO outbox_event (event_id, institution_id, aggregate_type,"
                    " aggregate_id, event_type, payload)"
                    " VALUES (%s, %s, 'party', %s, 'party.changed', %s)",
                    [
                        (uuid.uuid4(), self.inst, str(pid), json.dumps({"party_id": str(pid)}))
                        for pid in sorted(self.changed_parties, key=str)
                    ],
                )
            self.result.parties_changed += len(self.changed_parties)
            self.changed_parties.clear()


_FETCH = """
SELECT source_record_pk, source_system, source_record_id, source_version, entity_type,
       entity_key, event_type, effective_at, source_emitted_at, payload
FROM source_record
WHERE institution_id = %s AND ingest_status = 'received' AND source_record_pk = ANY(%s)
ORDER BY source_emitted_at, source_record_pk
"""


def _rows(conn: psycopg.Connection, inst: uuid.UUID, pks: list[int]) -> list[_Record]:
    return [
        _Record(int(r[0]), r[1], r[2], int(r[3]), r[4], r[5], r[6], r[7], r[8], r[9])
        for r in conn.execute(_FETCH, (inst, pks), prepare=False).fetchall()
    ]


def load(conn: psycopg.Connection, institution_id: uuid.UUID) -> LoadResult:
    """Load every `received` record of the institution. Commits per chunk; `conn` must not be
    inside a transaction."""
    loader = Loader(conn, institution_id)
    with conn.transaction():
        set_scope(conn, institution_id)
        loader.warm()
        order = [
            int(r[0])
            for r in conn.execute(
                "SELECT source_record_pk FROM source_record WHERE institution_id = %s"
                " AND ingest_status = 'received' ORDER BY source_emitted_at, source_record_pk",
                (institution_id,),
            ).fetchall()
        ]
    deferred: list[int] = []
    for start in range(0, len(order), CHUNK):
        with conn.transaction():
            set_scope(conn, institution_id)
            statuses: list[tuple[int, str]] = []
            for rec in _rows(conn, institution_id, order[start : start + CHUNK]):
                status = loader.handle(rec, final=False)
                if status:
                    statuses.append((rec.pk, status))
                else:
                    deferred.append(rec.pk)
            loader.flush(statuses)
    # Parents may have arrived after their children: retry until nothing changes, then report
    # what is still missing as orphans.
    final = False
    while deferred:
        with conn.transaction():
            set_scope(conn, institution_id)
            statuses = []
            still: list[int] = []
            for rec in _rows(conn, institution_id, deferred):
                status = loader.handle(rec, final=final)
                if status:
                    statuses.append((rec.pk, status))
                else:
                    still.append(rec.pk)
            loader.flush(statuses)
        if final:
            break
        final = len(still) == len(deferred)
        deferred = still
    return loader.result
