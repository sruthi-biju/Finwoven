"""Wealth tracking layer (owner guide 2026-12-10; proposed WEALTH-08..12, ADR-074..078).
Behind FINWOVEN_FEATURE_WEALTH.

- research_source gains kind 'owner_reference' (owner-provided reference data, never verified as
  licensed) and freshness_days (how old a price from this source may be for decisions).
- research_record gains record type 'price'; price_observation holds dated closing prices and
  fund values (minor units + currency), one current row per instrument and date; a correction
  closes the old row's system interval.
- broker_coverage: an authorised provider account linked to a customer, with ownership share
  (joint accounts), the authorisation interval and the date through which data is complete.
- broker_record: every broker delivery (accepted, duplicate, rejected, quarantined) with reason.
- broker_trade, broker_income, broker_statement: versioned provider facts (a correction is a new
  source version that closes the previous row's system interval; nothing is edited or deleted).
- customer_price_target: a price level the customer stated in a conversation (declared, never a
  signal). Status only moves active -> withdrawn.
- wealth_review_case + wealth_review_event: one RM case per material issue, deduplicated by an
  evidence key; outcomes and feedback like the action queue (ADR-077).
- wealth_monthly_review: insert-only monthly summaries with the inputs they used.
- erase_wealth_data is recreated so an approved erasure also removes targets, cases and monthly
  reviews (customer's optional wealth data, ADR-069).

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-10
"""

from __future__ import annotations

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

KEY = "~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$'"
INST = "institution_id uuid NOT NULL REFERENCES institution (institution_id)"
PARTY_FK = "FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)"
INSTRUMENT_FK = (
    "FOREIGN KEY (institution_id, instrument_key) "
    "REFERENCES instrument (institution_id, instrument_key)"
)
SYSTEM = """
            system_from    timestamptz NOT NULL DEFAULT clock_timestamp(),
            system_to      timestamptz,
            CHECK (system_to IS NULL OR system_to >= system_from)"""
BROKER_FK = (
    "FOREIGN KEY (institution_id, record_id) REFERENCES broker_record (institution_id, record_id)"
)

LOADED = ("price_observation", "broker_record", "broker_trade", "broker_income", "broker_statement")
APP_TABLES = (
    "broker_coverage",
    "customer_price_target",
    "wealth_review_case",
    "wealth_review_event",
    "wealth_monthly_review",
)
TABLES = LOADED + APP_TABLES

# 0019's list plus the new optional wealth data; events before their cases.
ERASE_ORDER = (
    "wealth_review_event",
    "wealth_review_case",
    "wealth_monthly_review",
    "customer_price_target",
    "plan_outcome",
    "plan_review",
    "wealth_plan",
    "allocation_scenario",
    "suitability_result",
    "knowledge_attempt",
    "education_session",
    "education_preference",
    "wealth_choice",
    "interest_feedback",
    "questionnaire_response",
    "investor_goal",
    "investor_fact",
    "wealth_consent",
)
BY_PLAN = {"plan_outcome", "plan_review"}
BY_CASE = {"wealth_review_event"}


def _delete(table: str) -> str:
    if table in BY_PLAN:
        where = (
            "institution_id = v_inst AND plan_id IN (SELECT plan_id FROM public.wealth_plan"
            " WHERE institution_id = v_inst AND party_id = v_party)"
        )
    elif table in BY_CASE:
        where = (
            "institution_id = v_inst AND case_id IN (SELECT case_id FROM"
            " public.wealth_review_case WHERE institution_id = v_inst AND party_id = v_party)"
        )
    else:
        where = "institution_id = v_inst AND party_id = v_party"
    return (
        f"DELETE FROM public.{table} WHERE {where};\n"  # noqa: S608 - fixed table names
        "    GET DIAGNOSTICS v_n = ROW_COUNT;\n"
        f"    v_counts := v_counts || jsonb_build_object('{table}', v_n);"
    )


def _erase_function(order: tuple[str, ...]) -> str:
    deletes = "\n    ".join(_delete(t) for t in order)
    return f"""
        CREATE OR REPLACE FUNCTION erase_wealth_data(p_request bigint, p_decider uuid,
                                                     p_note text)
            RETURNS jsonb
            LANGUAGE plpgsql VOLATILE SECURITY DEFINER
            SET search_path = pg_catalog, public, pg_temp
        AS $fn$
        DECLARE
            v_inst uuid := public.finwoven_current_institution();
            v_party uuid;
            v_requester uuid;
            v_n bigint;
            v_counts jsonb := '{{}}'::jsonb;
        BEGIN
            IF v_inst IS NULL THEN
                RAISE EXCEPTION 'no institution in this transaction' USING ERRCODE = '42501';
            END IF;
            SELECT party_id, requested_by INTO v_party, v_requester
                FROM public.erasure_request
                WHERE institution_id = v_inst AND request_id = p_request AND status = 'requested'
                FOR UPDATE;
            IF v_party IS NULL THEN
                RAISE EXCEPTION 'no open erasure request %', p_request USING ERRCODE = 'P0002';
            END IF;
            IF p_decider = v_requester OR NOT EXISTS (
                SELECT 1 FROM public.app_user WHERE user_id = p_decider
                    AND institution_id = v_inst AND role = 'compliance' AND is_active
            ) THEN
                RAISE EXCEPTION 'decider must be another compliance user' USING ERRCODE = '42501';
            END IF;
            {deletes}
            UPDATE public.erasure_request SET status = 'executed', decided_by = p_decider,
                decided_at = clock_timestamp(), decision_note = p_note, erased = v_counts
                WHERE institution_id = v_inst AND request_id = p_request;
            RETURN v_counts;
        END
        $fn$;
        REVOKE ALL ON FUNCTION erase_wealth_data(bigint, uuid, text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION erase_wealth_data(bigint, uuid, text) TO finwoven_app;
        """  # noqa: S608 - statements built from a fixed tuple


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE research_source DROP CONSTRAINT research_source_kind_check;
        ALTER TABLE research_source ADD CONSTRAINT research_source_kind_check
            CHECK (kind IN ('regulator', 'statistics_agency', 'exchange_filing',
                            'licensed_data', 'news', 'sentiment_aggregate', 'owner_reference'));
        ALTER TABLE research_source ADD COLUMN freshness_days integer
            CHECK (freshness_days BETWEEN 0 AND 3650);
        ALTER TABLE research_record DROP CONSTRAINT research_record_record_type_check;
        ALTER TABLE research_record ADD CONSTRAINT research_record_record_type_check
            CHECK (record_type IN ('metric', 'event', 'sentiment', 'classification', 'terms',
                                   'exposure', 'price'));
        """
    )
    op.execute(
        f"""
        CREATE TABLE price_observation (
            observation_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            instrument_key text NOT NULL,
            price_date     date NOT NULL,
            kind           text NOT NULL CHECK (kind IN ('close', 'nav')),
            price_minor    bigint NOT NULL CHECK (price_minor > 0),
            currency       text NOT NULL REFERENCES currency (code),
            source_key     text NOT NULL,
            record_id      bigint NOT NULL,
            published_at   timestamptz NOT NULL,{SYSTEM},
            CHECK (published_at::date >= price_date),
            {INSTRUMENT_FK},
            FOREIGN KEY (institution_id, record_id)
                REFERENCES research_record (institution_id, record_id)
        );
        CREATE UNIQUE INDEX price_observation_one_current ON price_observation
            (institution_id, instrument_key, price_date) WHERE system_to IS NULL;

        CREATE TABLE broker_coverage (
            coverage_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            party_id       uuid NOT NULL,
            provider_key   text NOT NULL CHECK (provider_key {KEY}),
            account_ref    text NOT NULL CHECK (account_ref {KEY}),
            ownership_bps  integer NOT NULL DEFAULT 10000
                           CHECK (ownership_bps BETWEEN 1 AND 10000),
            authorised_from date NOT NULL,
            authorised_to  date,
            complete_through date,
            synthetic      boolean NOT NULL,
            recorded_by    uuid REFERENCES app_user (user_id),
            recorded_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            ended_by       uuid REFERENCES app_user (user_id),
            ended_note     text CHECK (length(ended_note) <= 300),
            CHECK (authorised_to IS NULL OR authorised_to > authorised_from),
            CHECK (complete_through IS NULL OR complete_through >= authorised_from),
            UNIQUE (institution_id, coverage_id),
            UNIQUE (institution_id, provider_key, account_ref, party_id),
            {PARTY_FK}
        );
        CREATE INDEX broker_coverage_party ON broker_coverage (institution_id, party_id);

        CREATE TABLE broker_record (
            record_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            provider_key   text NOT NULL,
            source_record_id text NOT NULL CHECK (source_record_id {KEY}),
            source_version integer NOT NULL CHECK (source_version >= 1),
            record_type    text NOT NULL CHECK (record_type IN ('trade', 'income', 'statement')),
            content_hash   text NOT NULL CHECK (length(content_hash) = 64),
            payload        jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
            outcome        text NOT NULL CHECK (outcome IN ('accepted', 'duplicate', 'rejected',
                                                            'quarantined')),
            reason         text CHECK (length(reason) <= 300),
            ingested_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            CHECK ((outcome = 'accepted') = (reason IS NULL)),
            UNIQUE (institution_id, record_id)
        );
        CREATE UNIQUE INDEX broker_record_delivery ON broker_record
            (institution_id, provider_key, source_record_id, source_version)
            WHERE outcome = 'accepted';

        CREATE TABLE broker_trade (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            provider_key   text NOT NULL,
            account_ref    text NOT NULL,
            trade_key      text NOT NULL CHECK (trade_key {KEY}),
            instrument_key text NOT NULL,
            side           text NOT NULL CHECK (side IN ('buy', 'sell', 'transfer_in',
                               'transfer_out', 'corporate_action')),
            trade_date     date NOT NULL,
            quantity       numeric(24, 8) NOT NULL CHECK (quantity > 0),
            price_minor    bigint NOT NULL CHECK (price_minor >= 0),
            fees_minor     bigint NOT NULL CHECK (fees_minor >= 0),
            tax_minor      bigint NOT NULL CHECK (tax_minor >= 0),
            net_minor      bigint NOT NULL CHECK (net_minor >= 0),
            currency       text NOT NULL REFERENCES currency (code),
            status         text NOT NULL CHECK (status IN ('booked', 'cancelled')),
            record_id      bigint NOT NULL,{SYSTEM},
            {INSTRUMENT_FK},
            {BROKER_FK}
        );
        CREATE UNIQUE INDEX broker_trade_one_current ON broker_trade
            (institution_id, provider_key, trade_key) WHERE system_to IS NULL;
        CREATE INDEX broker_trade_account ON broker_trade
            (institution_id, provider_key, account_ref) WHERE system_to IS NULL;

        CREATE TABLE broker_income (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            provider_key   text NOT NULL,
            account_ref    text NOT NULL,
            income_key     text NOT NULL CHECK (income_key {KEY}),
            instrument_key text NOT NULL,
            kind           text NOT NULL CHECK (kind IN ('dividend', 'interest')),
            pay_date       date NOT NULL,
            gross_minor    bigint NOT NULL CHECK (gross_minor >= 0),
            tax_minor      bigint NOT NULL CHECK (tax_minor >= 0),
            net_minor      bigint NOT NULL CHECK (net_minor >= 0),
            currency       text NOT NULL REFERENCES currency (code),
            status         text NOT NULL CHECK (status IN ('paid', 'reversed')),
            record_id      bigint NOT NULL,{SYSTEM},
            CHECK (net_minor = gross_minor - tax_minor),
            {INSTRUMENT_FK},
            {BROKER_FK}
        );
        CREATE UNIQUE INDEX broker_income_one_current ON broker_income
            (institution_id, provider_key, income_key) WHERE system_to IS NULL;

        CREATE TABLE broker_statement (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            provider_key   text NOT NULL,
            account_ref    text NOT NULL,
            instrument_key text NOT NULL,
            as_of          date NOT NULL,
            quantity       numeric(24, 8) NOT NULL CHECK (quantity >= 0),
            record_id      bigint NOT NULL,{SYSTEM},
            {INSTRUMENT_FK},
            {BROKER_FK}
        );
        CREATE UNIQUE INDEX broker_statement_one_current ON broker_statement
            (institution_id, provider_key, account_ref, instrument_key, as_of)
            WHERE system_to IS NULL;

        CREATE TABLE customer_price_target (
            target_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            party_id       uuid NOT NULL,
            instrument_key text NOT NULL,
            direction      text NOT NULL CHECK (direction IN ('above', 'below')),
            target_minor   bigint NOT NULL CHECK (target_minor > 0),
            currency       text NOT NULL REFERENCES currency (code),
            stated_on      date NOT NULL,
            note           text CHECK (length(note) <= 300),
            status         text NOT NULL DEFAULT 'active' CHECK (status IN ('active',
                                                                            'withdrawn')),
            recorded_by    uuid NOT NULL REFERENCES app_user (user_id),
            recorded_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            withdrawn_at   timestamptz,
            CHECK ((status = 'withdrawn') = (withdrawn_at IS NOT NULL)),
            {PARTY_FK},
            {INSTRUMENT_FK}
        );
        CREATE UNIQUE INDEX customer_price_target_one_active ON customer_price_target
            (institution_id, party_id, instrument_key, direction) WHERE status = 'active';

        CREATE TABLE wealth_review_case (
            case_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            party_id       uuid NOT NULL,
            kind           text NOT NULL CHECK (kind IN ('target_review', 'position_discrepancy',
                               'research_exposure', 'research_education', 'coverage_ended',
                               'evidence_expired')),
            dedup_key      text NOT NULL CHECK (dedup_key {KEY}),
            evidence_hash  text NOT NULL CHECK (evidence_hash ~ '^[0-9a-f]{{64}}$'),
            title          text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
            question       text NOT NULL CHECK (length(question) BETWEEN 1 AND 300),
            evidence       jsonb NOT NULL CHECK (jsonb_typeof(evidence) = 'object'),
            status         text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'deferred',
                               'resolved', 'dismissed', 'no_action', 'withdrawn')),
            opened_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
            deferred_until date,
            closed_at      timestamptz,
            closed_by      uuid REFERENCES app_user (user_id),
            outcome_note   text CHECK (length(outcome_note) <= 500),
            feedback       text CHECK (feedback IN ('useful', 'not_useful')),
            feedback_reason text CHECK (feedback_reason IN ('accurate', 'already_known',
                               'wrong_data', 'not_relevant', 'bad_timing', 'other')),
            CHECK ((status IN ('resolved', 'dismissed', 'no_action', 'withdrawn'))
                   = (closed_at IS NOT NULL)),
            CHECK ((status = 'deferred') = (deferred_until IS NOT NULL)),
            UNIQUE (institution_id, case_id),
            {PARTY_FK}
        );
        CREATE UNIQUE INDEX wealth_review_case_one_open ON wealth_review_case
            (institution_id, party_id, dedup_key) WHERE status IN ('open', 'deferred');
        CREATE INDEX wealth_review_case_queue ON wealth_review_case
            (institution_id, status, opened_at);

        CREATE TABLE wealth_review_event (
            event_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            case_id        bigint NOT NULL,
            event          text NOT NULL CHECK (event IN ('opened', 'reopened', 'deferred',
                               'resolved', 'dismissed', 'no_action', 'withdrawn', 'feedback')),
            actor_id       uuid REFERENCES app_user (user_id),
            occurred_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            details        jsonb NOT NULL DEFAULT '{{}}'::jsonb,
            FOREIGN KEY (institution_id, case_id)
                REFERENCES wealth_review_case (institution_id, case_id)
        );
        CREATE INDEX wealth_review_event_case ON wealth_review_event (institution_id, case_id);

        CREATE TABLE wealth_monthly_review (
            review_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            party_id       uuid NOT NULL,
            month_start    date NOT NULL CHECK (extract(day FROM month_start) = 1),
            currency       text NOT NULL REFERENCES currency (code),
            summary        jsonb NOT NULL CHECK (jsonb_typeof(summary) = 'object'),
            inputs_hash    text NOT NULL CHECK (inputs_hash ~ '^[0-9a-f]{{64}}$'),
            partial        boolean NOT NULL,
            computed_by    uuid REFERENCES app_user (user_id),
            computed_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            {PARTY_FK}
        );
        CREATE INDEX wealth_monthly_review_party ON wealth_monthly_review
            (institution_id, party_id, month_start, computed_at);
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
    versioned = "price_observation, broker_trade, broker_income, broker_statement"
    op.execute(
        f"""
        GRANT SELECT ON {", ".join(TABLES)} TO finwoven_app, finwoven_worker;
        GRANT INSERT ON {", ".join(LOADED)} TO finwoven_worker;
        GRANT UPDATE (system_to) ON {versioned} TO finwoven_worker;
        GRANT UPDATE (freshness_days) ON research_source TO finwoven_worker;
        GRANT INSERT ON broker_coverage, customer_price_target, wealth_monthly_review
            TO finwoven_app, finwoven_worker;
        GRANT UPDATE (authorised_to, complete_through, ended_by, ended_note)
            ON broker_coverage TO finwoven_app, finwoven_worker;
        GRANT UPDATE (status, withdrawn_at) ON customer_price_target TO finwoven_app;
        GRANT INSERT ON wealth_review_case, wealth_review_event TO finwoven_app, finwoven_worker;
        GRANT UPDATE (status, deferred_until, closed_at, closed_by, outcome_note, feedback,
                      feedback_reason, evidence, evidence_hash, title, question)
            ON wealth_review_case TO finwoven_app, finwoven_worker;
        """
    )
    op.execute(_erase_function(ERASE_ORDER))


def downgrade() -> None:
    from importlib import util
    from pathlib import Path

    spec = util.spec_from_file_location("m0019", Path(__file__).with_name("0019_wealth_erasure.py"))
    assert spec is not None
    assert spec.loader is not None
    m0019 = util.module_from_spec(spec)
    spec.loader.exec_module(m0019)
    op.execute(_erase_function(m0019.ERASE_ORDER))
    op.execute("DROP TABLE IF EXISTS " + ", ".join(reversed(TABLES)))
    # Rows only 0021 allows go first (downgrade drops tracking data like any table drop).
    op.execute(
        """
        DELETE FROM research_record WHERE record_type = 'price'
            OR source_id IN (SELECT source_id FROM research_source WHERE kind = 'owner_reference');
        DELETE FROM research_source WHERE kind = 'owner_reference';
        """
    )
    op.execute(
        """
        ALTER TABLE research_record DROP CONSTRAINT research_record_record_type_check;
        ALTER TABLE research_record ADD CONSTRAINT research_record_record_type_check
            CHECK (record_type IN ('metric', 'event', 'sentiment', 'classification', 'terms',
                                   'exposure'));
        ALTER TABLE research_source DROP COLUMN freshness_days;
        ALTER TABLE research_source DROP CONSTRAINT research_source_kind_check;
        ALTER TABLE research_source ADD CONSTRAINT research_source_kind_check
            CHECK (kind IN ('regulator', 'statistics_agency', 'exchange_filing',
                            'licensed_data', 'news', 'sentiment_aggregate'));
        """
    )
