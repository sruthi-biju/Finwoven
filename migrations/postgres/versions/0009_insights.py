"""Insights, evidence and decision snapshots (Phase 3 S7, handbook §8, CORE-05..08).

- insight_refresh: parties whose insights must be recomputed (a party changed, a merge, or a new
  day for time-based rules). Written by the worker when it sees `party.changed`; consumed by the
  worker with SKIP LOCKED. Independent of Neo4j, so a graph outage does not stop insights.
- decision_snapshot: one computation for one party at an explicit cutoff (valid_at, known_at),
  with the rule set ids it used and the feature values it saw. One `current` snapshot per party;
  a newer one supersedes it (kept, never deleted), so "what did we show at time K" is answerable.
- insight: each output (candidate, flag, need, action) of a snapshot. Needs carry a review status
  that a relationship manager may set (confirm or dismiss); nothing else is editable.
- insight_evidence: the source records each insight cites ("table:key"), indexed so that a
  correction can find the insights that cited a record.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

TABLES = ("insight_refresh", "decision_snapshot", "insight", "insight_evidence")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE insight_refresh (
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            party_id       uuid NOT NULL,
            reason         text NOT NULL CHECK (reason IN ('party_changed', 'daily', 'rules_changed',
                                                           'manual')),
            requested_at   timestamptz NOT NULL DEFAULT now(),
            attempts       integer NOT NULL DEFAULT 0,
            leased_until   timestamptz,
            last_error     text CHECK (length(last_error) <= 500),
            PRIMARY KEY (institution_id, party_id),
            FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)
        );

        CREATE TABLE decision_snapshot (
            snapshot_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id   uuid NOT NULL REFERENCES institution (institution_id),
            party_id         uuid NOT NULL,
            valid_at         date NOT NULL,
            known_at         timestamptz NOT NULL,
            computed_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
            trigger          text NOT NULL CHECK (trigger IN ('party_changed', 'daily',
                                                              'rules_changed', 'manual')),
            rule_set_ids     jsonb NOT NULL CHECK (jsonb_typeof(rule_set_ids) = 'object'),
            missing_engines  text[] NOT NULL DEFAULT '{}',
            features         jsonb NOT NULL CHECK (jsonb_typeof(features) = 'object'),
            status           text NOT NULL DEFAULT 'current'
                             CHECK (status IN ('current', 'superseded')),
            superseded_at    timestamptz,
            supersede_reason text,
            CHECK ((status = 'current') = (superseded_at IS NULL)),
            CHECK (known_at <= computed_at),
            UNIQUE (institution_id, snapshot_id),
            FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)
        );
        CREATE UNIQUE INDEX decision_snapshot_one_current ON decision_snapshot
            (institution_id, party_id) WHERE status = 'current';
        CREATE INDEX decision_snapshot_party_time ON decision_snapshot
            (institution_id, party_id, computed_at);

        CREATE TABLE insight (
            insight_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            snapshot_id    bigint NOT NULL,
            party_id       uuid NOT NULL,
            engine         text NOT NULL CHECK (engine IN ('opportunity', 'churn', 'needs',
                                                           'next_best_action')),
            kind           text NOT NULL CHECK (kind IN ('candidate', 'flag', 'need', 'action')),
            code           text NOT NULL CHECK (code ~ '^[a-z][a-z0-9_]{1,63}$'),
            rank           integer NOT NULL CHECK (rank >= 0),
            payload        jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
            review_status  text CHECK (review_status IN ('open', 'confirmed', 'dismissed')),
            reviewed_by    uuid REFERENCES app_user (user_id),
            reviewed_at    timestamptz,
            review_note    text CHECK (length(review_note) <= 500),
            CHECK ((kind = 'need') = (review_status IS NOT NULL)),
            CHECK ((review_status IN ('confirmed', 'dismissed')) = (reviewed_at IS NOT NULL)),
            CHECK ((reviewed_at IS NULL) = (reviewed_by IS NULL)),
            UNIQUE (institution_id, insight_id),
            FOREIGN KEY (institution_id, snapshot_id)
                REFERENCES decision_snapshot (institution_id, snapshot_id),
            FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)
        );
        CREATE INDEX insight_snapshot ON insight (institution_id, snapshot_id);

        CREATE TABLE insight_evidence (
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            insight_id     bigint NOT NULL,
            ref            text NOT NULL CHECK (ref ~ '^[a-z_]+:[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$'),
            PRIMARY KEY (institution_id, insight_id, ref),
            FOREIGN KEY (institution_id, insight_id) REFERENCES insight (institution_id, insight_id)
        );
        CREATE INDEX insight_evidence_ref ON insight_evidence (institution_id, ref);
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
    # The refresh queue holds only (institution, party) ids; like outbox_event, the worker is its
    # single dispatcher across institutions (ADR-022). Computation itself runs in the party's
    # institution scope.
    op.execute(
        "CREATE POLICY insight_refresh_dispatcher ON insight_refresh FOR ALL TO finwoven_worker "
        "USING (true) WITH CHECK (true)"
    )
    # Insights are derived data computed by the worker; the API reads them and may only record a
    # relationship manager's review of a need (ADR-030: the API never writes customer facts).
    op.execute(
        """
        GRANT SELECT ON decision_snapshot, insight, insight_evidence TO finwoven_app;
        GRANT UPDATE (review_status, reviewed_by, reviewed_at, review_note) ON insight
            TO finwoven_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON insight_refresh TO finwoven_worker;
        GRANT SELECT, INSERT ON decision_snapshot, insight, insight_evidence TO finwoven_worker;
        GRANT UPDATE (status, superseded_at, supersede_reason) ON decision_snapshot
            TO finwoven_worker;
        GRANT SELECT ON rule_set TO finwoven_worker;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS insight_evidence, insight, decision_snapshot, insight_refresh")
