"""Wealth 5C: explicit interest, instrument terms and exposures, allocation policy and scenarios
(WEALTH-03, WEALTH-04, handbook §18.6, §18.7). Behind FINWOVEN_FEATURE_WEALTH.

- interest_feedback: insert-only reactions a customer stated in a conversation, recorded by the
  RM (interested / unsure / not interested per sector, optional aspect and question). Declared
  evidence: it feeds ranking and the graph, never suitability. Views and clicks are not stored.
- instrument_terms_version: fees (bps), settlement days, liquidity class, lockup, minimum
  investment, asset class, a reference code that matches core holdings, and whether
  distribution is approved; bitemporal, loaded by the research loader from registered sources.
- instrument_exposure_version: look-through weights per sector and per issuer (bps, each set
  sums to 10000); bitemporal.
- allocation_policy: versioned ranking weights, caps, horizon limits and labelled assumptions,
  with four-eyes approval like suitability_policy.
- allocation_scenario: insert-only stored scenarios with the versions they used.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

KEY = "~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$'"
SYSTEM = """
            system_from    timestamptz NOT NULL DEFAULT clock_timestamp(),
            system_to      timestamptz,
            CHECK (system_to IS NULL OR system_to >= system_from)"""
VALID = """
            valid_from     date NOT NULL,
            valid_to       date,
            CHECK (valid_to IS NULL OR valid_to > valid_from)"""
INST = "institution_id uuid NOT NULL REFERENCES institution (institution_id)"
PARTY_FK = "FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)"
RECORD_FK = (
    "FOREIGN KEY (institution_id, record_id) REFERENCES research_record (institution_id, record_id)"
)
INSTRUMENT_FK = (
    "FOREIGN KEY (institution_id, instrument_key) "
    "REFERENCES instrument (institution_id, instrument_key)"
)

TABLES = (
    "interest_feedback",
    "instrument_terms_version",
    "instrument_exposure_version",
    "allocation_policy",
    "allocation_scenario",
)


def _no_overlap(table: str, *keys: str) -> str:
    cols = ", ".join(f"{k} WITH =" for k in ("institution_id", *keys))
    return (
        f"ALTER TABLE {table} ADD CONSTRAINT {table}_no_current_overlap EXCLUDE USING gist "
        f"({cols}, daterange(valid_from, valid_to, '[)') WITH &&) WHERE (system_to IS NULL)"
    )


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE research_record DROP CONSTRAINT research_record_record_type_check;
        ALTER TABLE research_record ADD CONSTRAINT research_record_record_type_check
            CHECK (record_type IN ('metric', 'event', 'sentiment', 'classification', 'terms',
                                   'exposure'));
        """
    )
    op.execute(
        f"""
        CREATE TABLE interest_feedback (
            feedback_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            party_id       uuid NOT NULL,
            sector_key     text NOT NULL,
            response       text NOT NULL CHECK (response IN ('interested', 'unsure',
                               'not_interested')),
            aspect         text CHECK (aspect IN ('growth_story', 'policy_support',
                               'technology', 'diversification', 'values', 'other')),
            question       text CHECK (length(question) <= 300),
            source         text NOT NULL CHECK (source IN ('rm_entry', 'simulator')),
            recorded_by    uuid REFERENCES app_user (user_id),
            recorded_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            {PARTY_FK},
            FOREIGN KEY (institution_id, sector_key) REFERENCES sector (institution_id, sector_key)
        );
        CREATE INDEX interest_feedback_party ON interest_feedback
            (institution_id, party_id, sector_key, recorded_at);

        CREATE TABLE instrument_terms_version (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            instrument_key text NOT NULL,
            reference_code text CHECK (reference_code {KEY}),
            asset_class    text NOT NULL CHECK (asset_class IN ('equity', 'debt', 'hybrid')),
            ongoing_fee_bps integer NOT NULL CHECK (ongoing_fee_bps BETWEEN 0 AND 1000),
            entry_fee_bps  integer NOT NULL CHECK (entry_fee_bps BETWEEN 0 AND 1000),
            exit_fee_bps   integer NOT NULL CHECK (exit_fee_bps BETWEEN 0 AND 1000),
            settlement_days integer NOT NULL CHECK (settlement_days BETWEEN 0 AND 3650),
            liquidity_class text NOT NULL CHECK (liquidity_class IN ('daily', 'weekly',
                               'monthly', 'locked')),
            lockup_until   date,
            min_investment_minor bigint NOT NULL CHECK (min_investment_minor >= 0),
            distribution_approved boolean NOT NULL,
            record_id      bigint NOT NULL,{VALID},{SYSTEM},
            CHECK (liquidity_class <> 'locked' OR lockup_until IS NOT NULL),
            {INSTRUMENT_FK},
            {RECORD_FK}
        );
        {_no_overlap("instrument_terms_version", "instrument_key")};

        CREATE TABLE instrument_exposure_version (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            instrument_key text NOT NULL,
            sectors        jsonb NOT NULL CHECK (jsonb_typeof(sectors) = 'object'),
            issuers        jsonb NOT NULL CHECK (jsonb_typeof(issuers) = 'object'),
            record_id      bigint NOT NULL,{VALID},{SYSTEM},
            {INSTRUMENT_FK},
            {RECORD_FK}
        );
        {_no_overlap("instrument_exposure_version", "instrument_key")};

        CREATE TABLE allocation_policy (
            policy_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            version        integer NOT NULL CHECK (version > 0),
            settings       jsonb NOT NULL CHECK (jsonb_typeof(settings) = 'object'),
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
            UNIQUE (institution_id, policy_id),
            UNIQUE (institution_id, version),
            CHECK ((status = 'draft') = (approval_basis IS NULL)),
            CHECK ((status = 'draft') = (approved_at IS NULL)),
            CHECK ((approval_basis = 'reviewer') = (approved_by IS NOT NULL)),
            CHECK (approved_by IS NULL OR created_by IS NULL OR approved_by <> created_by),
            CHECK ((status = 'retired') = (retired_at IS NOT NULL))
        );
        CREATE UNIQUE INDEX allocation_policy_one_approved ON allocation_policy (institution_id)
            WHERE status = 'approved';

        CREATE TABLE allocation_scenario (
            scenario_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            party_id       uuid NOT NULL,
            goal_key       text NOT NULL,
            valid_at       date NOT NULL,
            known_at       timestamptz NOT NULL,
            policy_id      bigint,
            amount_minor   bigint NOT NULL CHECK (amount_minor >= 0),
            currency       text NOT NULL REFERENCES currency (code),
            status         text NOT NULL CHECK (status IN ('feasible', 'infeasible',
                               'review_required')),
            inputs         jsonb NOT NULL CHECK (jsonb_typeof(inputs) = 'object'),
            result         jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object'),
            computed_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            computed_by    uuid REFERENCES app_user (user_id),
            {PARTY_FK},
            FOREIGN KEY (institution_id, policy_id)
                REFERENCES allocation_policy (institution_id, policy_id)
        );
        CREATE INDEX allocation_scenario_party ON allocation_scenario
            (institution_id, party_id, computed_at);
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
        GRANT INSERT ON instrument_terms_version, instrument_exposure_version TO finwoven_worker;
        GRANT UPDATE (system_to) ON instrument_terms_version, instrument_exposure_version
            TO finwoven_worker;
        GRANT INSERT ON interest_feedback, allocation_policy, allocation_scenario TO finwoven_app;
        GRANT UPDATE (status, approval_basis, approved_at, approved_by, approval_note,
                      retired_at) ON allocation_policy TO finwoven_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS " + ", ".join(reversed(TABLES)))
    op.execute(
        """
        DELETE FROM research_record WHERE record_type IN ('terms', 'exposure');
        ALTER TABLE research_record DROP CONSTRAINT research_record_record_type_check;
        ALTER TABLE research_record ADD CONSTRAINT research_record_record_type_check
            CHECK (record_type IN ('metric', 'event', 'sentiment', 'classification'));
        """
    )
