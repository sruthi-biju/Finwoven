"""The retention policy covers every table and matches the code that enforces it (Phase 6 S5)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import psycopg
import pytest

from app.audit.retention import RETENTION, WEALTH_REQUEST_DAYS, erase_tables, render_markdown
from app.core.settings import Settings
from worker import retention as worker_retention

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "governance" / "retention-policy.md"


def _migration_0021() -> object:
    path = ROOT / "migrations" / "postgres" / "versions" / "0021_wealth_tracking.py"
    spec = importlib.util.spec_from_file_location("m0021", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_erase_tables_match_the_erasure_function() -> None:
    assert erase_tables() == set(_migration_0021().ERASE_ORDER)  # type: ignore[attr-defined]


def test_purge_windows_match_the_worker_and_settings() -> None:
    assert WEALTH_REQUEST_DAYS == worker_retention.WEALTH_REQUEST_RETENTION_DAYS
    assert (
        RETENTION["assistant_gap"].days
        == Settings.model_fields["assistant_gap_retention_days"].default
    )
    purged = {t for t, r in RETENTION.items() if r.category == "purge"}
    assert set(worker_retention._PURGE) <= purged


def test_doc_is_the_rendered_policy() -> None:
    assert DOC.read_text(encoding="utf-8") == render_markdown() + "\n", (
        "regenerate: uv run --project backend python -m app.audit.retention > "
        "docs/governance/retention-policy.md"
    )


@pytest.mark.integration
def test_every_table_has_a_rule(migrator: psycopg.Connection) -> None:
    rows = migrator.execute(
        "SELECT CASE WHEN n.nspname = 'public' THEN c.relname"
        " ELSE n.nspname || '.' || c.relname END"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname IN ('public', 'sim_truth') AND c.relkind IN ('r', 'p')"
    ).fetchall()
    tables = {r[0] for r in rows}
    assert tables - set(RETENTION) == set(), "add a retention rule for these tables"
    assert set(RETENTION) - tables == set(), "these rules name tables that do not exist"
