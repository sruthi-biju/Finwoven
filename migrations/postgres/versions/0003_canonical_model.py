"""Phase 1 canonical model (CORE-01): source landing, parties, products, transactions, loans,
cards, wealth, insurance, CRM, complaints, profile facts, corporate assertions, data quality,
currency/FX, and the simulator ground-truth schema.

Rules (handbook §4, §5, §6; docs/plans/phase1-plan.md):
- Every institution-scoped table: institution_id, RLS ENABLED + FORCED, the same policy pattern
  as the baseline (ADR-017). Foreign keys between tenant tables are composite
  (institution_id, id) so a row can never point into another institution.
- Provenance on every canonical row: source_system, source_record_id, source_version,
  ingested_at.
- Money: bigint minor units + ISO 4217 code (FK to currency). Units: numeric(24, 8).
- Bitemporal tables: valid_from/valid_to (date, half-open, NULL = open-ended) and
  system_from/system_to (timestamptz, NULL = current). A correction closes the old version's
  system_to and inserts a new version; nothing is deleted. Current versions of a fact key may
  not overlap in valid time: partial EXCLUDE constraints with btree_gist (ADR-029, proposed).
  system_to >= system_from (equal = a version superseded inside the same load).
- Event tables (transactions, repayments, statements, interactions, complaint statuses) keep
  system_from/system_to so corrections supersede rather than edit; one current row per key.
- Party and account rows hold current state; their full history stays in the immutable
  source_record payloads.
- Write access: finwoven_worker (landing + ingestion) may INSERT source records and
  SELECT/INSERT/UPDATE canonical rows, never DELETE. finwoven_app is read-only on canonical facts (agents never change facts).
- sim_truth: simulator ground truth, readable by finwoven_migrator only.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

SOURCE_SYSTEMS = (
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
_SYSTEMS_SQL = ", ".join(f"'{s}'" for s in SOURCE_SYSTEMS)
KEY_CHECK = "~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$'"

PROV = f"""
    source_system    text NOT NULL CHECK (source_system IN ({_SYSTEMS_SQL})),
    source_record_id text NOT NULL CHECK (source_record_id {KEY_CHECK}),
    source_version   integer NOT NULL CHECK (source_version >= 1),
    ingested_at      timestamptz NOT NULL DEFAULT now()"""

SYSTEM_TIME = """
    system_from timestamptz NOT NULL DEFAULT clock_timestamp(),
    system_to   timestamptz,
    CHECK (system_to IS NULL OR system_to >= system_from)"""

VALID_TIME = """
    valid_from date NOT NULL,
    valid_to   date,
    CHECK (valid_to IS NULL OR valid_to > valid_from)"""

BITEMPORAL = VALID_TIME + "," + SYSTEM_TIME

VALID_RANGE = "daterange(valid_from, valid_to, '[)')"


def _money(name: str, *, non_negative: bool = True) -> str:
    check = f" CHECK ({name} >= 0)" if non_negative else ""
    return f"{name} bigint NOT NULL{check}"


def _fk(column: str, table: str, target: str) -> str:
    return f"FOREIGN KEY (institution_id, {column}) REFERENCES {table} (institution_id, {target})"


def _no_overlap(table: str, *keys: str) -> str:
    cols = ", ".join(f"{k} WITH =" for k in ("institution_id", *keys))
    return (
        f"ALTER TABLE {table} ADD CONSTRAINT {table}_no_current_overlap EXCLUDE USING gist "
        f"({cols}, {VALID_RANGE} WITH &&) WHERE (system_to IS NULL)"
    )


def _one_current(table: str, *keys: str) -> str:
    cols = ", ".join(("institution_id", *keys))
    return f"CREATE UNIQUE INDEX {table}_one_current ON {table} ({cols}) WHERE system_to IS NULL"


# Order matters: referenced tables first. Downgrade drops in reverse.
TENANT_TABLES: tuple[str, ...] = (
    "source_record",
    "product_offering",
    "party",
    "party_identifier",
    "relationship_manager",
    "rm_assignment",
    "financial_profile_fact",
    "ownership_assertion",
    "account",
    "account_holder",
    "account_balance_snapshot",
    "deposit_terms",
    "txn",
    "loan",
    "loan_terms",
    "loan_schedule_item",
    "loan_repayment",
    "card",
    "card_limit",
    "card_statement",
    "wealth_holding",
    "insurance_policy",
    "interaction",
    "crm_opportunity",
    "complaint",
    "complaint_status_event",
    "data_quality_issue",
    "fx_rate",
)

# Tables ingestion writes (worker). data_quality_issue and source_record get their own grants.
CANONICAL_TABLES = tuple(
    t
    for t in TENANT_TABLES
    if t not in {"source_record", "data_quality_issue", "product_offering", "fx_rate"}
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    # ---------------------------------------------------------------- reference: money
    op.execute(
        """
        CREATE TABLE currency (
            code       text PRIMARY KEY CHECK (code ~ '^[A-Z]{3}$'),
            minor_unit smallint NOT NULL CHECK (minor_unit BETWEEN 0 AND 4),
            name       text NOT NULL
        );
        -- ISO 4217 reference values (code, minor unit). Not prices.
        INSERT INTO currency (code, minor_unit, name) VALUES
            ('INR', 2, 'Indian rupee'),
            ('USD', 2, 'US dollar'),
            ('EUR', 2, 'Euro'),
            ('GBP', 2, 'Pound sterling'),
            ('SGD', 2, 'Singapore dollar'),
            ('JPY', 0, 'Yen');
        """
    )

    # ---------------------------------------------------------------- source landing (§6)
    op.execute(
        f"""
        CREATE TABLE source_record (
            source_record_pk  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id    uuid NOT NULL REFERENCES institution (institution_id),
            source_system     text NOT NULL CHECK (source_system IN ({_SYSTEMS_SQL})),
            source_record_id  text NOT NULL CHECK (source_record_id {KEY_CHECK}),
            source_version    integer NOT NULL CHECK (source_version >= 1),
            entity_type       text NOT NULL CHECK (entity_type ~ '^[a-z_]{{1,64}}$'),
            entity_key        text NOT NULL CHECK (entity_key {KEY_CHECK}),
            event_type        text NOT NULL CHECK (event_type IN ('snapshot', 'event', 'correction')),
            schema_version    integer NOT NULL CHECK (schema_version >= 1),
            effective_at      timestamptz NOT NULL,
            source_emitted_at timestamptz NOT NULL,
            received_at       timestamptz NOT NULL DEFAULT now(),
            source_sequence   bigint CHECK (source_sequence >= 0),
            correlation_id    text CHECK (correlation_id {KEY_CHECK}),
            payload           jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
            payload_sha256    bytea NOT NULL CHECK (octet_length(payload_sha256) = 32),
            ingest_status     text NOT NULL DEFAULT 'received'
                              CHECK (ingest_status IN ('received', 'loaded', 'rejected', 'superseded')),
            processed_at      timestamptz,
            UNIQUE (institution_id, source_record_pk),
            UNIQUE (institution_id, source_system, source_record_id, source_version)
        );
        CREATE INDEX source_record_pending_idx ON source_record (institution_id, source_record_pk)
            WHERE ingest_status = 'received';
        CREATE INDEX source_record_entity_idx
            ON source_record (institution_id, source_system, entity_type, entity_key);

        -- The landed record is immutable: only its processing status may change.
        CREATE FUNCTION source_record_immutable() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'source_record rows are never deleted'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF (NEW.institution_id, NEW.source_system, NEW.source_record_id, NEW.source_version,
                NEW.entity_type, NEW.entity_key, NEW.event_type, NEW.schema_version,
                NEW.effective_at, NEW.source_emitted_at, NEW.received_at, NEW.source_sequence,
                NEW.correlation_id, NEW.payload, NEW.payload_sha256)
               IS DISTINCT FROM
               (OLD.institution_id, OLD.source_system, OLD.source_record_id, OLD.source_version,
                OLD.entity_type, OLD.entity_key, OLD.event_type, OLD.schema_version,
                OLD.effective_at, OLD.source_emitted_at, OLD.received_at, OLD.source_sequence,
                OLD.correlation_id, OLD.payload, OLD.payload_sha256) THEN
                RAISE EXCEPTION 'source_record content is immutable'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER source_record_immutable BEFORE UPDATE OR DELETE ON source_record
            FOR EACH ROW EXECUTE FUNCTION source_record_immutable();
        """
    )

    # ---------------------------------------------------------------- product catalogue
    op.execute(
        """
        CREATE TABLE product_offering (
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            product_code   text NOT NULL CHECK (product_code ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$'),
            product_family text NOT NULL CHECK (product_family IN (
                               'current_account', 'savings_account', 'term_deposit', 'loan',
                               'card', 'wealth', 'insurance')),
            name           text NOT NULL,
            is_active      boolean NOT NULL DEFAULT true,
            created_at     timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (institution_id, product_code)
        );
        """
    )

    # ---------------------------------------------------------------- parties
    op.execute(
        f"""
        CREATE TABLE party (
            party_id            uuid PRIMARY KEY,
            institution_id      uuid NOT NULL REFERENCES institution (institution_id),
            party_key           text NOT NULL CHECK (party_key {KEY_CHECK}),
            party_kind          text NOT NULL CHECK (party_kind IN ('person', 'organization')),
            display_name        text NOT NULL CHECK (display_name LIKE '%(synthetic)'),
            status              text NOT NULL CHECK (status IN ('active', 'dormant', 'closed')),
            segment             text CHECK (segment IN ('mass', 'affluent', 'private', 'sme', 'corporate')),
            customer_since      date,
            registration_number text CHECK (registration_number {KEY_CHECK}),
            synthetic           boolean NOT NULL DEFAULT true CHECK (synthetic),
            updated_at          timestamptz NOT NULL DEFAULT now(),{PROV},
            CHECK (party_kind = 'organization' OR registration_number IS NULL),
            UNIQUE (institution_id, party_id),
            UNIQUE (institution_id, party_key)
        );

        CREATE TABLE party_identifier (
            identifier_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id   uuid NOT NULL REFERENCES institution (institution_id),
            party_id         uuid NOT NULL,
            id_source_system text NOT NULL CHECK (id_source_system IN ({_SYSTEMS_SQL})),
            source_party_key text NOT NULL CHECK (source_party_key {KEY_CHECK}),
            verified         boolean NOT NULL,{PROV},{SYSTEM_TIME},
            {_fk("party_id", "party", "party_id")}
        );
        {_one_current("party_identifier", "id_source_system", "source_party_key")};
        CREATE INDEX party_identifier_party_idx ON party_identifier (institution_id, party_id);

        CREATE TABLE relationship_manager (
            rm_id          uuid PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            rm_key         text NOT NULL CHECK (rm_key {KEY_CHECK}),
            display_name   text NOT NULL,
            branch_code    text NOT NULL CHECK (branch_code {KEY_CHECK}),
            synthetic      boolean NOT NULL DEFAULT true CHECK (synthetic),
            updated_at     timestamptz NOT NULL DEFAULT now(),{PROV},
            UNIQUE (institution_id, rm_id),
            UNIQUE (institution_id, rm_key)
        );

        CREATE TABLE rm_assignment (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            party_id       uuid NOT NULL,
            rm_id          uuid NOT NULL,{BITEMPORAL},{PROV},
            {_fk("party_id", "party", "party_id")},
            {_fk("rm_id", "relationship_manager", "rm_id")}
        );
        {_no_overlap("rm_assignment", "party_id")};

        CREATE TABLE financial_profile_fact (
            version_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id      uuid NOT NULL REFERENCES institution (institution_id),
            fact_key            text NOT NULL CHECK (fact_key {KEY_CHECK}),
            party_id            uuid NOT NULL,
            fact_type           text NOT NULL CHECK (fact_type IN ('annual_income', 'monthly_salary_credit')),
            {_money("amount_minor")},
            currency            text NOT NULL REFERENCES currency (code),
            verification_status text NOT NULL CHECK (verification_status IN ('declared', 'verified', 'disputed')),{BITEMPORAL},{PROV},
            {_fk("party_id", "party", "party_id")}
        );
        {_no_overlap("financial_profile_fact", "party_id", "fact_type")};

        CREATE TABLE ownership_assertion (
            version_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id      uuid NOT NULL REFERENCES institution (institution_id),
            assertion_key       text NOT NULL CHECK (assertion_key {KEY_CHECK}),
            subject_party_id    uuid NOT NULL,
            object_party_id     uuid NOT NULL,
            relation            text NOT NULL CHECK (relation IN ('OWNS', 'DIRECTOR_OF', 'EMPLOYED_BY')),
            share_bps           integer CHECK (share_bps BETWEEN 0 AND 100000),
            verification_status text NOT NULL CHECK (verification_status IN ('declared', 'verified', 'disputed')),{BITEMPORAL},{PROV},
            CHECK (relation = 'OWNS' OR share_bps IS NULL),
            CHECK (subject_party_id <> object_party_id),
            {_fk("subject_party_id", "party", "party_id")},
            {_fk("object_party_id", "party", "party_id")}
        );
        {_no_overlap("ownership_assertion", "subject_party_id", "object_party_id", "relation")};
        """
    )

    # ---------------------------------------------------------------- accounts and deposits
    op.execute(
        f"""
        CREATE TABLE account (
            account_id     uuid PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            account_key    text NOT NULL CHECK (account_key {KEY_CHECK}),
            product_code   text NOT NULL,
            account_type   text NOT NULL CHECK (account_type IN ('current_account', 'savings_account', 'term_deposit')),
            currency       text NOT NULL REFERENCES currency (code),
            opened_on      date NOT NULL,
            closed_on      date,
            status         text NOT NULL CHECK (status IN ('active', 'dormant', 'closed')),
            {_money("opening_balance_minor", non_negative=False)},
            updated_at     timestamptz NOT NULL DEFAULT now(),{PROV},
            CHECK (closed_on IS NULL OR closed_on >= opened_on),
            CHECK ((status = 'closed') = (closed_on IS NOT NULL)),
            {_fk("product_code", "product_offering", "product_code")},
            UNIQUE (institution_id, account_id),
            UNIQUE (institution_id, account_key)
        );

        CREATE TABLE account_holder (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            account_id     uuid NOT NULL,
            party_id       uuid NOT NULL,
            role           text NOT NULL CHECK (role IN ('primary', 'joint', 'authorized_signatory')),{BITEMPORAL},{PROV},
            {_fk("account_id", "account", "account_id")},
            {_fk("party_id", "party", "party_id")}
        );
        {_no_overlap("account_holder", "account_id", "party_id")};
        ALTER TABLE account_holder ADD CONSTRAINT account_holder_one_primary EXCLUDE USING gist
            (institution_id WITH =, account_id WITH =, {VALID_RANGE} WITH &&)
            WHERE (system_to IS NULL AND role = 'primary');
        CREATE INDEX account_holder_party_idx ON account_holder (institution_id, party_id)
            WHERE system_to IS NULL;

        CREATE TABLE account_balance_snapshot (
            snapshot_pk    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            account_id     uuid NOT NULL,
            as_of          date NOT NULL,
            {_money("ledger_balance_minor", non_negative=False)},
            currency       text NOT NULL REFERENCES currency (code),{PROV},{SYSTEM_TIME},
            {_fk("account_id", "account", "account_id")}
        );
        {_one_current("account_balance_snapshot", "account_id", "as_of")};

        CREATE TABLE deposit_terms (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            account_id     uuid NOT NULL,
            {_money("principal_minor")},
            currency       text NOT NULL REFERENCES currency (code),
            rate_bps       integer NOT NULL CHECK (rate_bps BETWEEN 0 AND 100000),
            start_date     date NOT NULL,
            maturity_date  date NOT NULL,
            compounding    text NOT NULL CHECK (compounding IN ('simple', 'quarterly')),{BITEMPORAL},{PROV},
            CHECK (maturity_date > start_date),
            {_fk("account_id", "account", "account_id")}
        );
        {_no_overlap("deposit_terms", "account_id")};

        CREATE TABLE txn (
            txn_pk           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id   uuid NOT NULL REFERENCES institution (institution_id),
            txn_key          text NOT NULL CHECK (txn_key {KEY_CHECK}),
            account_id       uuid NOT NULL,
            posted_at        timestamptz NOT NULL,
            value_date       date NOT NULL,
            amount_minor     bigint NOT NULL CHECK (amount_minor <> 0),
            currency         text NOT NULL REFERENCES currency (code),
            channel          text NOT NULL CHECK (channel IN ('branch', 'atm', 'upi', 'neft', 'imps',
                                                              'card', 'standing_order', 'internal')),
            category         text NOT NULL CHECK (category IN ('salary', 'transfer', 'bill_payment',
                                 'card_spend', 'cash', 'interest', 'fee', 'loan_repayment',
                                 'deposit_open', 'deposit_maturity', 'investment',
                                 'insurance_premium', 'refund', 'other')),
            reverses_txn_key text CHECK (reverses_txn_key {KEY_CHECK}),{PROV},{SYSTEM_TIME},
            CHECK (reverses_txn_key IS NULL OR reverses_txn_key <> txn_key),
            {_fk("account_id", "account", "account_id")}
        );
        {_one_current("txn", "txn_key")};
        CREATE INDEX txn_account_value_date_idx ON txn (institution_id, account_id, value_date)
            WHERE system_to IS NULL;
        """
    )

    # ---------------------------------------------------------------- loans
    op.execute(
        f"""
        CREATE TABLE loan (
            loan_id           uuid PRIMARY KEY,
            institution_id    uuid NOT NULL REFERENCES institution (institution_id),
            loan_key          text NOT NULL CHECK (loan_key {KEY_CHECK}),
            borrower_party_id uuid NOT NULL,
            product_code      text NOT NULL,
            loan_type         text NOT NULL CHECK (loan_type IN ('home', 'personal', 'auto', 'education', 'business')),
            status            text NOT NULL CHECK (status IN ('active', 'closed', 'written_off')),
            updated_at        timestamptz NOT NULL DEFAULT now(),{PROV},
            {_fk("borrower_party_id", "party", "party_id")},
            {_fk("product_code", "product_offering", "product_code")},
            UNIQUE (institution_id, loan_id),
            UNIQUE (institution_id, loan_key)
        );

        CREATE TABLE loan_terms (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            loan_id        uuid NOT NULL,
            {_money("principal_minor")},
            currency       text NOT NULL REFERENCES currency (code),
            rate_bps       integer NOT NULL CHECK (rate_bps BETWEEN 0 AND 100000),
            tenor_months   integer NOT NULL CHECK (tenor_months BETWEEN 1 AND 480),
            disbursed_on   date NOT NULL,
            {_money("installment_minor")},{BITEMPORAL},{PROV},
            {_fk("loan_id", "loan", "loan_id")}
        );
        {_no_overlap("loan_terms", "loan_id")};

        CREATE TABLE loan_schedule_item (
            item_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            loan_id        uuid NOT NULL,
            installment_no integer NOT NULL CHECK (installment_no BETWEEN 1 AND 480),
            due_date       date NOT NULL,
            {_money("principal_minor")},
            {_money("interest_minor")},
            currency       text NOT NULL REFERENCES currency (code),{PROV},{SYSTEM_TIME},
            {_fk("loan_id", "loan", "loan_id")}
        );
        {_one_current("loan_schedule_item", "loan_id", "installment_no")};

        CREATE TABLE loan_repayment (
            repayment_pk   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            repayment_key  text NOT NULL CHECK (repayment_key {KEY_CHECK}),
            loan_id        uuid NOT NULL,
            installment_no integer NOT NULL CHECK (installment_no BETWEEN 1 AND 480),
            paid_on        date NOT NULL,
            {_money("principal_minor")},
            {_money("interest_minor")},
            {_money("late_fee_minor")},
            currency       text NOT NULL REFERENCES currency (code),{PROV},{SYSTEM_TIME},
            {_fk("loan_id", "loan", "loan_id")}
        );
        {_one_current("loan_repayment", "repayment_key")};
        CREATE INDEX loan_repayment_loan_idx ON loan_repayment (institution_id, loan_id)
            WHERE system_to IS NULL;
        """
    )

    # ---------------------------------------------------------------- cards
    op.execute(
        f"""
        CREATE TABLE card (
            card_id             uuid PRIMARY KEY,
            institution_id      uuid NOT NULL REFERENCES institution (institution_id),
            card_key            text NOT NULL CHECK (card_key {KEY_CHECK}),
            cardholder_party_id uuid NOT NULL,
            product_code        text NOT NULL,
            card_type           text NOT NULL CHECK (card_type IN ('credit', 'debit')),
            last4               text NOT NULL CHECK (last4 ~ '^[0-9]{{4}}$'),
            currency            text NOT NULL REFERENCES currency (code),
            issued_on           date NOT NULL,
            status              text NOT NULL CHECK (status IN ('active', 'blocked', 'closed')),
            updated_at          timestamptz NOT NULL DEFAULT now(),{PROV},
            {_fk("cardholder_party_id", "party", "party_id")},
            {_fk("product_code", "product_offering", "product_code")},
            UNIQUE (institution_id, card_id),
            UNIQUE (institution_id, card_key)
        );

        CREATE TABLE card_limit (
            version_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            card_id        uuid NOT NULL,
            {_money("limit_minor")},
            currency       text NOT NULL REFERENCES currency (code),{BITEMPORAL},{PROV},
            {_fk("card_id", "card", "card_id")}
        );
        {_no_overlap("card_limit", "card_id")};

        CREATE TABLE card_statement (
            statement_pk   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            statement_key  text NOT NULL CHECK (statement_key {KEY_CHECK}),
            card_id        uuid NOT NULL,
            period_end     date NOT NULL,
            {_money("spend_minor")},
            {_money("payments_minor")},
            {_money("closing_balance_minor", non_negative=False)},
            {_money("minimum_due_minor")},
            paid_in_full   boolean NOT NULL,
            currency       text NOT NULL REFERENCES currency (code),{PROV},{SYSTEM_TIME},
            {_fk("card_id", "card", "card_id")}
        );
        {_one_current("card_statement", "statement_key")};
        """
    )

    # ---------------------------------------------------------------- wealth and insurance
    op.execute(
        f"""
        CREATE TABLE wealth_holding (
            version_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id    uuid NOT NULL REFERENCES institution (institution_id),
            holding_key       text NOT NULL CHECK (holding_key {KEY_CHECK}),
            investor_party_id uuid NOT NULL,
            instrument_type   text NOT NULL CHECK (instrument_type IN ('mutual_fund', 'equity', 'bond', 'etf')),
            instrument_ref    text NOT NULL CHECK (instrument_ref {KEY_CHECK}),
            units             numeric(24, 8) NOT NULL CHECK (units >= 0),
            {_money("cost_basis_minor")},
            currency          text NOT NULL REFERENCES currency (code),{BITEMPORAL},{PROV},
            {_fk("investor_party_id", "party", "party_id")}
        );
        {_no_overlap("wealth_holding", "holding_key")};

        CREATE TABLE insurance_policy (
            version_id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id       uuid NOT NULL REFERENCES institution (institution_id),
            policy_key           text NOT NULL CHECK (policy_key {KEY_CHECK}),
            policyholder_party_id uuid NOT NULL,
            policy_type          text NOT NULL CHECK (policy_type IN ('life', 'health', 'motor', 'home')),
            {_money("sum_assured_minor")},
            {_money("premium_minor")},
            premium_frequency    text NOT NULL CHECK (premium_frequency IN ('monthly', 'quarterly', 'annual')),
            currency             text NOT NULL REFERENCES currency (code),
            start_date           date NOT NULL,
            end_date             date NOT NULL,
            status               text NOT NULL CHECK (status IN ('in_force', 'lapsed', 'matured', 'cancelled')),{BITEMPORAL},{PROV},
            CHECK (end_date > start_date),
            {_fk("policyholder_party_id", "party", "party_id")}
        );
        {_no_overlap("insurance_policy", "policy_key")};
        """
    )

    # ---------------------------------------------------------------- CRM and complaints
    op.execute(
        f"""
        CREATE TABLE interaction (
            interaction_pk  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id  uuid NOT NULL REFERENCES institution (institution_id),
            interaction_key text NOT NULL CHECK (interaction_key {KEY_CHECK}),
            party_id        uuid NOT NULL,
            rm_id           uuid,
            occurred_at     timestamptz NOT NULL,
            channel         text NOT NULL CHECK (channel IN ('branch', 'phone', 'email', 'app', 'video')),
            topic           text NOT NULL CHECK (topic IN ('service', 'product_enquiry', 'review_meeting',
                                                           'complaint_follow_up', 'kyc')),
            outcome         text NOT NULL CHECK (outcome IN ('resolved', 'follow_up', 'no_contact',
                                                             'declined', 'interested')),{PROV},{SYSTEM_TIME},
            {_fk("party_id", "party", "party_id")},
            {_fk("rm_id", "relationship_manager", "rm_id")}
        );
        {_one_current("interaction", "interaction_key")};

        CREATE TABLE crm_opportunity (
            opportunity_pk  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id  uuid NOT NULL REFERENCES institution (institution_id),
            opportunity_key text NOT NULL CHECK (opportunity_key {KEY_CHECK}),
            party_id        uuid NOT NULL,
            rm_id           uuid,
            product_code    text NOT NULL,
            stage           text NOT NULL CHECK (stage IN ('identified', 'contacted', 'proposed', 'won', 'lost')),
            opened_at       timestamptz NOT NULL,
            closed_at       timestamptz,{PROV},{SYSTEM_TIME},
            CHECK (closed_at IS NULL OR closed_at >= opened_at),
            {_fk("party_id", "party", "party_id")},
            {_fk("rm_id", "relationship_manager", "rm_id")},
            {_fk("product_code", "product_offering", "product_code")}
        );
        {_one_current("crm_opportunity", "opportunity_key")};

        CREATE TABLE complaint (
            complaint_id   uuid PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            complaint_key  text NOT NULL CHECK (complaint_key {KEY_CHECK}),
            party_id       uuid NOT NULL,
            opened_at      timestamptz NOT NULL,
            category       text NOT NULL CHECK (category IN ('fees', 'service', 'fraud', 'card', 'loan',
                                                             'digital', 'other')),
            severity       text NOT NULL CHECK (severity IN ('low', 'medium', 'high')),
            channel        text NOT NULL CHECK (channel IN ('branch', 'phone', 'email', 'app', 'regulator')),
            product_code   text,
            updated_at     timestamptz NOT NULL DEFAULT now(),{PROV},
            {_fk("party_id", "party", "party_id")},
            {_fk("product_code", "product_offering", "product_code")},
            UNIQUE (institution_id, complaint_id),
            UNIQUE (institution_id, complaint_key)
        );

        CREATE TABLE complaint_status_event (
            status_pk      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            complaint_id   uuid NOT NULL,
            status         text NOT NULL CHECK (status IN ('open', 'in_progress', 'resolved', 'rejected',
                                                           'escalated', 'reopened')),
            status_at      timestamptz NOT NULL,{PROV},{SYSTEM_TIME},
            {_fk("complaint_id", "complaint", "complaint_id")}
        );
        {_one_current("complaint_status_event", "source_system", "source_record_id")};
        """
    )

    # ---------------------------------------------------------------- data quality and FX
    op.execute(
        f"""
        CREATE TABLE data_quality_issue (
            issue_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id   uuid NOT NULL REFERENCES institution (institution_id),
            source_record_pk bigint,
            rule_code        text NOT NULL CHECK (rule_code ~ '^[a-z][a-z0-9_.]{{2,63}}$'),
            severity         text NOT NULL CHECK (severity IN ('info', 'warning', 'error')),
            status           text NOT NULL DEFAULT 'open'
                             CHECK (status IN ('open', 'acknowledged', 'resolved', 'waived')),
            -- Structured, payload-free details (field names, reasons). Never raw payload values.
            details          jsonb NOT NULL DEFAULT '{{}}'::jsonb CHECK (jsonb_typeof(details) = 'object'),
            detected_at      timestamptz NOT NULL DEFAULT now(),
            resolved_at      timestamptz,
            CHECK ((status IN ('resolved', 'waived')) = (resolved_at IS NOT NULL)),
            {_fk("source_record_pk", "source_record", "source_record_pk")}
        );
        CREATE INDEX data_quality_issue_open_idx ON data_quality_issue (institution_id, rule_code)
            WHERE status = 'open';
        CREATE UNIQUE INDEX data_quality_issue_once ON data_quality_issue
            (institution_id, source_record_pk, rule_code) WHERE source_record_pk IS NOT NULL;

        -- Dated FX rates. Schema only in Phase 1: no rates are loaded until a licensed source
        -- is chosen (loading invented rates would be fabricated prices).
        CREATE TABLE fx_rate (
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            base_currency  text NOT NULL REFERENCES currency (code),
            quote_currency text NOT NULL REFERENCES currency (code),
            rate_date      date NOT NULL,
            rate           numeric(24, 10) NOT NULL CHECK (rate > 0),
            rate_source    text NOT NULL,
            source_version text NOT NULL,
            retrieved_at   timestamptz NOT NULL,
            CHECK (base_currency <> quote_currency),
            PRIMARY KEY (institution_id, base_currency, quote_currency, rate_date, rate_source)
        );
        """
    )

    # ---------------------------------------------------------------- RLS + grants
    for table in TENANT_TABLES:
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
    canonical = ", ".join(CANONICAL_TABLES)
    op.execute(
        f"""
        GRANT SELECT ON currency TO finwoven_app, finwoven_worker;
        GRANT SELECT ON {canonical}, product_offering, fx_rate, data_quality_issue
            TO finwoven_app, finwoven_worker;
        GRANT INSERT, UPDATE ON {canonical} TO finwoven_worker;
        GRANT INSERT, UPDATE (status, resolved_at) ON data_quality_issue TO finwoven_worker;
        GRANT SELECT, INSERT ON source_record TO finwoven_worker;
        GRANT UPDATE (ingest_status, processed_at) ON source_record TO finwoven_worker;
        """
    )

    # ---------------------------------------------------------------- simulator ground truth
    op.execute(
        f"""
        CREATE SCHEMA sim_truth AUTHORIZATION finwoven_migrator;
        REVOKE ALL ON SCHEMA sim_truth FROM PUBLIC;

        CREATE TABLE sim_truth.generation_run (
            run_id         uuid PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES public.institution (institution_id),
            seed           bigint NOT NULL,
            scale          text NOT NULL,
            params         jsonb NOT NULL,
            generated_at   timestamptz NOT NULL DEFAULT now()
        );

        -- For each emitted source record: the simulated person/organization it truly belongs to,
        -- and any defects deliberately injected into it.
        CREATE TABLE sim_truth.record_truth (
            run_id           uuid NOT NULL REFERENCES sim_truth.generation_run (run_id),
            institution_id   uuid NOT NULL REFERENCES public.institution (institution_id),
            source_system    text NOT NULL CHECK (source_system IN ({_SYSTEMS_SQL})),
            source_record_id text NOT NULL,
            source_version   integer NOT NULL CHECK (source_version >= 1),
            true_entity_ref  text,
            defect_kinds     text[] NOT NULL DEFAULT '{{}}',
            PRIMARY KEY (institution_id, source_system, source_record_id, source_version)
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS sim_truth CASCADE")
    for table in reversed(TENANT_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DROP FUNCTION IF EXISTS source_record_immutable()")
    op.execute("DROP TABLE IF EXISTS currency")
    op.execute("DROP EXTENSION IF EXISTS btree_gist")
