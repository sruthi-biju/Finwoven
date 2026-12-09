"""Wealth 5E: RM game plans with adviser review and customer outcomes (WEALTH-06, WEALTH-07,
handbook §18.7 steps 6-7). Behind FINWOVEN_FEATURE_WEALTH.

- app_user.role gains 'adviser' (permission wealth:review, separate from the RM's wealth:write).
- wealth_plan: insert-only meeting plans built from a stored allocation scenario. A changed plan
  is a new row that names the one it supersedes. Status moves only forward (draft -> submitted
  -> approved / rejected / withdrawn); the app may update status columns only.
- plan_review: insert-only adviser decisions with the four checks (suitability, conflicts,
  terms, consent); the reviewer is never the author (also checked in the database).
- plan_outcome: insert-only customer outcomes. Recording "accepted" creates no order, trade or
  contact.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

INST = "institution_id uuid NOT NULL REFERENCES institution (institution_id)"
PARTY_FK = "FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)"
TABLES = ("wealth_plan", "plan_review", "plan_outcome")


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app_user DROP CONSTRAINT app_user_role_check;
        ALTER TABLE app_user ADD CONSTRAINT app_user_role_check
            CHECK (role IN ('rm', 'manager', 'compliance', 'admin', 'adviser'));
        """
    )
    op.execute(
        "ALTER TABLE allocation_scenario ADD CONSTRAINT allocation_scenario_inst_id"
        " UNIQUE (institution_id, scenario_id)"
    )
    op.execute(
        f"""
        CREATE TABLE wealth_plan (
            plan_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            party_id       uuid NOT NULL,
            goal_key       text NOT NULL,
            scenario_id    bigint NOT NULL,
            supersedes     bigint,
            content        jsonb NOT NULL CHECK (jsonb_typeof(content) = 'object'),
            fingerprint    jsonb NOT NULL CHECK (jsonb_typeof(fingerprint) = 'object'),
            follow_up_permitted boolean NOT NULL,
            status         text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted',
                               'approved', 'rejected', 'withdrawn')),
            created_by     uuid NOT NULL REFERENCES app_user (user_id),
            created_at     timestamptz NOT NULL DEFAULT clock_timestamp(),
            submitted_at   timestamptz,
            decided_at     timestamptz,
            UNIQUE (institution_id, plan_id),
            CHECK ((status = 'draft') = (submitted_at IS NULL) OR status = 'withdrawn'),
            CHECK ((status IN ('approved', 'rejected')) = (decided_at IS NOT NULL)),
            {PARTY_FK},
            FOREIGN KEY (institution_id, scenario_id)
                REFERENCES allocation_scenario (institution_id, scenario_id),
            FOREIGN KEY (institution_id, supersedes) REFERENCES wealth_plan (institution_id, plan_id)
        );
        CREATE INDEX wealth_plan_party ON wealth_plan (institution_id, party_id, created_at);
        CREATE INDEX wealth_plan_queue ON wealth_plan (institution_id, submitted_at)
            WHERE status = 'submitted';

        CREATE TABLE plan_review (
            review_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            plan_id        bigint NOT NULL,
            decision       text NOT NULL CHECK (decision IN ('approved', 'rejected')),
            checks         jsonb NOT NULL CHECK (jsonb_typeof(checks) = 'object'),
            note           text CHECK (length(note) <= 500),
            reviewer       uuid NOT NULL REFERENCES app_user (user_id),
            author         uuid NOT NULL REFERENCES app_user (user_id),
            reviewed_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            CHECK (reviewer <> author),
            CHECK (decision = 'rejected' OR (checks ->> 'suitability' = 'true'
                   AND checks ->> 'conflicts' = 'true' AND checks ->> 'terms' = 'true'
                   AND checks ->> 'consent' = 'true')),
            UNIQUE (institution_id, plan_id),
            FOREIGN KEY (institution_id, plan_id) REFERENCES wealth_plan (institution_id, plan_id)
        );

        CREATE TABLE plan_outcome (
            outcome_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            plan_id        bigint NOT NULL,
            outcome        text NOT NULL CHECK (outcome IN ('accepted', 'declined', 'no_action',
                               'cancelled', 'complaint')),
            note           text CHECK (length(note) <= 300),
            recorded_by    uuid NOT NULL REFERENCES app_user (user_id),
            recorded_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            FOREIGN KEY (institution_id, plan_id) REFERENCES wealth_plan (institution_id, plan_id)
        );
        CREATE INDEX plan_outcome_plan ON plan_outcome (institution_id, plan_id, recorded_at);
        """
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_migrator ON {table} TO finwoven_migrator "
            "USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE POLICY {table}_tenant ON {table} TO finwoven_app, finwoven_worker "
            "USING (institution_id = finwoven_current_institution()) "
            "WITH CHECK (institution_id = finwoven_current_institution())"
        )
    op.execute(
        f"""
        GRANT SELECT ON {", ".join(TABLES)} TO finwoven_app, finwoven_worker;
        GRANT INSERT ON {", ".join(TABLES)} TO finwoven_app;
        GRANT UPDATE (status, submitted_at, decided_at) ON wealth_plan TO finwoven_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS " + ", ".join(reversed(TABLES)))
    op.execute(
        "ALTER TABLE allocation_scenario DROP CONSTRAINT IF EXISTS allocation_scenario_inst_id"
    )
    op.execute(
        """
        DELETE FROM app_user WHERE role = 'adviser';
        ALTER TABLE app_user DROP CONSTRAINT app_user_role_check;
        ALTER TABLE app_user ADD CONSTRAINT app_user_role_check
            CHECK (role IN ('rm', 'manager', 'compliance', 'admin'));
        """
    )
