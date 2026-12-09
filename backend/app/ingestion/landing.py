"""Source landing (handbook §6): store each envelope once, exactly as received.

Runs as finwoven_worker inside one institution's RLS scope. Idempotent on
(institution_id, source_system, source_record_id, source_version):
- the same key with the same payload hash is a duplicate delivery: nothing new is stored and an
  `info` data-quality issue is recorded once;
- the same key with a different payload is a conflicting duplicate: the first delivery stays
  authoritative and an `error` issue is recorded (Phase 2 review decides).
Envelope shape is validated here; payload contracts are validated at load time, so a bad payload
is still kept as evidence. Payload values never go to logs or issue details.

Identity attributes (synthetic national ID, date of birth, mobile) are replaced by keyed match
hashes before anything is stored (app.identity.tokens); an envelope carrying them without a
configured key, or with an invalid attribute, is refused rather than stored raw.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import psycopg
from pydantic import ValidationError

from app.identity.tokens import RAW_FIELD, IdentityAttributeError, Tokenizer
from app.ingestion.contracts import SourceEnvelope

BATCH = 2_000


@dataclass
class LandingResult:
    landed: int = 0
    duplicates: int = 0
    conflicts: int = 0
    rejected: int = 0
    rejected_reasons: list[str] = field(default_factory=list)


def canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def payload_sha256(payload: Mapping[str, Any]) -> bytes:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).digest()


def set_scope(conn: psycopg.Connection, institution_id: uuid.UUID) -> None:
    conn.execute("SELECT set_config('finwoven.institution_id', %s, true)", (str(institution_id),))


# A conflicting key takes a no-op update so RETURNING reports the stored row in the same
# statement (pk, stored hash, whether it was new). The arbiter is the unique index, so this
# never depends on planner statistics during a bulk load. The no-op update leaves the
# immutable columns unchanged (the trigger allows it).
_INSERT = """
INSERT INTO source_record AS s (institution_id, source_system, source_record_id,
    source_version, entity_type, entity_key, event_type, schema_version, effective_at,
    source_emitted_at, source_sequence, correlation_id, payload, payload_sha256)
SELECT %(inst)s, r.ss, r.sid, r.sv, r.et, r.ek, r.evt, r.schv, r.eff, r.emi, r.seq, r.corr,
       r.payload::jsonb, r.sha
FROM unnest(%(ss)s::text[], %(sid)s::text[], %(sv)s::int[], %(et)s::text[], %(ek)s::text[],
            %(evt)s::text[], %(schv)s::int[], %(eff)s::timestamptz[], %(emi)s::timestamptz[],
            %(seq)s::bigint[], %(corr)s::text[], %(payload)s::text[], %(sha)s::bytea[])
     WITH ORDINALITY AS r(ss, sid, sv, et, ek, evt, schv, eff, emi, seq, corr, payload, sha, ord)
ORDER BY r.ord
ON CONFLICT (institution_id, source_system, source_record_id, source_version)
DO UPDATE SET ingest_status = s.ingest_status
RETURNING s.source_system, s.source_record_id, s.source_version, s.source_record_pk,
          s.payload_sha256, (s.xmax = 0) AS inserted
"""

_ISSUE = """
INSERT INTO data_quality_issue (institution_id, source_record_pk, rule_code, severity, details)
VALUES (%s, %s, %s, %s, %s)
ON CONFLICT (institution_id, source_record_pk, rule_code) WHERE source_record_pk IS NOT NULL
DO NOTHING
"""


def _land_batch(
    conn: psycopg.Connection, institution_id: uuid.UUID, batch: list[SourceEnvelope]
) -> tuple[int, int, int]:
    cols: dict[str, list[Any]] = {
        k: []
        for k in (
            "ss",
            "sid",
            "sv",
            "et",
            "ek",
            "evt",
            "schv",
            "eff",
            "emi",
            "seq",
            "corr",
            "payload",
            "sha",
        )
    }
    shas: dict[tuple[str, str, int], bytes] = {}
    seen_in_batch: set[tuple[str, str, int]] = set()
    in_batch_dups: list[tuple[tuple[str, str, int], bytes]] = []
    for env in batch:
        key = (env.source_system.value, env.source_record_id, env.source_version)
        sha = payload_sha256(env.payload)
        if key in seen_in_batch:  # same key twice in one batch: compare after insert
            in_batch_dups.append((key, sha))
            continue
        seen_in_batch.add(key)
        shas[key] = sha
        cols["ss"].append(key[0])
        cols["sid"].append(key[1])
        cols["sv"].append(key[2])
        cols["et"].append(env.entity_type)
        cols["ek"].append(env.entity_key)
        cols["evt"].append(env.event_type.value)
        cols["schv"].append(env.schema_version)
        cols["eff"].append(env.effective_at)
        cols["emi"].append(env.source_emitted_at)
        cols["seq"].append(env.source_sequence)
        cols["corr"].append(env.correlation_id)
        cols["payload"].append(canonical_json(env.payload))
        cols["sha"].append(sha)
    stored: dict[tuple[str, str, int], tuple[int, bytes]] = {}
    inserted = 0
    for r in conn.execute(_INSERT, {"inst": institution_id, **cols}, prepare=False).fetchall():
        key = (r[0], r[1], int(r[2]))
        stored[key] = (int(r[3]), bytes(r[4]))
        if r[5]:
            inserted += 1
        else:
            in_batch_dups.append((key, shas[key]))  # was already stored before this batch
    repeats = in_batch_dups
    if not repeats:
        return inserted, 0, 0
    duplicates = conflicts = 0
    with conn.cursor() as cur:
        for key, sha in repeats:
            pk, stored_sha = stored[key]
            if sha == stored_sha:
                duplicates += 1
                cur.execute(
                    _ISSUE,
                    (
                        institution_id,
                        pk,
                        "landing.duplicate_delivery",
                        "info",
                        json.dumps({"reason": "same key and payload delivered again"}),
                    ),
                )
            else:
                conflicts += 1
                cur.execute(
                    _ISSUE,
                    (
                        institution_id,
                        pk,
                        "landing.conflicting_duplicate",
                        "error",
                        json.dumps(
                            {
                                "reason": "same key delivered with a different payload",
                                "incoming_payload_sha256": sha.hex(),
                            }
                        ),
                    ),
                )
    return inserted, duplicates, conflicts


def land(
    conn: psycopg.Connection,
    institution_id: uuid.UUID,
    envelopes: Iterable[Mapping[str, Any] | SourceEnvelope],
    *,
    tokenizer: Tokenizer | None = None,
) -> LandingResult:
    """Land envelopes in source order. The caller owns the transaction (one per call is
    typical); RLS scope is set here for it."""
    result = LandingResult()
    set_scope(conn, institution_id)
    batch: list[SourceEnvelope] = []

    def flush() -> None:
        landed, dups, conflicts = _land_batch(conn, institution_id, batch)
        result.landed += landed
        result.duplicates += dups
        result.conflicts += conflicts
        batch.clear()

    def refuse(reason: str) -> None:
        result.rejected += 1
        if len(result.rejected_reasons) < 20:
            result.rejected_reasons.append(reason)

    for raw in envelopes:
        try:
            env = raw if isinstance(raw, SourceEnvelope) else SourceEnvelope.model_validate(raw)
        except ValidationError as exc:
            fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
            refuse(f"envelope invalid: {', '.join(fields)}")
            continue
        if RAW_FIELD in env.payload:
            if tokenizer is None:
                refuse("identity attributes need FINWOVEN_MATCH_KEY_SECRET; not stored")
                continue
            try:
                tokens = tokenizer.tokenize_payload(institution_id, env.payload)
            except IdentityAttributeError as exc:
                refuse(f"identity attributes invalid: {exc}")
                continue
            env = env.model_copy(update={"payload": tokens})
        batch.append(env)
        if len(batch) >= BATCH:
            flush()
    if batch:
        flush()
    return result
