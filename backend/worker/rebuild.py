"""Rebuild and reconcile the Neo4j projection from PostgreSQL (CORE-04, ADR-002, ADR-031).

The graph is a projection: PostgreSQL is the record. `rebuild` deletes one institution's graph
and projects every party again, directly from the canonical model (the same per-party code the
worker runs for `party.changed`), so a rebuild equals the live projection. `check` compares
canonical counts with graph counts per relationship type, and reports the outbox backlog,
because counts only agree once pending events are applied.

Run as `python -m worker.rebuild [--institution-id ID | --all] [--check-only]`
(or `python scripts/dev.py graph-rebuild`).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg
from neo4j import WRITE_ACCESS, AsyncDriver, AsyncManagedTransaction
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import create_engine_for, tenant_transaction
from app.core.loop import loop_factory
from app.core.settings import Settings, assert_synthetic, get_settings
from app.devtools.seed_users import DEMO_INSTITUTION_ID
from app.graph.driver import GraphReader, create_driver
from app.graph.queries import write_query
from worker.party_state import read_party
from worker.projector import OutboxEvent, _apply_party

# Canonical count of what the projection should hold, per relationship type from a Party.
# Same selections as worker.party_state (every version; verified ownership only).
CANONICAL_COUNTS = """
    SELECT 'parties' AS kind, count(*) AS n FROM party
    UNION ALL SELECT 'HOLDS', (SELECT count(*) FROM account_holder)
        + (SELECT count(*) FROM loan l WHERE EXISTS
              (SELECT 1 FROM loan_terms t WHERE t.loan_id = l.loan_id))
        + (SELECT count(*) FROM card) + (SELECT count(*) FROM insurance_policy)
        + (SELECT count(*) FROM wealth_holding)
    UNION ALL SELECT 'HAS_COMPLAINT', count(*) FROM complaint
    UNION ALL SELECT 'ASSIGNED_TO', count(*) FROM rm_assignment
    UNION ALL SELECT 'HAS_PROFILE_FACT', count(*) FROM financial_profile_fact
    UNION ALL SELECT 'MERGED_INTO', count(*) FROM party_merge
    UNION ALL SELECT 'INTERESTED_IN', count(*) FROM interest_feedback
    UNION ALL SELECT 'HAS_GOAL', count(*) FROM investor_goal
    UNION ALL SELECT 'HAS_PLAN', count(*) FROM wealth_plan
    UNION ALL SELECT relation, count(*) FROM ownership_assertion
        WHERE verification_status = 'verified' GROUP BY relation
"""
KINDS = (
    "parties",
    "HOLDS",
    "HAS_COMPLAINT",
    "ASSIGNED_TO",
    "HAS_PROFILE_FACT",
    "MERGED_INTO",
    "INTERESTED_IN",
    "HAS_GOAL",
    "HAS_PLAN",
    "OWNS",
    "DIRECTOR_OF",
    "EMPLOYED_BY",
)
DELETE_BATCH = 5_000


@dataclass
class GraphCheck:
    institution_id: uuid.UUID
    canonical: dict[str, int] = field(default_factory=dict)
    graph: dict[str, int] = field(default_factory=dict)
    pending_events: int = 0

    @property
    def mismatches(self) -> dict[str, tuple[int, int]]:
        return {
            k: (self.canonical.get(k, 0), self.graph.get(k, 0))
            for k in KINDS
            if self.canonical.get(k, 0) != self.graph.get(k, 0)
        }

    @property
    def ok(self) -> bool:
        return not self.mismatches


async def party_ids(engine: AsyncEngine, institution_id: uuid.UUID) -> list[uuid.UUID]:
    async with tenant_transaction(engine, institution_id) as conn:
        rows = await conn.execute(text("SELECT party_id FROM party ORDER BY party_key"))
        return [r[0] for r in rows]


async def check(
    engine: AsyncEngine, driver: AsyncDriver, database: str, institution_id: uuid.UUID
) -> GraphCheck:
    result = GraphCheck(institution_id)
    async with tenant_transaction(engine, institution_id) as conn:
        for kind, n in await conn.execute(text(CANONICAL_COUNTS)):
            result.canonical[kind] = int(n)
        pending = await conn.execute(
            text(
                "SELECT count(*) FROM outbox_event WHERE processed_at IS NULL"
                " AND quarantined_at IS NULL"
            )
        )
        result.pending_events = int(pending.scalar_one())
    reader = GraphReader(driver, database)
    inst = str(institution_id)
    rows = await reader.run("reconcile.party_count", institution_id=inst)
    result.graph["parties"] = int(rows[0]["n"]) if rows else 0
    for row in await reader.run("reconcile.edge_counts", institution_id=inst):
        result.graph[row["rel"]] = int(row["n"])
    return result


async def rebuild(
    engine: AsyncEngine, driver: AsyncDriver, database: str, institution_id: uuid.UUID
) -> int:
    """Delete the institution's graph and project every party again. Returns parties projected.
    Safe to run while the worker runs: both write whole per-party subgraphs from PostgreSQL."""
    inst = str(institution_id)
    async with driver.session(database=database, default_access_mode=WRITE_ACCESS) as session:
        while True:

            async def wipe(tx: AsyncManagedTransaction) -> int:
                result = await tx.run(
                    write_query("rebuild.delete_institution_batch"),
                    {"institution_id": inst, "batch": DELETE_BATCH},
                )
                record = await result.single(strict=True)
                return int(record["deleted"])

            if await session.execute_write(wipe) == 0:
                break
    rebuild_id = uuid.uuid4()
    count = 0
    event = OutboxEvent(0, rebuild_id, institution_id, "graph.rebuild", {}, 0)
    for pid in await party_ids(engine, institution_id):
        state = await read_party(engine, institution_id, pid)
        if state is None:  # cannot happen inside one institution; parties are never deleted
            continue

        async def work(tx: AsyncManagedTransaction, st: dict[str, Any] = state) -> None:
            await _apply_party(tx, event, st)

        async with driver.session(database=database, default_access_mode=WRITE_ACCESS) as s:
            await s.execute_write(work)
        count += 1
    return count


def institutions(settings: Settings) -> list[uuid.UUID]:
    """Every institution (RLS hides them from the worker role, so the migrator lists them)."""
    with psycopg.connect(settings.pg_conninfo("migrator")) as conn:
        rows = conn.execute("SELECT institution_id FROM institution ORDER BY code").fetchall()
    return [r[0] for r in rows]


def report(c: GraphCheck) -> None:
    print(f"institution {c.institution_id}: pending outbox events {c.pending_events}")
    for kind in KINDS:
        canon, graph = c.canonical.get(kind, 0), c.graph.get(kind, 0)
        mark = "PASS " if canon == graph else "BREAK"
        print(f"  {mark} {kind:17} canonical {canon:8}  graph {graph:8}")
    if not c.ok and c.pending_events:
        print("  (counts can differ until the worker applies the pending events)")


async def main_async(settings: Settings, args: argparse.Namespace) -> int:
    assert_synthetic(settings)
    engine = create_engine_for(settings, "worker")
    driver = create_driver(settings)
    try:
        if args.all:
            targets = institutions(settings)
        else:
            targets = [
                uuid.UUID(args.institution_id) if args.institution_id else DEMO_INSTITUTION_ID
            ]
        failed = False
        for inst in targets:
            if not args.check_only:
                n = await rebuild(engine, driver, settings.neo4j_database, inst)
                print(f"institution {inst}: rebuilt {n} parties")
            result = await check(engine, driver, settings.neo4j_database, inst)
            report(result)
            failed |= not result.ok
        print("RESULT:", "FAIL" if failed else "PASS")
        return 1 if failed else 0
    finally:
        await driver.close()
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="worker.rebuild", description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--institution-id", help="default: the demo institution")
    group.add_argument("--all", action="store_true", help="every institution")
    parser.add_argument("--check-only", action="store_true", help="compare counts, no rebuild")
    args = parser.parse_args(argv)
    return asyncio.run(main_async(get_settings(), args), loop_factory=loop_factory())


if __name__ == "__main__":
    sys.exit(main())
