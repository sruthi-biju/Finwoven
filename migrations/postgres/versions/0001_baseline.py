"""Baseline: schema_info, institution, app_user, user_session, audit_event, outbox, leases.

Row-level security (ADR-017): every institution-scoped table has institution_id, RLS ENABLED and
FORCED, and policies that compare institution_id with finwoven_current_institution(), which reads
the transaction-local setting finwoven.institution_id. With no setting, no rows match.

Role model:
- finwoven_app and finwoven_worker are scoped by the setting.
- finwoven_worker additionally reads and updates every outbox row: it is the single dispatcher.
- finwoven_migrator (schema owner) has an explicit policy for migrations and admin seeding.
- Pre-authentication lookups (user by username, session by token hash) go through three narrow
  SECURITY DEFINER functions owned by the migrator, executable by finwoven_app only.

Revision ID: 0001
Revises:
Create Date: 2026-12-08
"""

from __future__ import annotations

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TENANT_TABLES = ("institution", "app_user", "user_session", "audit_event", "outbox_event")


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION finwoven_current_institution() RETURNS uuid
        LANGUAGE sql STABLE PARALLEL SAFE
        AS $$ SELECT NULLIF(current_setting('finwoven.institution_id', true), '')::uuid $$;

        CREATE TABLE schema_info (
            key        text PRIMARY KEY,
            value      text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        INSERT INTO schema_info (key, value) VALUES ('data_mode', 'synthetic');
        ALTER TABLE schema_info ADD CONSTRAINT schema_info_synthetic_only
            CHECK (key <> 'data_mode' OR value = 'synthetic');

        CREATE TABLE institution (
            institution_id uuid PRIMARY KEY,
            code           text NOT NULL UNIQUE CHECK (code ~ '^[a-z0-9-]{3,40}$'),
            name           text NOT NULL,
            synthetic      boolean NOT NULL DEFAULT true CHECK (synthetic),
            created_at     timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE app_user (
            user_id        uuid PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            username       text NOT NULL UNIQUE CHECK (username = lower(username)
                                                       AND username ~ '^[a-z0-9._-]{3,64}$'),
            display_name   text NOT NULL,
            role           text NOT NULL CHECK (role IN ('rm', 'manager', 'compliance', 'admin')),
            password_hash  text NOT NULL CHECK (password_hash LIKE '$argon2id$%'),
            is_active      boolean NOT NULL DEFAULT true,
            synthetic      boolean NOT NULL DEFAULT true CHECK (synthetic),
            created_at     timestamptz NOT NULL DEFAULT now(),
            updated_at     timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX app_user_institution_idx ON app_user (institution_id);

        CREATE TABLE user_session (
            session_hash        bytea PRIMARY KEY CHECK (octet_length(session_hash) = 32),
            user_id             uuid NOT NULL REFERENCES app_user (user_id) ON DELETE CASCADE,
            institution_id      uuid NOT NULL REFERENCES institution (institution_id),
            created_at          timestamptz NOT NULL DEFAULT now(),
            last_seen_at        timestamptz NOT NULL DEFAULT now(),
            idle_expires_at     timestamptz NOT NULL,
            absolute_expires_at timestamptz NOT NULL,
            CHECK (idle_expires_at <= absolute_expires_at)
        );
        CREATE INDEX user_session_user_idx ON user_session (user_id);
        CREATE INDEX user_session_expiry_idx ON user_session (absolute_expires_at);

        CREATE TABLE audit_event (
            audit_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid REFERENCES institution (institution_id),
            occurred_at    timestamptz NOT NULL DEFAULT now(),
            actor_type     text NOT NULL CHECK (actor_type IN ('user', 'machine', 'system', 'anonymous')),
            actor_id       text,
            action         text NOT NULL,
            outcome        text NOT NULL CHECK (outcome IN ('success', 'failure', 'denied')),
            target_type    text,
            target_id      text,
            request_id     text,
            details        jsonb NOT NULL DEFAULT '{}'::jsonb
        );
        CREATE INDEX audit_event_institution_time_idx ON audit_event (institution_id, occurred_at);

        CREATE FUNCTION audit_event_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_event is append-only (% blocked)', TG_OP
                USING ERRCODE = 'insufficient_privilege';
        END $$;
        CREATE TRIGGER audit_event_no_update_delete BEFORE UPDATE OR DELETE ON audit_event
            FOR EACH ROW EXECUTE FUNCTION audit_event_append_only();
        CREATE TRIGGER audit_event_no_truncate BEFORE TRUNCATE ON audit_event
            FOR EACH STATEMENT EXECUTE FUNCTION audit_event_append_only();

        CREATE TABLE outbox_event (
            outbox_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_id       uuid NOT NULL UNIQUE,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            aggregate_type text NOT NULL,
            aggregate_id   text NOT NULL,
            event_type     text NOT NULL,
            payload        jsonb NOT NULL,
            created_at     timestamptz NOT NULL DEFAULT now(),
            available_at   timestamptz NOT NULL DEFAULT now(),
            attempts       integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            leased_until   timestamptz,
            lease_owner    text,
            processed_at   timestamptz,
            quarantined_at timestamptz,
            last_error     text
        );
        CREATE INDEX outbox_event_pending_idx ON outbox_event (available_at, outbox_id)
            WHERE processed_at IS NULL AND quarantined_at IS NULL;

        CREATE FUNCTION outbox_event_notify() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('finwoven_outbox', '');
            RETURN NULL;
        END $$;
        CREATE TRIGGER outbox_event_notify AFTER INSERT ON outbox_event
            FOR EACH STATEMENT EXECUTE FUNCTION outbox_event_notify();

        CREATE TABLE job_lease (
            name         text PRIMARY KEY,
            owner        text NOT NULL,
            leased_until timestamptz NOT NULL,
            heartbeat_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE projection_checkpoint (
            projection     text PRIMARY KEY,
            last_outbox_id bigint NOT NULL DEFAULT 0,
            last_event_at  timestamptz,
            updated_at     timestamptz NOT NULL DEFAULT now()
        );
        """
    )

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
    op.execute(
        "CREATE POLICY outbox_event_dispatcher ON outbox_event FOR ALL TO finwoven_worker "
        "USING (true) WITH CHECK (true)"
    )

    op.execute(
        """
        CREATE FUNCTION auth_lookup_user(p_username text)
        RETURNS TABLE (user_id uuid, institution_id uuid, username text, display_name text,
                       role text, password_hash text, is_active boolean)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
        AS $$
            SELECT u.user_id, u.institution_id, u.username, u.display_name, u.role,
                   u.password_hash, u.is_active
            FROM app_user u WHERE u.username = lower(p_username)
        $$;

        CREATE FUNCTION auth_lookup_session(p_session_hash bytea)
        RETURNS TABLE (user_id uuid, institution_id uuid, username text, display_name text,
                       role text, is_active boolean, created_at timestamptz,
                       idle_expires_at timestamptz, absolute_expires_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
        AS $$
            SELECT s.user_id, s.institution_id, u.username, u.display_name, u.role,
                   u.is_active, s.created_at, s.idle_expires_at, s.absolute_expires_at
            FROM user_session s JOIN app_user u ON u.user_id = s.user_id
            WHERE s.session_hash = p_session_hash
        $$;

        CREATE FUNCTION auth_record_event(p_institution_id uuid, p_actor_type text,
                                          p_actor_id text, p_action text, p_outcome text,
                                          p_request_id text, p_details jsonb)
        RETURNS void
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
        AS $$
            INSERT INTO audit_event (institution_id, actor_type, actor_id, action, outcome,
                                     request_id, details)
            SELECT p_institution_id, p_actor_type, p_actor_id, p_action, p_outcome,
                   p_request_id, coalesce(p_details, '{}'::jsonb)
            WHERE p_action LIKE 'auth.%'
        $$;

        REVOKE ALL ON FUNCTION auth_lookup_user(text) FROM PUBLIC;
        REVOKE ALL ON FUNCTION auth_lookup_session(bytea) FROM PUBLIC;
        REVOKE ALL ON FUNCTION auth_record_event(uuid, text, text, text, text, text, jsonb)
            FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION auth_lookup_user(text) TO finwoven_app;
        GRANT EXECUTE ON FUNCTION auth_lookup_session(bytea) TO finwoven_app;
        GRANT EXECUTE ON FUNCTION auth_record_event(uuid, text, text, text, text, text, jsonb)
            TO finwoven_app;

        GRANT SELECT ON schema_info TO finwoven_app, finwoven_worker;
        GRANT SELECT ON institution TO finwoven_app, finwoven_worker;
        GRANT SELECT ON app_user TO finwoven_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON user_session TO finwoven_app;
        GRANT SELECT, INSERT ON audit_event TO finwoven_app, finwoven_worker;
        GRANT SELECT, INSERT ON outbox_event TO finwoven_app;
        GRANT SELECT, INSERT, UPDATE ON outbox_event TO finwoven_worker;
        GRANT SELECT, INSERT, UPDATE, DELETE ON job_lease, projection_checkpoint TO finwoven_worker;
        GRANT SELECT ON job_lease, projection_checkpoint TO finwoven_app;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS auth_record_event(uuid, text, text, text, text, text, jsonb);
        DROP FUNCTION IF EXISTS auth_lookup_session(bytea);
        DROP FUNCTION IF EXISTS auth_lookup_user(text);
        DROP TABLE IF EXISTS projection_checkpoint;
        DROP TABLE IF EXISTS job_lease;
        DROP TABLE IF EXISTS outbox_event;
        DROP FUNCTION IF EXISTS outbox_event_notify();
        DROP TABLE IF EXISTS audit_event;
        DROP FUNCTION IF EXISTS audit_event_append_only();
        DROP TABLE IF EXISTS user_session;
        DROP TABLE IF EXISTS app_user;
        DROP TABLE IF EXISTS institution;
        DROP TABLE IF EXISTS schema_info;
        DROP FUNCTION IF EXISTS finwoven_current_institution();
        """
    )
