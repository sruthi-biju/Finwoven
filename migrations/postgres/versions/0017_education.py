"""Wealth 5D: neutral education, pre/post knowledge checks, documented choices and opt-out
(WEALTH-05, handbook §18.7 steps 2-5, §18.8). Behind FINWOVEN_FEATURE_WEALTH.

- education_content: neutral topic cards (what it is, why it matters, upside, downside,
  uncertainty), versioned, with four-eyes approval like the policies; seed v1 is
  seed_illustrative.
- knowledge_form: equivalent illustrative literacy forms (A and B), one question per topic; the
  answer key stays in the database and is never returned by the API.
- knowledge_attempt: insert-only pre or post check with answered / correct / total, scored by
  the server. Missing answers are not scored as wrong.
- education_session: which approved content versions an RM covered with the customer.
- wealth_choice: the customer's documented voluntary choice; no action counts.
- education_preference: opt-out / opt-in rows, newest wins.
- sim_truth.education_truth: simulator ground truth (migrator only).

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

INST = "institution_id uuid NOT NULL REFERENCES institution (institution_id)"
PARTY_FK = "FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)"
TOPICS = "'inflation', 'compounding', 'diversification', 'volatility', 'liquidity', 'fees', 'loss'"
SOURCE = "source text NOT NULL CHECK (source IN ('rm_entry', 'simulator'))"

TABLES = (
    "education_content",
    "knowledge_form",
    "knowledge_attempt",
    "education_session",
    "wealth_choice",
    "education_preference",
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE education_content (
            content_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            topic          text NOT NULL CHECK (topic IN ({TOPICS})),
            version        integer NOT NULL CHECK (version > 0),
            language       text NOT NULL DEFAULT 'en' CHECK (language ~ '^[a-z]{{2}}$'),
            title          text NOT NULL CHECK (length(title) BETWEEN 1 AND 120),
            body           jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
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
            UNIQUE (institution_id, content_id),
            UNIQUE (institution_id, topic, language, version),
            CHECK ((status = 'draft') = (approval_basis IS NULL)),
            CHECK ((status = 'draft') = (approved_at IS NULL)),
            CHECK ((approval_basis = 'reviewer') = (approved_by IS NOT NULL)),
            CHECK (approved_by IS NULL OR created_by IS NULL OR approved_by <> created_by),
            CHECK ((status = 'retired') = (retired_at IS NOT NULL))
        );
        CREATE UNIQUE INDEX education_content_one_approved ON education_content
            (institution_id, topic, language) WHERE status = 'approved';

        CREATE TABLE knowledge_form (
            form_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            version        integer NOT NULL CHECK (version > 0),
            variant        text NOT NULL CHECK (variant IN ('A', 'B')),
            status         text NOT NULL CHECK (status IN ('illustrative', 'approved',
                               'retired')),
            definition     jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object'),
            created_at     timestamptz NOT NULL DEFAULT now(),
            UNIQUE (institution_id, form_id),
            UNIQUE (institution_id, version, variant)
        );

        CREATE TABLE knowledge_attempt (
            attempt_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            party_id       uuid NOT NULL,
            form_id        bigint NOT NULL,
            phase          text NOT NULL CHECK (phase IN ('pre', 'post')),
            answers        jsonb NOT NULL CHECK (jsonb_typeof(answers) = 'object'),
            total          integer NOT NULL CHECK (total > 0),
            answered       integer NOT NULL CHECK (answered BETWEEN 0 AND total),
            correct        integer NOT NULL CHECK (correct BETWEEN 0 AND answered),
            {SOURCE},
            recorded_by    uuid REFERENCES app_user (user_id),
            recorded_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            {PARTY_FK},
            FOREIGN KEY (institution_id, form_id) REFERENCES knowledge_form (institution_id, form_id)
        );
        CREATE INDEX knowledge_attempt_party ON knowledge_attempt
            (institution_id, party_id, recorded_at);

        CREATE TABLE education_session (
            session_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            party_id       uuid NOT NULL,
            content_ids    bigint[] NOT NULL CHECK (cardinality(content_ids) BETWEEN 1 AND 7),
            note           text CHECK (length(note) <= 300),
            {SOURCE},
            recorded_by    uuid REFERENCES app_user (user_id),
            recorded_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            {PARTY_FK}
        );
        CREATE INDEX education_session_party ON education_session
            (institution_id, party_id, recorded_at);

        CREATE TABLE wealth_choice (
            choice_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            party_id       uuid NOT NULL,
            goal_key       text,
            choice         text NOT NULL CHECK (choice IN ('no_action', 'keep_saving', 'defer',
                               'decline', 'discuss_with_adviser')),
            voluntary_confirmed boolean NOT NULL,
            note           text CHECK (length(note) <= 300),
            {SOURCE},
            recorded_by    uuid REFERENCES app_user (user_id),
            recorded_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            {PARTY_FK}
        );
        CREATE INDEX wealth_choice_party ON wealth_choice (institution_id, party_id, recorded_at);

        CREATE TABLE education_preference (
            preference_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            party_id       uuid NOT NULL,
            status         text NOT NULL CHECK (status IN ('opted_out', 'opted_in')),
            {SOURCE},
            recorded_by    uuid REFERENCES app_user (user_id),
            recorded_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            {PARTY_FK}
        );
        CREATE INDEX education_preference_party ON education_preference
            (institution_id, party_id, recorded_at);

        CREATE TABLE sim_truth.education_truth (
            institution_id uuid NOT NULL REFERENCES public.institution (institution_id),
            party_id       uuid NOT NULL,
            seed           bigint NOT NULL,
            pre_correct    integer,
            post_correct   integer,
            defects        text[] NOT NULL DEFAULT '{{}}',
            choice         text,
            PRIMARY KEY (institution_id, party_id)
        );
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
        GRANT INSERT ON education_content, knowledge_attempt, education_session, wealth_choice,
            education_preference TO finwoven_app;
        GRANT UPDATE (status, approval_basis, approved_at, approved_by, approval_note,
                      retired_at) ON education_content TO finwoven_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sim_truth.education_truth")
    op.execute("DROP TABLE IF EXISTS " + ", ".join(reversed(TABLES)))
