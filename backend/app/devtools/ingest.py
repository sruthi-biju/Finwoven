"""`dev.py ingest`: load landed source records into the canonical model (as finwoven_worker)."""

from __future__ import annotations

import uuid

import psycopg

from app.core.settings import get_settings
from app.devtools.seed_users import DEMO_INSTITUTION_ID
from app.ingestion.load import LoadResult, load


def print_result(result: LoadResult) -> None:
    print(
        f"loaded {result.loaded}, rejected {result.rejected}, superseded {result.superseded}, "
        f"held for identity review {result.held}, "
        f"party updates queued for the graph {result.parties_changed}"
    )
    for rule, count in sorted(result.issues.items()):
        print(f"  data-quality issue {rule}: {count}")


def run(*, institution_id: str | None = None, database: str | None = None) -> int:
    settings = get_settings()
    inst = uuid.UUID(institution_id) if institution_id else DEMO_INSTITUTION_ID
    with psycopg.connect(settings.pg_conninfo("worker", database=database), autocommit=True) as c:
        print_result(load(c, inst))
    return 0
