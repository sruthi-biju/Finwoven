"""Phase 6 S5 (GOV-02, plan choice H3): erasure of a customer's optional wealth data on request.

- erasure_request: who asked, why, and the decision. Anyone serving the customer (RM, manager) or
  compliance may ask; only a compliance user who did not ask decides (four eyes, checked here
  too). One open request per customer. Rows are kept after the erasure as its record.
- erase_wealth_data(request, decider, note): SECURITY DEFINER, the only way to delete wealth
  rows. It acts only on an open request of the caller's institution, checks the decider is a
  compliance user other than the requester, deletes the customer's fact-find, goals,
  questionnaire answers, readiness results, interests, scenarios, education records, choices,
  plans, reviews and outcomes, and stores the counts on the request. The app role has no DELETE
  grant on those tables.
- The worker may delete expired sessions (its daily retention job; before this, expired session
  rows were only removed at logout).
- Kept (legal retention, handbook §104): core banking records, decision snapshots, audit events
  and the erasure request itself.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-10
"""

from __future__ import annotations

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

# Deletion order respects foreign keys (plans before the scenarios they use).
ERASE_ORDER = (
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


def _delete(table: str) -> str:
    if table in BY_PLAN:
        where = (
            "institution_id = v_inst AND plan_id IN (SELECT plan_id FROM public.wealth_plan"
            " WHERE institution_id = v_inst AND party_id = v_party)"
        )
    else:
        where = "institution_id = v_inst AND party_id = v_party"
    # Table names come from the fixed ERASE_ORDER tuple only.
    return (
        f"DELETE FROM public.{table} WHERE {where};\n"  # noqa: S608
        "    GET DIAGNOSTICS v_n = ROW_COUNT;\n"
        f"    v_counts := v_counts || jsonb_build_object('{table}', v_n);"
    )


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE erasure_request (
            request_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            institution_id uuid NOT NULL REFERENCES institution (institution_id),
            party_id       uuid NOT NULL,
            scope          text NOT NULL DEFAULT 'wealth' CHECK (scope = 'wealth'),
            reason         text NOT NULL CHECK (length(reason) BETWEEN 1 AND 500),
            requested_by   uuid NOT NULL REFERENCES app_user (user_id),
            requested_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
            status         text NOT NULL DEFAULT 'requested'
                               CHECK (status IN ('requested', 'rejected', 'executed')),
            decided_by     uuid REFERENCES app_user (user_id),
            decided_at     timestamptz,
            decision_note  text CHECK (length(decision_note) <= 500),
            erased         jsonb CHECK (erased IS NULL OR jsonb_typeof(erased) = 'object'),
            UNIQUE (institution_id, request_id),
            CHECK (decided_by IS NULL OR decided_by <> requested_by),
            CHECK ((status = 'requested') = (decided_at IS NULL)),
            CHECK ((status = 'requested') = (decided_by IS NULL)),
            CHECK ((status = 'executed') = (erased IS NOT NULL)),
            CHECK (status <> 'rejected' OR decision_note IS NOT NULL),
            FOREIGN KEY (institution_id, party_id) REFERENCES party (institution_id, party_id)
        );
        CREATE UNIQUE INDEX erasure_request_open ON erasure_request (institution_id, party_id)
            WHERE status = 'requested';
        CREATE INDEX erasure_request_queue ON erasure_request (institution_id, requested_at)
            WHERE status = 'requested';
        ALTER TABLE erasure_request ENABLE ROW LEVEL SECURITY;
        ALTER TABLE erasure_request FORCE ROW LEVEL SECURITY;
        CREATE POLICY erasure_request_migrator ON erasure_request TO finwoven_migrator
            USING (true) WITH CHECK (true);
        CREATE POLICY erasure_request_tenant ON erasure_request TO finwoven_app, finwoven_worker
            USING (institution_id = finwoven_current_institution())
            WITH CHECK (institution_id = finwoven_current_institution());
        GRANT SELECT ON erasure_request TO finwoven_app, finwoven_worker;
        GRANT INSERT ON erasure_request TO finwoven_app;
        GRANT UPDATE (status, decided_by, decided_at, decision_note) ON erasure_request
            TO finwoven_app;
        GRANT SELECT, DELETE ON user_session TO finwoven_worker;
        """
    )
    deletes = "\n    ".join(_delete(t) for t in ERASE_ORDER)
    op.execute(
        f"""
        CREATE FUNCTION erase_wealth_data(p_request bigint, p_decider uuid, p_note text)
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
        """  # noqa: S608 - statements built from the fixed ERASE_ORDER tuple
    )


def downgrade() -> None:
    op.execute("REVOKE SELECT, DELETE ON user_session FROM finwoven_worker")
    op.execute("DROP FUNCTION IF EXISTS erase_wealth_data(bigint, uuid, text)")
    op.execute("DROP TABLE IF EXISTS erasure_request")
