"""Model gateway spend ledger (ADR-052, decision D18; owner request 2026-12-09).

- llm_usage: one row per call to the optional model gateway: model id, purpose (assistant or the
  connection check), status (reserved, settled, failed, refused_cap), the worst-case reservation
  and the cost counted against the cap, in integer micro-dollars, plus token counts. No prompt,
  answer, question, customer id or key is stored.
- Installation-wide (one key, one credit), like job_lease: no institution_id and no RLS. The app
  role inserts, reads, and may only update the settlement columns; nobody deletes.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE llm_usage (
            usage_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            occurred_at         timestamptz NOT NULL DEFAULT now(),
            settled_at          timestamptz,
            model               text NOT NULL CHECK (length(model) BETWEEN 1 AND 120),
            purpose             text NOT NULL CHECK (purpose IN ('assistant', 'check')),
            status              text NOT NULL
                CHECK (status IN ('reserved', 'settled', 'failed', 'refused_cap')),
            reserved_micro_usd  bigint NOT NULL CHECK (reserved_micro_usd >= 0),
            cost_micro_usd      bigint NOT NULL CHECK (cost_micro_usd >= 0),
            input_tokens        integer CHECK (input_tokens >= 0),
            output_tokens       integer CHECK (output_tokens >= 0),
            error_kind          text CHECK (error_kind ~ '^[a-z_]{1,30}$')
        );
        CREATE INDEX llm_usage_time ON llm_usage (occurred_at);
        GRANT SELECT, INSERT ON llm_usage TO finwoven_app;
        GRANT UPDATE (status, cost_micro_usd, input_tokens, output_tokens, error_kind, settled_at)
            ON llm_usage TO finwoven_app;
        GRANT SELECT ON llm_usage TO finwoven_worker;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS llm_usage")
