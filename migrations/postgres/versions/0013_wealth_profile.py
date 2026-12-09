"""Wealth 5A: investor profile, goals, questionnaire, suitability policy and results
(Phase 5A, WEALTH-01, handbook §18.3-18.4, §18.9). Behind FINWOVEN_FEATURE_WEALTH.

- wealth_consent: purpose-specific consent for the wealth fact-find, versioned (one current per
  party). Withdrawn or expired consent blocks every readiness gate.
- investor_fact: declared or verified financial facts (essential expenses, emergency reserve, debt
  service, investable surplus, dependants, external holdings known or not, legal-age
  eligibility). Bitemporal; one current version per party and fact type at any valid time.
- investor_goal: goal versions with target amount, currency and date; the horizon band is derived
  at evaluation time from the date, never from age.
- questionnaire_version / questionnaire_response: versioned questionnaire (illustrative until a
  validated version is approved) and a party's answers, one current response per party.
- suitability_policy: versioned thresholds with four-eyes approval by compliance (as rule_set);
  seed v1 is "seed_illustrative" (uncalibrated, approved by nobody).
- suitability_result: insert-only snapshots of each evaluation with its cutoff and input versions.
- sim_truth.wealth_truth: the simulator's ground truth for each synthetic fact-find (what it
  observed in core data and which defects it injected); readable by finwoven_migrator only.
- wealth_request: idempotency keys of wealth writes (per user), so a retried request returns the
  first answer instead of writing a second version.

These facts are entered by people through the API (or loaded by the simulator), so unlike the
ingested core facts the app role may insert versions and close the current one (system_to only).
No gender, age, education, occupation or social data is stored here.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

KEY = "~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$'"
SYSTEM = """
            system_from    timestamptz NOT NULL DEFAULT clock_timestamp(),
            system_to      timestamptz,
            CHECK (system_to IS NULL OR system_to >= system_from)"""
VALID = """
            valid_from     date NOT NULL,
            valid_to       date,
            CHECK (valid_to IS NULL OR valid_to > valid_from)"""
ENTRY = """
            source         text NOT NULL CHECK (source IN ('rm_entry', 'simulator')),
            recorded_by    uuid REFERENCES app_user (user_id),
            note           text CHECK (length(note) <= 500)"""
PARTY_FK = "FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)"

TABLES = (
    "wealth_consent",
    "investor_fact",
    "investor_goal",
    "questionnaire_version",
    "questionnaire_response",
    "suitability_policy",
    "suitability_result",
    "wealth_request",
)
VERSIONED = ("wealth_consent", "investor_fact", "investor_goal", "questionnaire_response")


def _no_overlap(table: str, *keys: str) -> str:
    cols = ", ".join(f"{k} WITH =" for k in ("institution_id", *keys))
    return (
        f"ALTER TABLE {table} ADD CONSTRAINT {table}_no_current_overlap EXCLUDE USING gist "
        f"({cols}, daterange(valid_from, valid_to, '[)') WITH &&) WHERE (system_to IS NULL)"
    )


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE wealth_consent (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            party_id       uuid NOT NULL,
            purpose        text NOT NULL CHECK (purpose IN ('wealth_fact_find')),
            status         text NOT NULL CHECK (status IN ('granted', 'withdrawn')),
            expires_on     date,{VALID},{SYSTEM},{ENTRY},
            {PARTY_FK}
        );
        {_no_overlap("wealth_consent", "party_id", "purpose")};

        CREATE TABLE investor_fact (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            party_id       uuid NOT NULL,
            fact_type      text NOT NULL CHECK (fact_type IN (
                               'essential_expenses_monthly', 'emergency_reserve',
                               'debt_service_monthly', 'investable_surplus',
                               'net_income_monthly', 'dependants', 'external_holdings_known',
                               'legal_age_verified')),
            amount_minor   bigint CHECK (amount_minor >= 0),
            currency       text REFERENCES currency (code),
            count_value    integer CHECK (count_value BETWEEN 0 AND 50),
            flag_value     boolean,
            verification_status text NOT NULL
                CHECK (verification_status IN ('declared', 'verified', 'disputed')),{VALID},{SYSTEM},{ENTRY},
            CHECK ((amount_minor IS NULL) = (currency IS NULL)),
            CHECK (
                (fact_type IN ('dependants') AND count_value IS NOT NULL
                    AND amount_minor IS NULL AND flag_value IS NULL)
                OR (fact_type IN ('external_holdings_known', 'legal_age_verified')
                    AND flag_value IS NOT NULL AND amount_minor IS NULL AND count_value IS NULL)
                OR (fact_type NOT IN ('dependants', 'external_holdings_known',
                                      'legal_age_verified')
                    AND amount_minor IS NOT NULL AND count_value IS NULL AND flag_value IS NULL)
            ),
            {PARTY_FK}
        );
        {_no_overlap("investor_fact", "party_id", "fact_type")};
        CREATE INDEX investor_fact_party ON investor_fact (institution_id, party_id);

        CREATE TABLE investor_goal (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            goal_key       text NOT NULL CHECK (goal_key {KEY}),
            party_id       uuid NOT NULL,
            kind           text NOT NULL CHECK (kind IN ('emergency_fund', 'home', 'education',
                               'retirement', 'wealth_creation', 'major_purchase', 'other')),
            label          text NOT NULL CHECK (length(label) BETWEEN 1 AND 120),
            target_amount_minor bigint NOT NULL CHECK (target_amount_minor > 0),
            currency       text NOT NULL REFERENCES currency (code),
            target_date    date NOT NULL,
            priority       smallint NOT NULL CHECK (priority BETWEEN 1 AND 5),
            status         text NOT NULL CHECK (status IN ('active', 'achieved', 'abandoned')),{VALID},{SYSTEM},{ENTRY},
            {PARTY_FK}
        );
        {_no_overlap("investor_goal", "goal_key")};
        CREATE INDEX investor_goal_party ON investor_goal (institution_id, party_id);

        CREATE TABLE questionnaire_version (
            questionnaire_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id   uuid NOT NULL REFERENCES institution (institution_id),
            version          integer NOT NULL CHECK (version > 0),
            status           text NOT NULL CHECK (status IN ('illustrative', 'approved',
                                                             'retired')),
            definition       jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object'),
            created_at       timestamptz NOT NULL DEFAULT now(),
            UNIQUE (institution_id, questionnaire_id),
            UNIQUE (institution_id, version)
        );

        CREATE TABLE questionnaire_response (
            version_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id   uuid NOT NULL REFERENCES institution (institution_id),
            party_id         uuid NOT NULL,
            questionnaire_id bigint NOT NULL,
            answers          jsonb NOT NULL CHECK (jsonb_typeof(answers) = 'object'),
            customer_confirmed boolean NOT NULL,
            review_due       date NOT NULL,{VALID},{SYSTEM},{ENTRY},
            {PARTY_FK},
            FOREIGN KEY (institution_id, questionnaire_id)
                REFERENCES questionnaire_version (institution_id, questionnaire_id)
        );
        {_no_overlap("questionnaire_response", "party_id")};

        CREATE TABLE suitability_policy (
            policy_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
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
            UNIQUE (institution_id, policy_id),
            UNIQUE (institution_id, version),
            CHECK ((status = 'draft') = (approval_basis IS NULL)),
            CHECK ((status = 'draft') = (approved_at IS NULL)),
            CHECK ((approval_basis = 'reviewer') = (approved_by IS NOT NULL)),
            CHECK (approved_by IS NULL OR created_by IS NULL OR approved_by <> created_by),
            CHECK ((status = 'retired') = (retired_at IS NOT NULL))
        );
        CREATE UNIQUE INDEX suitability_policy_one_approved ON suitability_policy (institution_id)
            WHERE status = 'approved';

        CREATE TABLE suitability_result (
            result_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            party_id       uuid NOT NULL,
            valid_at       date NOT NULL,
            known_at       timestamptz NOT NULL,
            policy_id      bigint,
            inputs         jsonb NOT NULL,
            result         jsonb NOT NULL,
            computed_at    timestamptz NOT NULL DEFAULT now(),
            computed_by    uuid REFERENCES app_user (user_id),
            {PARTY_FK},
            FOREIGN KEY (institution_id, policy_id)
                REFERENCES suitability_policy (institution_id, policy_id)
        );
        CREATE INDEX suitability_result_party ON suitability_result
            (institution_id, party_id, computed_at);

        CREATE TABLE wealth_request (
            institution_id  uuid NOT NULL REFERENCES institution (institution_id),
            user_id         uuid NOT NULL REFERENCES app_user (user_id),
            idempotency_key text NOT NULL CHECK (idempotency_key ~ '^[A-Za-z0-9._:-]{{8,100}}$'),
            request_hash    text NOT NULL CHECK (length(request_hash) = 64),
            response        jsonb NOT NULL,
            created_at      timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (institution_id, user_id, idempotency_key)
        );

        CREATE TABLE sim_truth.wealth_truth (
            institution_id uuid NOT NULL REFERENCES public.institution (institution_id),
            party_id       uuid NOT NULL,
            seed           bigint NOT NULL,
            as_of          date NOT NULL,
            defects        text[] NOT NULL DEFAULT '{{}}',
            observed       jsonb NOT NULL,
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
    versioned = ", ".join(VERSIONED)
    op.execute(
        f"""
        GRANT SELECT ON {", ".join(TABLES)} TO finwoven_app, finwoven_worker;
        GRANT INSERT ON {versioned}, suitability_policy, suitability_result, wealth_request
            TO finwoven_app;
        GRANT DELETE ON wealth_request TO finwoven_worker;
        GRANT UPDATE (system_to) ON {versioned} TO finwoven_app;
        GRANT UPDATE (status, approval_basis, approved_at, approved_by, approval_note,
                      retired_at) ON suitability_policy TO finwoven_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sim_truth.wealth_truth")
    op.execute("DROP TABLE IF EXISTS " + ", ".join(reversed(TABLES)))
