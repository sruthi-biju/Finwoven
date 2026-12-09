"""`dev.py reset-dev --yes`: empty the development database and graph so a new simulation can be
seeded (for example after a phase changes what the simulator generates).

Destructive for the dev database only: it refuses the test database and any non-synthetic
mode. PostgreSQL is migrated down to base and up to head (every table recreated empty); the
Neo4j projection of every institution is deleted (migration records stay). Take a backup first
if the data matters (`dev.py backup`); synthetic data can always be regenerated with `seed`.
"""

from __future__ import annotations

import sys

from neo4j import WRITE_ACCESS, GraphDatabase
from neo4j.exceptions import ServiceUnavailable

from app.core.settings import assert_synthetic, get_settings
from app.devtools.migrate import pg_downgrade, pg_upgrade
from app.graph.queries import write_query

BATCH = 5_000


def run() -> int:
    settings = get_settings()
    assert_synthetic(settings)
    database = settings.pg_db
    if database == settings.pg_test_db:
        print("refusing: FINWOVEN_PG_DB points at the test database", file=sys.stderr)
        return 2
    # The graph first: if Neo4j is down nothing has been deleted yet.
    auth = (settings.neo4j_user, settings.neo4j_password.get_secret_value())
    deleted = 0
    try:
        with (
            GraphDatabase.driver(settings.neo4j_uri, auth=auth) as driver,
            driver.session(
                database=settings.neo4j_database, default_access_mode=WRITE_ACCESS
            ) as session,
        ):
            while True:
                record = session.run(
                    write_query("reset.delete_projection_batch"), {"batch": BATCH}
                ).single(strict=True)
                if record["deleted"] == 0:
                    break
                deleted += record["deleted"]
    except ServiceUnavailable:
        print("neo4j is not running: start it first; nothing was deleted", file=sys.stderr)
        return 1
    print(f"neo4j: deleted {deleted} projected nodes")
    pg_downgrade(database, "base")
    pg_upgrade(database)
    print(f"postgres: {database} emptied and migrated to head")
    return 0
