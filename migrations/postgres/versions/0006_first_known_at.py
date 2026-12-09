"""System time for entities that are not versioned (Phase 2 S5, CORE-05).

loan, card and complaint rows are snapshots updated in place (their history is in loan_terms,
card_limit and complaint_status_event). The versioned graph needs to know since when the
platform has known each of them, so a historical graph ("as known at K") does not show a loan
before it was loaded. `first_known_at` is set once on insert and never updated. Existing rows are
backfilled from `ingested_at`, which can be later than the true first load: such rows appear
slightly later in historical views, never earlier.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TABLES = ("loan", "card", "complaint")


def upgrade() -> None:
    for table in TABLES:
        op.execute(
            f"""
            ALTER TABLE {table} ADD COLUMN first_known_at timestamptz;
            UPDATE {table} SET first_known_at = ingested_at;
            ALTER TABLE {table} ALTER COLUMN first_known_at SET DEFAULT clock_timestamp();
            ALTER TABLE {table} ALTER COLUMN first_known_at SET NOT NULL;
            """  # noqa: S608 - constant table names only
        )


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS first_known_at")
