"""Assistant gap log (Phase 4 S9b, CORE-10, GOV-01; owner request 2026-12-09).

When the assistant cannot answer because no approved tool fits the question, the API records the
gap so admin and compliance can see which questions recur and decide which new approved tool to
build. Nothing is generated from it: a new tool still goes through code, tests and review.

- assistant_gap: the question with personal details removed (customer ids and names, numbers,
  e-mail addresses, links and other capitalised names are replaced before it is stored; the
  raw text is never stored), a normalised key for grouping, who asked (user and role), when,
  and the nearest approved tools by word overlap. No customer id is stored.
- Tenant RLS, forced. The app inserts and reads; nobody updates. The worker deletes rows older
  than the retention period (FINWOVEN_ASSISTANT_GAP_RETENTION_DAYS, default 180).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE assistant_gap (
            gap_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id  uuid NOT NULL REFERENCES institution (institution_id),
            user_id         uuid NOT NULL REFERENCES app_user (user_id),
            role            text NOT NULL CHECK (role ~ '^[a-z_]{1,20}$'),
            occurred_at     timestamptz NOT NULL DEFAULT now(),
            question        text NOT NULL CHECK (length(question) BETWEEN 1 AND 300),
            question_key    text NOT NULL CHECK (length(question_key) BETWEEN 1 AND 300),
            nearest_tools   text[] NOT NULL DEFAULT '{}'
                CHECK (cardinality(nearest_tools) <= 3),
            redactions      integer NOT NULL DEFAULT 0 CHECK (redactions >= 0)
        );
        CREATE INDEX assistant_gap_key ON assistant_gap (institution_id, question_key);
        CREATE INDEX assistant_gap_time ON assistant_gap (institution_id, occurred_at);
        ALTER TABLE assistant_gap ENABLE ROW LEVEL SECURITY;
        ALTER TABLE assistant_gap FORCE ROW LEVEL SECURITY;
        CREATE POLICY assistant_gap_migrator ON assistant_gap TO finwoven_migrator
            USING (true) WITH CHECK (true);
        CREATE POLICY assistant_gap_tenant ON assistant_gap TO finwoven_app, finwoven_worker
            USING (institution_id = finwoven_current_institution())
            WITH CHECK (institution_id = finwoven_current_institution());
        GRANT SELECT, INSERT ON assistant_gap TO finwoven_app;
        GRANT SELECT, DELETE ON assistant_gap TO finwoven_worker;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS assistant_gap")
