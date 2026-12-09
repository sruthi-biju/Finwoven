"""Action queue (Phase 4 S7, CORE-09, GOV-02, handbook §10 "POST /actions", §11 human review).

- action_task: a follow-up a relationship manager takes on from a next-best-action insight of the
  customer's current decision snapshot. Purpose comes from the insight, never from the request:
  service follow-ups enter the queue open; sales follow-ups wait for a manager's approval, and
  nobody approves their own (checked here and in the API). "No action" is recorded as a closed
  task with that outcome, because no action is a valid result. Nothing here contacts a
  customer: the task records what a person did outside the system.
- Idempotency: (institution, creator, idempotency key) is unique, with a hash of the request so
  a reused key with a different body is refused instead of silently returning another task.
- action_event: append-only history (created, approved, rejected, completed, feedback). The
  action queue's live updates read it by increasing event id; updates of a task are recorded
  here in the same transaction.
- The API role may insert tasks and events and update only the lifecycle columns; it can never
  delete either table's rows. The worker has no access.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

TABLES = ("action_task", "action_event")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE action_task (
            action_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id   uuid NOT NULL REFERENCES institution (institution_id),
            party_id         uuid NOT NULL,
            insight_id       bigint NOT NULL,
            action_kind      text NOT NULL CHECK (action_kind ~ '^[a-z_]{1,40}$'),
            purpose          text NOT NULL CHECK (purpose IN ('service', 'sales', 'none')),
            title            text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
            channel          text CHECK (channel IN ('email', 'phone', 'sms', 'app', 'branch')),
            note             text CHECK (length(note) <= 1000),
            due_on           date,
            status           text NOT NULL CHECK (status IN ('pending_approval', 'open',
                                                             'rejected', 'done', 'cancelled')),
            created_by       uuid NOT NULL REFERENCES app_user (user_id),
            created_at       timestamptz NOT NULL DEFAULT now(),
            assigned_to      uuid NOT NULL REFERENCES app_user (user_id),
            idempotency_key  text NOT NULL CHECK (idempotency_key ~ '^[A-Za-z0-9._:-]{8,100}$'),
            request_hash     text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
            reviewed_by      uuid REFERENCES app_user (user_id),
            reviewed_at      timestamptz,
            review_note      text CHECK (length(review_note) <= 500),
            outcome          text CHECK (outcome IN ('completed', 'customer_declined',
                                                     'no_action_chosen', 'not_reachable',
                                                     'no_longer_relevant')),
            outcome_note     text CHECK (length(outcome_note) <= 1000),
            closed_at        timestamptz,
            closed_by        uuid REFERENCES app_user (user_id),
            feedback         text CHECK (feedback IN ('useful', 'not_useful')),
            feedback_reason  text CHECK (feedback_reason IN ('accurate', 'already_known',
                                                             'wrong_data', 'not_relevant',
                                                             'bad_timing', 'other')),
            updated_at       timestamptz NOT NULL DEFAULT now(),
            UNIQUE (institution_id, action_id),
            UNIQUE (institution_id, created_by, idempotency_key),
            FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id),
            FOREIGN KEY (institution_id, insight_id)
                REFERENCES insight (institution_id, insight_id),
            -- Four eyes: a reviewer is never the person who proposed the task.
            CHECK (reviewed_by IS NULL OR reviewed_by <> created_by),
            -- Only sales follow-ups are reviewed; a pending task is always a sales task.
            CHECK (status <> 'pending_approval' OR purpose = 'sales'),
            CHECK (reviewed_by IS NULL OR purpose = 'sales'),
            CHECK (status NOT IN ('done', 'cancelled') OR (outcome IS NOT NULL
                                                           AND closed_at IS NOT NULL)),
            CHECK (status <> 'rejected' OR reviewed_by IS NOT NULL)
        );
        CREATE INDEX action_task_party ON action_task (institution_id, party_id, status);
        CREATE INDEX action_task_status ON action_task (institution_id, status, created_at);

        CREATE TABLE action_event (
            event_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            action_id      bigint NOT NULL,
            party_id       uuid NOT NULL,
            event          text NOT NULL CHECK (event IN ('created', 'approved', 'rejected',
                                                          'closed', 'feedback')),
            actor_id       uuid NOT NULL REFERENCES app_user (user_id),
            occurred_at    timestamptz NOT NULL DEFAULT now(),
            details        jsonb NOT NULL DEFAULT '{}'::jsonb,
            FOREIGN KEY (institution_id, action_id)
                REFERENCES action_task (institution_id, action_id)
        );
        CREATE INDEX action_event_cursor ON action_event (institution_id, event_id);
        CREATE INDEX action_event_action ON action_event (institution_id, action_id);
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
            f"CREATE POLICY {table}_tenant ON {table} TO finwoven_app "
            "USING (institution_id = finwoven_current_institution()) "
            "WITH CHECK (institution_id = finwoven_current_institution())"
        )
    op.execute(
        """
        GRANT SELECT, INSERT ON action_task, action_event TO finwoven_app;
        GRANT UPDATE (status, reviewed_by, reviewed_at, review_note, outcome, outcome_note,
                      closed_at, closed_by, feedback, feedback_reason, updated_at)
            ON action_task TO finwoven_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS action_event, action_task")
