"""Customer scope for users (Phase 4 S1, GOV-01, handbook §10 and §12 "RBAC + institution/customer
assignment").

- app_user.rm_key links a relationship-manager user to the RM record that customers are
  assigned to (rm_assignment). An RM sees only the customers currently assigned to that RM.
- app_user.branch_code gives a manager the branch whose RMs they supervise. A manager sees the
  customers currently assigned to any RM of that branch.
- Keys, not foreign keys: RM records arrive by ingestion and can be loaded after the user
  exists; an unknown key simply matches nothing (deny by default).
- worker_institution_ids(): a narrow SECURITY DEFINER function (like ADR-022's auth functions)
  that returns institution ids only, executable by the worker only. The worker's daily insight
  check uses it to queue each institution's customers inside that institution's own RLS scope.
  Before this, its unscoped SELECT on institution returned nothing under FORCE RLS and the
  daily refresh never ran. Institution rows themselves stay invisible across tenants.
- Compliance sees every customer of its institution, but only with a stated purpose that is
  audited; admin sees no customer data. Both are enforced in app.auth.scope.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

KEY = "~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$'"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE app_user
            ADD COLUMN rm_key text CHECK (rm_key {KEY}),
            ADD COLUMN branch_code text CHECK (branch_code {KEY}),
            ADD CONSTRAINT app_user_rm_key_role CHECK (rm_key IS NULL OR role = 'rm'),
            ADD CONSTRAINT app_user_branch_role CHECK (branch_code IS NULL OR role = 'manager');
        CREATE INDEX rm_assignment_rm_current ON rm_assignment (institution_id, rm_id)
            WHERE system_to IS NULL;
        CREATE FUNCTION worker_institution_ids() RETURNS SETOF uuid
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, public, pg_temp
            AS $$ SELECT institution_id FROM public.institution ORDER BY institution_id $$;
        REVOKE ALL ON FUNCTION worker_institution_ids() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION worker_institution_ids() TO finwoven_worker;
        """  # noqa: S608 - constant key pattern only
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS worker_institution_ids();
        DROP INDEX IF EXISTS rm_assignment_rm_current;
        ALTER TABLE app_user
            DROP CONSTRAINT IF EXISTS app_user_branch_role,
            DROP CONSTRAINT IF EXISTS app_user_rm_key_role,
            DROP COLUMN IF EXISTS branch_code,
            DROP COLUMN IF EXISTS rm_key;
        """
    )
