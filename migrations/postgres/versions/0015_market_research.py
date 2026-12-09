"""Wealth 5B: sector research, dated events and aggregate sentiment (WEALTH-02, handbook §18.5,
§18.9). Behind FINWOVEN_FEATURE_WEALTH.

- research_source: registered sources with kind, rights note, whether short excerpts may be
  stored, a synthetic flag and verification. Records from unregistered or unverified sources are
  rejected, never stored as facts.
- research_record: every delivered record (accepted, duplicate or rejected with a reason), with
  its content hash and structured payload. No article bodies; a short excerpt only where the
  source's rights allow it.
- sector (sector -> subsector), issuer, issuer_sector (classification versions), instrument:
  the catalog 5C builds on.
- sector_metric_version: historical actuals, third-party forecasts and analyst assumptions kept
  apart (kind), exact numeric values with unit, period, release/issue dates; bitemporal versions
  so a correction keeps what was known before.
- market_event_version: policy, technology, corporate and macro events with their stage,
  publication, effective and ingestion dates and an impact hypothesis; bitemporal versions.
  market_event_review: insert-only review decisions on material events (four eyes).
- sentiment_window: aggregate counts per sector and window. There is no person, account or
  customer column: public sentiment cannot be linked to a named customer.
- sector_dossier_version: the worker's cached dossier per sector with its cutoff and inputs.

Writers: the worker loads research (finwoven_worker); the app only inserts review decisions.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0015"
down_revision = "0014"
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

TABLES = (
    "research_source",
    "research_record",
    "sector",
    "issuer",
    "issuer_sector",
    "instrument",
    "sector_metric_version",
    "market_event_version",
    "market_event_review",
    "sentiment_window",
    "sector_dossier_version",
)
VERSIONED = ("issuer_sector", "sector_metric_version", "market_event_version")


def _no_overlap(table: str, *keys: str) -> str:
    cols = ", ".join(f"{k} WITH =" for k in ("institution_id", *keys))
    return (
        f"ALTER TABLE {table} ADD CONSTRAINT {table}_no_current_overlap EXCLUDE USING gist "
        f"({cols}, daterange(valid_from, valid_to, '[)') WITH &&) WHERE (system_to IS NULL)"
    )


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE research_source (
            source_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            source_key     text NOT NULL CHECK (source_key {KEY}),
            name           text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
            kind           text NOT NULL CHECK (kind IN ('regulator', 'statistics_agency',
                               'exchange_filing', 'licensed_data', 'news',
                               'sentiment_aggregate')),
            rights_note    text NOT NULL CHECK (length(rights_note) BETWEEN 1 AND 500),
            excerpts_allowed boolean NOT NULL DEFAULT false,
            synthetic      boolean NOT NULL,
            verified_at    timestamptz,
            verified_note  text CHECK (length(verified_note) <= 500),
            created_at     timestamptz NOT NULL DEFAULT now(),
            UNIQUE (institution_id, source_key),
            UNIQUE (institution_id, source_id)
        );

        CREATE TABLE research_record (
            record_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            source_key     text NOT NULL,
            source_id      bigint,
            source_record_id text NOT NULL CHECK (source_record_id {KEY}),
            source_version integer NOT NULL CHECK (source_version >= 1),
            record_type    text NOT NULL CHECK (record_type IN ('metric', 'event', 'sentiment',
                               'classification')),
            content_hash   text NOT NULL CHECK (length(content_hash) = 64),
            payload        jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
            excerpt        text CHECK (length(excerpt) <= 300),
            outcome        text NOT NULL CHECK (outcome IN ('accepted', 'duplicate', 'rejected')),
            reason         text CHECK (length(reason) <= 300),
            ingested_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            CHECK ((outcome = 'accepted') = (reason IS NULL)),
            CHECK (outcome = 'rejected' OR source_id IS NOT NULL),
            UNIQUE (institution_id, record_id),
            FOREIGN KEY (institution_id, source_id)
                REFERENCES research_source (institution_id, source_id)
        );
        CREATE UNIQUE INDEX research_record_delivery ON research_record
            (institution_id, source_key, source_record_id, source_version)
            WHERE outcome = 'accepted';
        CREATE INDEX research_record_hash ON research_record (institution_id, content_hash);

        CREATE TABLE sector (
            sector_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            sector_key     text NOT NULL CHECK (sector_key {KEY}),
            parent_key     text,
            name           text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
            description    text CHECK (length(description) <= 500),
            synthetic      boolean NOT NULL,
            UNIQUE (institution_id, sector_key),
            FOREIGN KEY (institution_id, parent_key) REFERENCES sector (institution_id, sector_key),
            CHECK (parent_key IS NULL OR parent_key <> sector_key)
        );

        CREATE TABLE issuer (
            issuer_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            issuer_key     text NOT NULL CHECK (issuer_key {KEY}),
            name           text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
            listed         boolean NOT NULL,
            synthetic      boolean NOT NULL,
            UNIQUE (institution_id, issuer_key)
        );

        CREATE TABLE issuer_sector (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            issuer_key     text NOT NULL,
            sector_key     text NOT NULL,
            record_id      bigint NOT NULL,{VALID},{SYSTEM},
            FOREIGN KEY (institution_id, issuer_key) REFERENCES issuer (institution_id, issuer_key),
            FOREIGN KEY (institution_id, sector_key) REFERENCES sector (institution_id, sector_key),
            FOREIGN KEY (institution_id, record_id)
                REFERENCES research_record (institution_id, record_id)
        );
        {_no_overlap("issuer_sector", "issuer_key")};

        CREATE TABLE instrument (
            instrument_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            instrument_key text NOT NULL CHECK (instrument_key {KEY}),
            issuer_key     text,
            name           text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
            family         text NOT NULL CHECK (family IN ('direct_equity', 'ipo', 'mutual_fund',
                               'etf', 'pre_ipo')),
            currency       text NOT NULL REFERENCES currency (code),
            synthetic      boolean NOT NULL,
            UNIQUE (institution_id, instrument_key),
            FOREIGN KEY (institution_id, issuer_key) REFERENCES issuer (institution_id, issuer_key),
            CHECK (family IN ('mutual_fund', 'etf') OR issuer_key IS NOT NULL)
        );

        CREATE TABLE sector_metric_version (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            metric_key     text NOT NULL CHECK (metric_key {KEY}),
            sector_key     text NOT NULL,
            kind           text NOT NULL CHECK (kind IN ('historical', 'forecast', 'assumption')),
            metric_name    text NOT NULL CHECK (length(metric_name) BETWEEN 1 AND 120),
            definition     text NOT NULL CHECK (length(definition) BETWEEN 1 AND 500),
            geography      text NOT NULL CHECK (length(geography) BETWEEN 2 AND 60),
            unit           text NOT NULL CHECK (unit IN ('currency_minor', 'percent', 'count',
                               'index', 'units')),
            currency       text REFERENCES currency (code),
            value          numeric(30, 6) NOT NULL,
            value_low      numeric(30, 6),
            value_high     numeric(30, 6),
            period_start   date,
            period_end     date,
            released_on    date,
            issued_at      timestamptz,
            target_start   date,
            target_end     date,
            assumptions    text CHECK (length(assumptions) <= 1000),
            method         text CHECK (length(method) <= 300),
            record_id      bigint NOT NULL,{VALID},{SYSTEM},
            CHECK ((unit = 'currency_minor') = (currency IS NOT NULL)),
            CHECK (kind <> 'historical' OR (period_start IS NOT NULL AND period_end > period_start
                                           AND released_on IS NOT NULL)),
            CHECK (kind = 'historical' OR (issued_at IS NOT NULL AND target_start IS NOT NULL
                                          AND target_end > target_start
                                          AND assumptions IS NOT NULL)),
            CHECK (value_low IS NULL OR value_high IS NULL OR value_low <= value_high),
            FOREIGN KEY (institution_id, sector_key) REFERENCES sector (institution_id, sector_key),
            FOREIGN KEY (institution_id, record_id)
                REFERENCES research_record (institution_id, record_id)
        );
        {_no_overlap("sector_metric_version", "metric_key")};
        CREATE INDEX sector_metric_sector ON sector_metric_version (institution_id, sector_key);

        CREATE TABLE market_event_version (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            event_key      text NOT NULL CHECK (event_key {KEY}),
            sector_key     text NOT NULL,
            issuer_key     text,
            event_type     text NOT NULL CHECK (event_type IN ('policy', 'technology',
                               'corporate', 'macro')),
            stage          text NOT NULL,
            title          text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
            published_at   timestamptz NOT NULL,
            effective_on   date,
            impact_direction text NOT NULL CHECK (impact_direction IN ('positive', 'negative',
                               'mixed', 'unknown')),
            impact_mechanism text CHECK (length(impact_mechanism) <= 500),
            impact_horizon text NOT NULL CHECK (impact_horizon IN ('short', 'medium', 'long',
                               'unknown')),
            impact_confidence text NOT NULL CHECK (impact_confidence IN ('low', 'medium',
                               'high')),
            counterevidence text CHECK (length(counterevidence) <= 500),
            material       boolean NOT NULL,
            record_id      bigint NOT NULL,{VALID},{SYSTEM},
            CHECK (
                (event_type = 'policy' AND stage IN ('proposed', 'announced', 'enacted',
                    'effective', 'amended', 'withdrawn'))
                OR (event_type = 'technology' AND stage IN ('announcement', 'prototype', 'trial',
                    'regulatory_approval', 'commercial_deployment', 'withdrawn'))
                OR (event_type IN ('corporate', 'macro') AND stage IN ('reported', 'confirmed',
                    'withdrawn'))
            ),
            UNIQUE (institution_id, version_id),
            FOREIGN KEY (institution_id, sector_key) REFERENCES sector (institution_id, sector_key),
            FOREIGN KEY (institution_id, issuer_key) REFERENCES issuer (institution_id, issuer_key),
            FOREIGN KEY (institution_id, record_id)
                REFERENCES research_record (institution_id, record_id)
        );
        {_no_overlap("market_event_version", "event_key")};
        CREATE INDEX market_event_sector ON market_event_version (institution_id, sector_key);

        CREATE TABLE market_event_review (
            review_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            event_version_id bigint NOT NULL,
            decision       text NOT NULL CHECK (decision IN ('approved', 'rejected')),
            note           text CHECK (length(note) <= 500),
            reviewed_by    uuid NOT NULL REFERENCES app_user (user_id),
            reviewed_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE (institution_id, event_version_id),
            FOREIGN KEY (institution_id, event_version_id)
                REFERENCES market_event_version (institution_id, version_id)
        );

        CREATE TABLE sentiment_window (
            window_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            sector_key     text NOT NULL,
            window_start   date NOT NULL,
            window_end     date NOT NULL CHECK (window_end > window_start),
            positive       integer NOT NULL CHECK (positive >= 0),
            neutral        integer NOT NULL CHECK (neutral >= 0),
            negative       integer NOT NULL CHECK (negative >= 0),
            unclassified   integer NOT NULL CHECK (unclassified >= 0),
            distinct_sources integer NOT NULL CHECK (distinct_sources >= 0),
            spam_removed   integer NOT NULL CHECK (spam_removed >= 0),
            languages      text[] NOT NULL DEFAULT '{{}}',
            language_coverage_bps integer NOT NULL
                CHECK (language_coverage_bps BETWEEN 0 AND 10000),
            record_id      bigint NOT NULL,{SYSTEM},
            FOREIGN KEY (institution_id, sector_key) REFERENCES sector (institution_id, sector_key),
            FOREIGN KEY (institution_id, record_id)
                REFERENCES research_record (institution_id, record_id)
        );
        CREATE UNIQUE INDEX sentiment_window_current ON sentiment_window
            (institution_id, sector_key, window_start, window_end) WHERE system_to IS NULL;

        CREATE TABLE sector_dossier_version (
            dossier_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            {INST},
            sector_key     text NOT NULL,
            valid_at       date NOT NULL,
            known_at       timestamptz NOT NULL,
            computed_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
            content        jsonb NOT NULL CHECK (jsonb_typeof(content) = 'object'),
            inputs         jsonb NOT NULL CHECK (jsonb_typeof(inputs) = 'object'),
            status         text NOT NULL DEFAULT 'current'
                           CHECK (status IN ('current', 'superseded')),
            superseded_at  timestamptz,
            CHECK ((status = 'current') = (superseded_at IS NULL)),
            CHECK (known_at <= computed_at),
            FOREIGN KEY (institution_id, sector_key) REFERENCES sector (institution_id, sector_key)
        );
        CREATE UNIQUE INDEX sector_dossier_one_current ON sector_dossier_version
            (institution_id, sector_key) WHERE status = 'current';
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
    loaded = ", ".join(t for t in TABLES if t != "market_event_review")
    versioned = ", ".join(VERSIONED)
    op.execute(
        f"""
        GRANT SELECT ON {", ".join(TABLES)} TO finwoven_app, finwoven_worker;
        GRANT INSERT ON {loaded} TO finwoven_worker;
        GRANT UPDATE (system_to) ON {versioned}, sentiment_window TO finwoven_worker;
        GRANT UPDATE (verified_at, verified_note) ON research_source TO finwoven_worker;
        GRANT UPDATE (status, superseded_at) ON sector_dossier_version TO finwoven_worker;
        GRANT INSERT ON market_event_review TO finwoven_app;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS " + ", ".join(reversed(TABLES)))
