"""Write a lifecycle simulation: reference catalogue and ground truth as finwoven_migrator, source
records through the landing service as finwoven_worker. Refuses to run unless both configuration
and database say the data mode is synthetic.

One simulated run per institution: re-running the same seed and scale is a no-op; a different
seed for an institution that already holds simulated data is refused (its record IDs would
collide), so use a fresh institution or reset the dev database first.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass

import psycopg
from psycopg.types.json import Jsonb

from app.core.settings import Settings
from app.identity.tokens import Tokenizer
from app.ingestion.landing import LandingResult, land
from finwoven_sim.lifecycle import SimulationResult

RUN_NAMESPACE = uuid.UUID("0b8f7f0e-35a1-4e7e-9d62-6a2f8c1d4b77")


class AlreadySeededError(RuntimeError):
    pass


class DataModeGuardError(RuntimeError):
    pass


def assert_database_synthetic(conn: psycopg.Connection) -> None:
    row = conn.execute("SELECT value FROM schema_info WHERE key = 'data_mode'").fetchone()
    if row is None or row[0] != "synthetic":
        raise DataModeGuardError("database data_mode is not 'synthetic'; refusing to write")


@dataclass(frozen=True)
class StoreResult:
    run_id: uuid.UUID
    created: bool
    landing: LandingResult | None


def _tokenizer(settings: Settings) -> Tokenizer:
    secret = settings.match_key_secret.get_secret_value()
    if not secret:
        raise DataModeGuardError(
            "FINWOVEN_MATCH_KEY_SECRET is not set: run `python scripts/dev.py init-secrets`"
        )
    return Tokenizer(secret)


def run_id_for(institution_id: uuid.UUID, sim: SimulationResult) -> uuid.UUID:
    return uuid.uuid5(
        RUN_NAMESPACE,
        f"{institution_id}:{sim.seed}:{sim.scale.name}:{sim.window_end.isoformat()}",
    )


def _truth_rows(
    institution_id: uuid.UUID, run_id: uuid.UUID, sim: SimulationResult
) -> list[tuple[object, ...]]:
    merged: dict[tuple[str, str, int], tuple[str | None, set[str]]] = {}
    for e in sim.emissions:
        key = (e.source_system, e.source_record_id, e.source_version)
        ref, kinds = merged.get(key, (e.true_entity_ref, set()))
        merged[key] = (ref, kinds | set(e.defect_kinds))
    return [
        (run_id, institution_id, k[0], k[1], k[2], ref, sorted(kinds))
        for k, (ref, kinds) in merged.items()
    ]


def store(
    settings: Settings,
    institution_id: uuid.UUID,
    sim: SimulationResult,
    *,
    database: str | None = None,
) -> StoreResult:
    run_id = run_id_for(institution_id, sim)
    with psycopg.connect(settings.pg_conninfo("migrator", database=database)) as mig:
        assert_database_synthetic(mig)
        existing = mig.execute(
            "SELECT run_id, seed, scale FROM sim_truth.generation_run WHERE institution_id = %s",
            (institution_id,),
        ).fetchall()
        if any(r[0] == run_id for r in existing):
            return StoreResult(run_id, created=False, landing=None)
        if existing:
            seed, scale = existing[0][1], existing[0][2]
            raise AlreadySeededError(
                f"institution already holds simulated data (seed {seed}, scale {scale}); "
                "use the same seed and scale, or reset the dev database first"
            )
        with mig.transaction():
            with mig.cursor() as cur:
                cur.executemany(
                    "INSERT INTO product_offering (institution_id, product_code, product_family,"
                    " name) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    [(institution_id, code, family, name) for code, family, name in sim.products],
                )
            params = {k: v for k, v in asdict(sim.params).items() if k != "provenance"}
            mig.execute(
                "INSERT INTO sim_truth.generation_run (run_id, institution_id, seed, scale, params)"
                " VALUES (%s, %s, %s, %s, %s)",
                (
                    run_id,
                    institution_id,
                    sim.seed,
                    sim.scale.name,
                    Jsonb(
                        {
                            "params": json.loads(json.dumps(params, default=str)),
                            "provenance": sim.params.provenance,
                            "window_start": sim.window_start.isoformat(),
                            "window_end": sim.window_end.isoformat(),
                        }
                    ),
                ),
            )
            with mig.cursor().copy(
                "COPY sim_truth.record_truth (run_id, institution_id, source_system,"
                " source_record_id, source_version, true_entity_ref, defect_kinds) FROM STDIN"
            ) as copy:
                for row in _truth_rows(institution_id, run_id, sim):
                    copy.write_row(row)
            # Landing runs as the worker in its own connection; commit only if it succeeds.
            with (
                psycopg.connect(settings.pg_conninfo("worker", database=database)) as wrk,
                wrk.transaction(),
            ):
                result = land(
                    wrk,
                    institution_id,
                    (e.envelope() for e in sim.emissions),
                    tokenizer=_tokenizer(settings),
                )
    return StoreResult(run_id, created=True, landing=result)
