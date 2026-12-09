"""Phase 1 exit criterion: source reconciliation passes on simulated multi-source data, and the
data-quality rules find the injected defects (synthetic data only)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
import pytest

from app.core.settings import Settings
from app.devtools.reconcile import detection
from app.ingestion.load import load
from app.ingestion.reconcile import Report, reconcile
from finwoven_sim.lifecycle import simulate
from finwoven_sim.params import Scale, SimParams, hand_set_provenance
from finwoven_sim.store import store

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def reconciled(settings: Settings, migrated_db: str) -> Iterator[tuple[uuid.UUID, Report, object]]:
    inst = uuid.uuid4()
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO institution (institution_id, code, name) VALUES (%s, %s, %s)",
            (inst, f"t-recon-{inst.hex[:10]}", "Reconciliation test institution"),
        )
    rates = {k: max(v, 0.04) for k, v in SimParams().defect_rates.items()}
    # Large enough that every check has data (matured deposits, closed loans, corporates).
    scale = Scale("reconciliation", retail=80, corporate=4, months=8)
    params = SimParams(defect_rates=rates, provenance=hand_set_provenance())
    sim = simulate(21, scale, params=params)
    store(settings, inst, sim)
    with psycopg.connect(settings.pg_conninfo("worker"), autocommit=True) as conn:
        load(conn, inst)
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        report = reconcile(conn, inst, sim.window_end)
    yield inst, report, detection(settings, inst, report, sim.window_end)
    with psycopg.connect(settings.pg_conninfo("migrator"), autocommit=True) as conn:
        conn.execute(
            "UPDATE outbox_event SET processed_at = now() WHERE institution_id = %s"
            " AND processed_at IS NULL",
            (inst,),
        )


@pytest.mark.parametrize(
    "name", ["1 completeness", "3 loans", "5 time", "6 references", "8 currency"]
)
def test_check_passes(reconciled, name: str) -> None:  # type: ignore[no-untyped-def]
    _, report, _ = reconciled
    check = next(c for c in report.checks if c.name == name)
    assert check.checked > 0
    assert check.ok, check.examples


def test_balance_and_deposit_breaks_are_all_explained_by_injected_defects(reconciled) -> None:  # type: ignore[no-untyped-def]
    _, report, det = reconciled
    for name in ("2 balances", "4 deposits"):
        assert next(c for c in report.checks if c.name == name).checked > 0
    assert det.unexplained_balance_breaks == []
    assert det.unexplained_deposit_breaks == []


def test_every_injected_defect_kind_is_found_without_false_alarms(reconciled) -> None:  # type: ignore[no-untyped-def]
    _, _, det = reconciled
    assert det.unmapped_rules == {}
    present = {k: s for k, s in det.scores.items() if s.injected}
    assert len(present) >= 8, sorted(present)
    for kind, score in present.items():
        assert score.recall == 1.0, (kind, score)
        assert score.false_alarms == 0, (kind, score)
