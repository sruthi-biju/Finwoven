"""Versioned intelligence rules (Phase 3 S1, handbook §8 "rules are configurable, versioned and
approved").

- rule_set: one row per engine and version, with its thresholds (JSON, validated by the API
  against app.intelligence.rules). Status draft -> approved -> retired. Only one approved version
  per engine and institution runs at a time; approving a new one retires the previous one.
- approval_basis records why a version is approved: `reviewer` (a compliance user, never the
  user who created it) or `seed_illustrative` (the demo seed's v1, whose thresholds are
  illustrative and uncalibrated; it is not anyone's approval).
- Nothing is deleted: retired versions stay so that every stored insight can name the exact
  rules it used.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

ENGINES = ("opportunity", "churn", "needs", "next_best_action")
_ENGINES_SQL = ", ".join(f"'{e}'" for e in ENGINES)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE rule_set (
            rule_set_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            engine         text NOT NULL CHECK (engine IN ({_ENGINES_SQL})),
            version        integer NOT NULL CHECK (version > 0),
            thresholds     jsonb NOT NULL CHECK (jsonb_typeof(thresholds) = 'object'),
            label          text NOT NULL CHECK (length(label) BETWEEN 1 AND 200),
            status         text NOT NULL DEFAULT 'draft'
                           CHECK (status IN ('draft', 'approved', 'retired')),
            created_at     timestamptz NOT NULL DEFAULT now(),
            created_by     uuid REFERENCES app_user (user_id),
            approval_basis text CHECK (approval_basis IN ('reviewer', 'seed_illustrative')),
            approved_at    timestamptz,
            approved_by    uuid REFERENCES app_user (user_id),
            approval_note  text CHECK (length(approval_note) <= 500),
            retired_at     timestamptz,
            UNIQUE (institution_id, rule_set_id),
            UNIQUE (institution_id, engine, version),
            CHECK ((status = 'draft') = (approval_basis IS NULL)),
            CHECK ((status = 'draft') = (approved_at IS NULL)),
            CHECK ((approval_basis = 'reviewer') = (approved_by IS NOT NULL)),
            -- Four eyes: whoever wrote a version cannot approve it.
            CHECK (approved_by IS NULL OR created_by IS NULL OR approved_by <> created_by),
            CHECK ((status = 'retired') = (retired_at IS NOT NULL))
        );
        CREATE UNIQUE INDEX rule_set_one_approved ON rule_set (institution_id, engine)
            WHERE status = 'approved';

        ALTER TABLE rule_set ENABLE ROW LEVEL SECURITY;
        ALTER TABLE rule_set FORCE ROW LEVEL SECURITY;
        CREATE POLICY rule_set_migrator ON rule_set TO finwoven_migrator
            USING (true) WITH CHECK (true);
        CREATE POLICY rule_set_tenant ON rule_set TO finwoven_app, finwoven_worker
            USING (institution_id = finwoven_current_institution())
            WITH CHECK (institution_id = finwoven_current_institution());

        -- Rules are governance configuration, not customer facts: the API writes drafts and
        -- approvals (permission-checked and audited); the worker only reads them.
        GRANT SELECT, INSERT ON rule_set TO finwoven_app;
        GRANT UPDATE (status, approval_basis, approved_at, approved_by, approval_note, retired_at)
            ON rule_set TO finwoven_app;
        GRANT SELECT ON rule_set TO finwoven_worker;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS rule_set")
