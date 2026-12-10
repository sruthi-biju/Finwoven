"""Correction requests for bank source records (owner decision 2026-12-10, ADR-073).

Upstream banking systems stay authoritative for their records (handbook §47). A permitted user
can still propose a fix to a field of a record the platform loaded; nothing changes until a
compliance user who did not ask approves. The worker then lands the corrected record as a new
version of the same source record (event type `correction`) and loads it through the normal
ingestion path, so validation, bitemporal versioning, provenance, the outbox and the graph all
behave as for a correction sent by the source.

- record_correction: what to change (source record, version it was based on, field, current
  and proposed values), why, who asked, who decided, and what was applied.
- Four eyes in the database: the decider is never the requester; a rejection needs a note.
- The app role can insert requests and record a decision; only the worker marks them applied
  or failed and links the landed source record.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-10
"""

from __future__ import annotations

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE record_correction (
            correction_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id    uuid NOT NULL REFERENCES institution (institution_id),
            party_id          uuid NOT NULL,
            source_system     text NOT NULL CHECK (source_system IN ('core_banking', 'registry')),
            entity_type       text NOT NULL CHECK (entity_type IN ('party', 'profile_fact')),
            source_record_id  text NOT NULL CHECK (length(source_record_id) BETWEEN 1 AND 64),
            base_version      integer NOT NULL CHECK (base_version >= 1),
            field             text NOT NULL CHECK (field IN ('display_name', 'segment', 'status',
                                  'amount_minor', 'verification_status')),
            current_value     text CHECK (length(current_value) <= 200),
            proposed_value    text NOT NULL CHECK (length(proposed_value) BETWEEN 1 AND 200),
            reason            text NOT NULL CHECK (length(reason) BETWEEN 3 AND 500),
            requested_by      uuid NOT NULL REFERENCES app_user (user_id),
            requested_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
            status            text NOT NULL DEFAULT 'requested'
                                  CHECK (status IN ('requested', 'rejected', 'approved',
                                                    'applied', 'failed')),
            decided_by        uuid REFERENCES app_user (user_id),
            decided_at        timestamptz,
            decision_note     text CHECK (length(decision_note) <= 500),
            applied_at        timestamptz,
            applied_version   integer CHECK (applied_version > base_version),
            failure           text CHECK (length(failure) <= 500),
            UNIQUE (institution_id, correction_id),
            CHECK (decided_by IS NULL OR decided_by <> requested_by),
            CHECK ((status = 'requested') = (decided_at IS NULL)),
            CHECK ((status = 'requested') = (decided_by IS NULL)),
            CHECK (status <> 'rejected' OR decision_note IS NOT NULL),
            CHECK ((status = 'applied') = (applied_version IS NOT NULL)),
            CHECK ((status IN ('applied', 'failed')) = (applied_at IS NOT NULL)),
            CHECK ((status = 'failed') = (failure IS NOT NULL)),
            FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)
        );
        -- One open request per field of a source record.
        CREATE UNIQUE INDEX record_correction_open ON record_correction
            (institution_id, source_system, source_record_id, field)
            WHERE status IN ('requested', 'approved');
        CREATE INDEX record_correction_queue ON record_correction (institution_id, requested_at)
            WHERE status = 'requested';
        CREATE INDEX record_correction_party ON record_correction (institution_id, party_id);
        ALTER TABLE record_correction ENABLE ROW LEVEL SECURITY;
        ALTER TABLE record_correction FORCE ROW LEVEL SECURITY;
        CREATE POLICY record_correction_migrator ON record_correction TO finwoven_migrator
            USING (true) WITH CHECK (true);
        CREATE POLICY record_correction_tenant ON record_correction
            TO finwoven_app, finwoven_worker
            USING (institution_id = finwoven_current_institution())
            WITH CHECK (institution_id = finwoven_current_institution());
        GRANT SELECT ON record_correction TO finwoven_app, finwoven_worker;
        GRANT INSERT ON record_correction TO finwoven_app;
        GRANT UPDATE (status, decided_by, decided_at, decision_note) ON record_correction
            TO finwoven_app;
        GRANT UPDATE (status, applied_at, applied_version, failure) ON record_correction
            TO finwoven_worker;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS record_correction")
