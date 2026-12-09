"""Marketing consent (Phase 3, owner decision D1 2026-12-09: synthetic consent feed in CRM).

marketing_consent is bitemporal like other canonical facts: one current version per party and
channel at any valid date (EXCLUDE on overlapping valid ranges), corrections keep history.
`channel = 'all'` with status `withdrawn` is a do-not-contact request. Absence of a row means
unknown; the intelligence engines treat unknown as "not permitted", never as consent.
Same RLS and grants as the other canonical tables (ADR-017, ADR-030).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0008"
down_revision = "0007"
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
_KEY_CHECK = "~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$'"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE marketing_consent (
            version_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id   uuid NOT NULL REFERENCES institution (institution_id),
            consent_key      text NOT NULL CHECK (consent_key {_KEY_CHECK}),
            party_id         uuid NOT NULL,
            channel          text NOT NULL CHECK (channel IN ('email', 'phone', 'sms', 'app', 'all')),
            purpose          text NOT NULL CHECK (purpose IN ('product_marketing')),
            status           text NOT NULL CHECK (status IN ('granted', 'withdrawn')),
            valid_from       date NOT NULL,
            valid_to         date,
            system_from      timestamptz NOT NULL DEFAULT clock_timestamp(),
            system_to        timestamptz,
            source_system    text NOT NULL CHECK (source_system IN ({_SYSTEMS_SQL})),
            source_record_id text NOT NULL CHECK (source_record_id {_KEY_CHECK}),
            source_version   integer NOT NULL CHECK (source_version >= 1),
            ingested_at      timestamptz NOT NULL DEFAULT now(),
            CHECK (valid_to IS NULL OR valid_to > valid_from),
            CHECK (system_to IS NULL OR system_to >= system_from),
            FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)
        );
        ALTER TABLE marketing_consent ADD CONSTRAINT marketing_consent_no_current_overlap
            EXCLUDE USING gist (institution_id WITH =, party_id WITH =, channel WITH =,
                                daterange(valid_from, valid_to, '[)') WITH &&)
            WHERE (system_to IS NULL);
        CREATE INDEX marketing_consent_party_idx ON marketing_consent (institution_id, party_id);

        ALTER TABLE marketing_consent ENABLE ROW LEVEL SECURITY;
        ALTER TABLE marketing_consent FORCE ROW LEVEL SECURITY;
        CREATE POLICY marketing_consent_migrator ON marketing_consent TO finwoven_migrator
            USING (true) WITH CHECK (true);
        CREATE POLICY marketing_consent_tenant ON marketing_consent
            TO finwoven_app, finwoven_worker
            USING (institution_id = finwoven_current_institution())
            WITH CHECK (institution_id = finwoven_current_institution());
        GRANT SELECT ON marketing_consent TO finwoven_app, finwoven_worker;
        GRANT INSERT, UPDATE ON marketing_consent TO finwoven_worker;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS marketing_consent")
