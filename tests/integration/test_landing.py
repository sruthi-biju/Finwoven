"""Source landing and simulator storage: idempotent, replay-safe, conflicts recorded, ground
truth hidden from runtime roles."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import psycopg
import pytest

from app.core.settings import Settings
from app.identity.tokens import Tokenizer
from app.ingestion.landing import land
from finwoven_sim.lifecycle import simulate
from finwoven_sim.store import AlreadySeededError, store

pytestmark = pytest.mark.integration


def test_store_lands_once_and_records_defects(
    settings: Settings, migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    inst = make_institution("land")
    sim = simulate(11, "tiny")
    result = store(settings, inst, sim)
    assert result.created and result.landing is not None
    keys = {(e.source_system, e.source_record_id, e.source_version) for e in sim.emissions}
    dup_keys = {
        (e.source_system, e.source_record_id, e.source_version)
        for e in sim.emissions
        if "duplicate_delivery" in e.defect_kinds
    }
    conflict_keys = {
        (e.source_system, e.source_record_id, e.source_version)
        for e in sim.emissions
        if "conflicting_duplicate" in e.defect_kinds
    }
    assert result.landing.landed == len(keys)
    assert result.landing.duplicates == len(dup_keys)
    assert result.landing.conflicts == len(conflict_keys)
    assert result.landing.rejected == 0

    counts = dict(
        migrator.execute(
            "SELECT rule_code, count(*) FROM data_quality_issue WHERE institution_id = %s"
            " GROUP BY 1",
            (inst,),
        ).fetchall()
    )
    assert counts.get("landing.duplicate_delivery", 0) == len(dup_keys)
    assert counts.get("landing.conflicting_duplicate", 0) == len(conflict_keys)
    truth = migrator.execute(
        "SELECT count(*) FROM sim_truth.record_truth WHERE institution_id = %s", (inst,)
    ).fetchone()
    assert truth == (len(keys),)
    products = migrator.execute(
        "SELECT count(*) FROM product_offering WHERE institution_id = %s", (inst,)
    ).fetchone()
    assert products is not None and products[0] > 0

    # Same seed and scale again: nothing new. Another seed: refused.
    assert store(settings, inst, sim).created is False
    with pytest.raises(AlreadySeededError):
        store(settings, inst, simulate(12, "tiny"))


def test_replaying_envelopes_never_duplicates_rows(
    settings: Settings, migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    inst = make_institution("replay")
    envelopes = [e.envelope() for e in simulate(3, "tiny").emissions[:200]]
    tokenizer = Tokenizer(settings.match_key_secret.get_secret_value())
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        with conn.transaction():
            first = land(conn, inst, envelopes, tokenizer=tokenizer)
        with conn.transaction():
            second = land(conn, inst, envelopes, tokenizer=tokenizer)
    assert first.landed > 0
    assert second.landed == 0
    assert second.duplicates == len(envelopes)
    stored = migrator.execute(
        "SELECT count(*) FROM source_record WHERE institution_id = %s", (inst,)
    ).fetchone()
    assert stored == (first.landed,)


def test_invalid_envelope_is_rejected_not_landed(
    settings: Settings, make_institution: Callable[[str], uuid.UUID]
) -> None:
    inst = make_institution("bad")
    good = simulate(3, "tiny").emissions[0].envelope()
    bad = {**good, "source_record_id": "cb.party.X", "source_system": "not_a_system"}
    with psycopg.connect(settings.pg_conninfo("worker")) as conn, conn.transaction():
        result = land(conn, inst, [good, bad])
    assert (result.landed, result.rejected) == (1, 1)
    assert result.rejected_reasons == ["envelope invalid: source_system"]


def test_identity_attributes_are_stored_only_as_match_hashes(
    settings: Settings, migrator: psycopg.Connection, make_institution: Callable[[str], uuid.UUID]
) -> None:
    """Owner decision D1: raw synthetic ID, birth date and mobile never reach the database."""
    inst = make_institution("tok")
    parties = [e for e in simulate(3, "tiny").emissions if e.entity_type == "party"][:5]
    raw = [e.payload["identity"] for e in parties if "identity" in e.payload]
    assert raw
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        with conn.transaction():  # without a key, identity-bearing envelopes are refused
            refused = land(conn, inst, [e.envelope() for e in parties])
        assert refused.landed == 0 and refused.rejected == len(raw)
        with conn.transaction():
            landed = land(
                conn,
                inst,
                [e.envelope() for e in parties],
                tokenizer=Tokenizer(settings.match_key_secret.get_secret_value()),
            )
    assert landed.landed == len(parties)
    stored = migrator.execute(
        "SELECT payload::text FROM source_record WHERE institution_id = %s", (inst,)
    ).fetchall()
    text = " ".join(r[0] for r in stored)
    assert '"identity_tokens"' in text and '"identity":' not in text
    for attrs in raw:
        for value in attrs.values():
            assert value not in text
