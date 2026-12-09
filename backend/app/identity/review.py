"""Applying reviewers' identity decisions to the canonical model (worker side, ADR-030).

The API only records a decision on a case (status, who, when, note) and queues an outbox event;
the worker applies it here, so the API never writes identity facts. Every step is idempotent:
an already-applied case or an already-split merge is a no-op.

- Approved link (unverified or conflicting cross-reference, candidate match): close the source
  key's current link and add a `reviewed` link to the candidate party; held records go back to
  `received` and are loaded.
- Approved possible duplicate: merge. The later party is marked `merged` into the earlier one
  with lineage in party_merge; nothing is deleted or copied (reads gather both parties).
- Rejected: held records become `rejected` (their data-quality issues already explain why).
- Split: close the merge and restore the merged party's previous status.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field

import psycopg

from app.core import temporal
from app.ingestion.landing import set_scope
from app.ingestion.load import LoadResult, load

LINK_REASONS = frozenset({"unverified_xref", "candidate_match", "xref_conflict"})


@dataclass
class Applied:
    changed_parties: set[uuid.UUID] = field(default_factory=set)
    released: int = 0
    rejected: int = 0
    load: LoadResult | None = None
    noop: bool = False


def _queue_party_changes(
    conn: psycopg.Connection, inst: uuid.UUID, parties: set[uuid.UUID]
) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO outbox_event (event_id, institution_id, aggregate_type, aggregate_id,"
            " event_type, payload) VALUES (%s, %s, 'party', %s, 'party.changed', %s)",
            [
                (uuid.uuid4(), inst, str(p), json.dumps({"party_id": str(p)}))
                for p in sorted(parties, key=str)
            ],
        )


def apply_case(conn: psycopg.Connection, inst: uuid.UUID, case_id: int) -> Applied:
    """Apply one decided case. `conn` must be a worker connection outside a transaction."""
    out = Applied()
    with conn.transaction():
        set_scope(conn, inst)
        row = conn.execute(
            "SELECT reason, status, id_source_system, source_party_key, candidate_party_id,"
            " current_party_id FROM identity_review_case WHERE case_id = %s FOR UPDATE",
            (case_id,),
        ).fetchone()
        if row is None:
            raise LookupError(f"identity case {case_id} not found")
        reason, status, system, key, candidate, current = row
        held = [
            r[0]
            for r in conn.execute(
                "SELECT s.source_record_pk FROM identity_case_record r JOIN source_record s"
                " ON s.institution_id = r.institution_id"
                " AND s.source_record_pk = r.source_record_pk"
                " WHERE r.case_id = %s AND s.ingest_status = 'held'",
                (case_id,),
            )
        ]
        if status == "rejected":
            if held:
                conn.execute(
                    "UPDATE source_record SET ingest_status = 'rejected', processed_at = now()"
                    " WHERE source_record_pk = ANY(%s)",
                    (held,),
                )
            out.rejected = len(held)
            out.noop = not held
            return out
        if status != "approved":  # open (not decided yet) or already applied
            out.noop = True
            return out
        if reason in LINK_REASONS:
            if candidate is None:
                raise ValueError(f"identity case {case_id} has no candidate party")
            ts = temporal.system_now(conn)  # one instant: the link is never invisible
            temporal.close(
                conn,
                inst,
                "party_identifier",
                {"id_source_system": system, "source_party_key": key},
                ts,
            )
            conn.execute(
                "INSERT INTO party_identifier (institution_id, party_id, id_source_system,"
                " source_party_key, verified, link_method, review_case_id, source_system,"
                " source_record_id, source_version, system_from)"
                " VALUES (%s, %s, %s, %s, true, 'reviewed', %s, 'xref', %s, 1, %s)",
                (inst, candidate, system, key, case_id, f"review.case.{case_id}", ts),
            )
            out.changed_parties.add(candidate)
        elif reason == "possible_duplicate":
            survivor, merged = candidate, current
            prior = conn.execute(
                "SELECT status FROM party WHERE party_id = %s FOR UPDATE", (merged,)
            ).fetchone()
            if prior is None or prior[0] == "merged":
                raise ValueError(f"identity case {case_id}: party cannot be merged")
            conn.execute(
                "INSERT INTO party_merge (institution_id, survivor_party_id, merged_party_id,"
                " case_id, prior_status) VALUES (%s, %s, %s, %s, %s)",
                (inst, survivor, merged, case_id, prior[0]),
            )
            conn.execute(
                "UPDATE party SET status = 'merged', merged_into_party_id = %s, updated_at = now()"
                " WHERE party_id = %s",
                (survivor, merged),
            )
            out.changed_parties |= {survivor, merged}
        if held:
            conn.execute(
                "UPDATE source_record SET ingest_status = 'received'"
                " WHERE source_record_pk = ANY(%s)",
                (held,),
            )
        out.released = len(held)
        conn.execute(
            "UPDATE identity_review_case SET status = 'applied', applied_at = now()"
            " WHERE case_id = %s",
            (case_id,),
        )
        _queue_party_changes(conn, inst, out.changed_parties)
    if out.released:
        out.load = load(conn, inst)
    return out


def split_merge(
    conn: psycopg.Connection, inst: uuid.UUID, merge_id: int, requested_by: uuid.UUID
) -> Applied:
    """Undo a merge: the merged party is restored with its previous status; lineage is kept."""
    out = Applied()
    with conn.transaction():
        set_scope(conn, inst)
        row = conn.execute(
            "UPDATE party_merge SET system_to = clock_timestamp(), split_by = %s"
            " WHERE merge_id = %s AND system_to IS NULL"
            " RETURNING survivor_party_id, merged_party_id, prior_status",
            (requested_by, merge_id),
        ).fetchone()
        if row is None:
            out.noop = True
            return out
        survivor, merged, prior = row
        conn.execute(
            "UPDATE party SET status = %s, merged_into_party_id = NULL, updated_at = now()"
            " WHERE party_id = %s",
            (prior, merged),
        )
        out.changed_parties |= {survivor, merged}
        _queue_party_changes(conn, inst, out.changed_parties)
    return out
