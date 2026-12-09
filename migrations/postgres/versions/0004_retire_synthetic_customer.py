"""Retire the phase 0 synthetic_customer table: the customer list and graph now read the
canonical party model (0003). Downgrade recreates the empty table and its policies.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS synthetic_customer")


def downgrade() -> None:
    op.execute(
        """
        CREATE TABLE synthetic_customer (
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            customer_id    text NOT NULL CHECK (customer_id ~ '^[A-Za-z0-9._:-]{1,64}$'),
            display_name   text NOT NULL,
            segment        text NOT NULL CHECK (segment IN ('mass', 'affluent', 'private')),
            products       jsonb NOT NULL DEFAULT '[]'::jsonb,
            seed           bigint NOT NULL,
            synthetic      boolean NOT NULL DEFAULT true CHECK (synthetic),
            created_at     timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (institution_id, customer_id)
        );
        ALTER TABLE synthetic_customer ENABLE ROW LEVEL SECURITY;
        ALTER TABLE synthetic_customer FORCE ROW LEVEL SECURITY;
        CREATE POLICY synthetic_customer_migrator ON synthetic_customer TO finwoven_migrator
            USING (true) WITH CHECK (true);
        CREATE POLICY synthetic_customer_tenant ON synthetic_customer TO finwoven_app, finwoven_worker
            USING (institution_id = finwoven_current_institution())
            WITH CHECK (institution_id = finwoven_current_institution());
        GRANT SELECT, INSERT ON synthetic_customer TO finwoven_app;
        GRANT SELECT ON synthetic_customer TO finwoven_worker;
        """
    )
