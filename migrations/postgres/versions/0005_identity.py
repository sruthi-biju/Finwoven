"""Identity resolution (Phase 2, CORE-02, handbook §4 identity steps 3-5).

- source_record gains status `held`: a record that cannot be linked until a person decides an
  identity question waits instead of being dropped.
- party_identifier (the source-key -> party mapping, with system-time history) records how each
  link was made: from a source cross-reference, a reviewer's decision, or an approved match rule.
- identity_review_case: one open question per source key (unverified or conflicting
  cross-reference, candidate match, possible duplicate party), with payload-free evidence.
- identity_case_record: which held source records wait on which case.
- party_merge: merge lineage. A merge never deletes the merged party; a split closes the merge
  (system_to, split_by) and restores the merged party.
- match_key: keyed hashes (HMAC-SHA256) of synthetic national ID, date of birth and mobile per
  party or product-system customer, with system-time history. Raw values are never stored
  (owner decision D1); only the worker can read them.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

# Same list as migration 0003 (migrations must not import each other).
_SYSTEMS = (
    "core_banking",
    "cards",
    "loans",
    "wealth",
    "insurance",
    "crm",
    "complaints",
    "xref",
    "registry",
)
_SYSTEMS_SQL = ", ".join(f"'{s}'" for s in _SYSTEMS)
NEW_TABLES = ("identity_review_case", "identity_case_record", "party_merge", "match_key")


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE source_record DROP CONSTRAINT source_record_ingest_status_check;
        ALTER TABLE source_record ADD CONSTRAINT source_record_ingest_status_check
            CHECK (ingest_status IN ('received', 'loaded', 'rejected', 'superseded', 'held'));
        CREATE INDEX source_record_held_idx ON source_record (institution_id)
            WHERE ingest_status = 'held';

        ALTER TABLE party DROP CONSTRAINT party_status_check;
        ALTER TABLE party ADD CONSTRAINT party_status_check
            CHECK (status IN ('active', 'dormant', 'closed', 'merged'));
        ALTER TABLE party ADD COLUMN merged_into_party_id uuid;
        ALTER TABLE party ADD CONSTRAINT party_merged_into_fk
            FOREIGN KEY (institution_id, merged_into_party_id)
            REFERENCES party (institution_id, party_id);
        ALTER TABLE party ADD CONSTRAINT party_merged_consistent
            CHECK ((status = 'merged') = (merged_into_party_id IS NOT NULL)
                   AND merged_into_party_id IS DISTINCT FROM party_id);

        CREATE TABLE identity_review_case (
            case_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id     uuid NOT NULL REFERENCES institution (institution_id),
            id_source_system   text NOT NULL CHECK (id_source_system IN ({_SYSTEMS_SQL})),
            source_party_key   text NOT NULL CHECK (source_party_key ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{{0,63}}$'),
            reason             text NOT NULL CHECK (reason IN (
                                   'unverified_xref', 'xref_conflict', 'candidate_match',
                                   'possible_duplicate')),
            candidate_party_id uuid,
            current_party_id   uuid,
            -- Payload-free evidence: rule names, which attribute kinds matched, source record ids.
            evidence           jsonb NOT NULL DEFAULT '{{}}'::jsonb
                               CHECK (jsonb_typeof(evidence) = 'object'),
            status             text NOT NULL DEFAULT 'open'
                               CHECK (status IN ('open', 'approved', 'rejected', 'applied')),
            opened_at          timestamptz NOT NULL DEFAULT now(),
            decided_at         timestamptz,
            decided_by         uuid REFERENCES app_user (user_id),
            decision_note      text CHECK (length(decision_note) <= 500),
            applied_at         timestamptz,
            CHECK ((status = 'open') = (decided_at IS NULL)),
            CHECK ((status = 'open') = (decided_by IS NULL)),
            CHECK ((status = 'applied') = (applied_at IS NOT NULL)),
            UNIQUE (institution_id, case_id),
            FOREIGN KEY (institution_id, candidate_party_id)
                REFERENCES party (institution_id, party_id),
            FOREIGN KEY (institution_id, current_party_id)
                REFERENCES party (institution_id, party_id)
        );
        -- One open question per source key and reason.
        CREATE UNIQUE INDEX identity_review_case_one_open ON identity_review_case
            (institution_id, id_source_system, source_party_key, reason) WHERE status = 'open';

        CREATE TABLE identity_case_record (
            institution_id   uuid NOT NULL REFERENCES institution (institution_id),
            case_id          bigint NOT NULL,
            source_record_pk bigint NOT NULL,
            PRIMARY KEY (institution_id, case_id, source_record_pk),
            FOREIGN KEY (institution_id, case_id)
                REFERENCES identity_review_case (institution_id, case_id),
            FOREIGN KEY (institution_id, source_record_pk)
                REFERENCES source_record (institution_id, source_record_pk)
        );

        ALTER TABLE party_identifier ADD COLUMN link_method text NOT NULL DEFAULT 'source_xref'
            CHECK (link_method IN ('source_xref', 'reviewed', 'matched'));
        ALTER TABLE party_identifier ADD COLUMN review_case_id bigint;
        ALTER TABLE party_identifier ADD CONSTRAINT party_identifier_case_fk
            FOREIGN KEY (institution_id, review_case_id)
            REFERENCES identity_review_case (institution_id, case_id);

        CREATE TABLE party_merge (
            merge_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id    uuid NOT NULL REFERENCES institution (institution_id),
            survivor_party_id uuid NOT NULL,
            merged_party_id   uuid NOT NULL,
            case_id           bigint NOT NULL,
            prior_status      text NOT NULL CHECK (prior_status IN ('active', 'dormant', 'closed')),
            system_from       timestamptz NOT NULL DEFAULT clock_timestamp(),
            system_to         timestamptz,
            split_by          uuid REFERENCES app_user (user_id),
            CHECK (survivor_party_id <> merged_party_id),
            CHECK (system_to IS NULL OR system_to >= system_from),
            CHECK ((system_to IS NULL) = (split_by IS NULL)),
            FOREIGN KEY (institution_id, survivor_party_id) REFERENCES party (institution_id, party_id),
            FOREIGN KEY (institution_id, merged_party_id) REFERENCES party (institution_id, party_id),
            FOREIGN KEY (institution_id, case_id)
                REFERENCES identity_review_case (institution_id, case_id)
        );
        CREATE UNIQUE INDEX party_merge_one_current ON party_merge (institution_id, merged_party_id)
            WHERE system_to IS NULL;

        CREATE TABLE match_key (
            match_key_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id   uuid NOT NULL REFERENCES institution (institution_id),
            id_source_system text NOT NULL CHECK (id_source_system IN ({_SYSTEMS_SQL})),
            subject_key      text NOT NULL CHECK (subject_key ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{{0,63}}$'),
            party_id         uuid,  -- set when the subject is a customer-master party
            key_kind         text NOT NULL CHECK (key_kind IN ('national_id', 'date_of_birth', 'mobile')),
            key_hash         bytea NOT NULL CHECK (length(key_hash) = 32),
            source_system    text NOT NULL,
            source_record_id text NOT NULL,
            source_version   integer NOT NULL,
            system_from      timestamptz NOT NULL DEFAULT clock_timestamp(),
            system_to        timestamptz,
            CHECK (system_to IS NULL OR system_to >= system_from),
            FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)
        );
        CREATE UNIQUE INDEX match_key_one_current ON match_key
            (institution_id, id_source_system, subject_key, key_kind) WHERE system_to IS NULL;
        CREATE INDEX match_key_lookup ON match_key (institution_id, key_kind, key_hash)
            WHERE system_to IS NULL;
        """
    )
    for table in NEW_TABLES:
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
    # The API records a reviewer's decision on a case (never the identity facts themselves);
    # the worker applies approved decisions to the canonical model (ADR-030).
    op.execute(
        """
        GRANT SELECT ON identity_review_case, identity_case_record, party_merge
            TO finwoven_app, finwoven_worker;
        GRANT UPDATE (status, decided_at, decided_by, decision_note) ON identity_review_case
            TO finwoven_app;
        GRANT INSERT, UPDATE (status, applied_at, candidate_party_id, current_party_id, evidence)
            ON identity_review_case TO finwoven_worker;
        GRANT INSERT ON identity_case_record TO finwoven_worker;
        GRANT INSERT, UPDATE (system_to, split_by) ON party_merge TO finwoven_worker;
        GRANT SELECT, INSERT, UPDATE (system_to) ON match_key TO finwoven_worker;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE source_record SET ingest_status = 'rejected' WHERE ingest_status = 'held';
        UPDATE party SET status = 'closed', merged_into_party_id = NULL WHERE status = 'merged';
        ALTER TABLE party_identifier DROP CONSTRAINT IF EXISTS party_identifier_case_fk;
        ALTER TABLE party_identifier DROP COLUMN IF EXISTS review_case_id;
        ALTER TABLE party_identifier DROP COLUMN IF EXISTS link_method;
        DROP TABLE IF EXISTS match_key;
        DROP TABLE IF EXISTS party_merge;
        DROP TABLE IF EXISTS identity_case_record;
        DROP TABLE IF EXISTS identity_review_case;
        ALTER TABLE party DROP CONSTRAINT IF EXISTS party_merged_consistent;
        ALTER TABLE party DROP CONSTRAINT IF EXISTS party_merged_into_fk;
        ALTER TABLE party DROP COLUMN IF EXISTS merged_into_party_id;
        ALTER TABLE party DROP CONSTRAINT party_status_check;
        ALTER TABLE party ADD CONSTRAINT party_status_check
            CHECK (status IN ('active', 'dormant', 'closed'));
        DROP INDEX IF EXISTS source_record_held_idx;
        ALTER TABLE source_record DROP CONSTRAINT source_record_ingest_status_check;
        ALTER TABLE source_record ADD CONSTRAINT source_record_ingest_status_check
            CHECK (ingest_status IN ('received', 'loaded', 'rejected', 'superseded'));
        """
    )
