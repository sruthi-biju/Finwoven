"""Reads one party's canonical state for projection (worker role, RLS scoped to the event's
institution). Transactions stay in PostgreSQL; the graph gets holdings, relationships and
profile facts only (handbook §4).

Versioned projection (Phase 2 S5, handbook §5): every version of a versioned relationship is
returned with its valid interval `[valid_from, valid_to)` (dates) and system interval
`[system_from, system_to)` (UTC timestamps), so the graph can answer "as of valid date V, as
known at K". Entities that are not versioned (loan, card, complaint) get one interval: valid from
their opening date, known from `first_known_at`. Node attributes (status, type) are current
values; only relationships and profile facts are historical.

Merges are projected as MERGED_INTO relationships with the merge's system interval; each party
keeps its own holdings and a reader expands a survivor through MERGED_INTO at the time asked.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import tenant_transaction

# Fixed SQL, no interpolation of input.
QUERIES: dict[str, str] = {
    "accounts": """
        SELECT a.account_id::text AS id, a.account_key AS key, a.account_type AS type,
               a.currency, a.status, a.opened_on AS opened_on, a.product_code, h.role,
               h.version_id, h.valid_from, h.valid_to, h.system_from, h.system_to
        FROM account_holder h JOIN account a USING (account_id)
        WHERE h.party_id = :party_id
        ORDER BY a.account_key, h.system_from, h.valid_from
    """,
    "loans": """
        SELECT l.loan_id::text AS id, l.loan_key AS key, l.loan_type AS type, t.currency,
               l.status, t.disbursed_on AS opened_on, l.product_code, 'borrower' AS role,
               NULL::bigint AS version_id, t.disbursed_on AS valid_from, NULL::date AS valid_to,
               l.first_known_at AS system_from, NULL::timestamptz AS system_to
        FROM loan l
        JOIN LATERAL (SELECT currency, disbursed_on FROM loan_terms t
                      WHERE t.loan_id = l.loan_id ORDER BY t.system_from DESC, t.valid_from DESC
                      LIMIT 1) t ON true
        WHERE l.borrower_party_id = :party_id
        ORDER BY l.loan_key
    """,
    "cards": """
        SELECT c.card_id::text AS id, c.card_key AS key, c.card_type AS type, c.currency,
               c.status, c.issued_on AS opened_on, c.product_code, 'cardholder' AS role,
               NULL::bigint AS version_id, c.issued_on AS valid_from, NULL::date AS valid_to,
               c.first_known_at AS system_from, NULL::timestamptz AS system_to
        FROM card c WHERE c.cardholder_party_id = :party_id ORDER BY c.card_key
    """,
    "policies": """
        SELECT p.policy_key AS id, p.policy_key AS key, p.policy_type AS type, p.currency,
               p.status, p.start_date AS opened_on, NULL AS product_code,
               'policyholder' AS role,
               p.version_id, p.valid_from, p.valid_to, p.system_from, p.system_to
        FROM insurance_policy p
        WHERE p.policyholder_party_id = :party_id
        ORDER BY p.policy_key, p.system_from, p.valid_from
    """,
    "holdings": """
        SELECT w.holding_key AS id, w.holding_key AS key, w.instrument_type AS type,
               w.currency, 'active' AS status, w.valid_from AS opened_on, NULL AS product_code,
               'investor' AS role, w.instrument_ref,
               w.version_id, w.valid_from, w.valid_to, w.system_from, w.system_to
        FROM wealth_holding w WHERE w.investor_party_id = :party_id
        ORDER BY w.holding_key, w.system_from, w.valid_from
    """,
    "complaints": """
        SELECT c.complaint_id::text AS id, c.complaint_key AS key, c.category AS type,
               c.severity, c.opened_at::date AS opened_on,
               (SELECT e.status FROM complaint_status_event e
                 WHERE e.complaint_id = c.complaint_id AND e.system_to IS NULL
                 ORDER BY e.status_at DESC LIMIT 1) AS status,
               NULL::bigint AS version_id, c.opened_at::date AS valid_from,
               NULL::date AS valid_to, c.first_known_at AS system_from,
               NULL::timestamptz AS system_to
        FROM complaint c WHERE c.party_id = :party_id ORDER BY c.complaint_key
    """,
    "managers": """
        SELECT r.rm_id::text AS id, r.rm_key AS key, r.display_name,
               a.version_id, a.valid_from, a.valid_to, a.system_from, a.system_to
        FROM rm_assignment a JOIN relationship_manager r USING (rm_id)
        WHERE a.party_id = :party_id
        ORDER BY r.rm_key, a.system_from, a.valid_from
    """,
    # Only verified assertions are facts (ontology v0); unverified ones stay in PostgreSQL.
    "relations": """
        SELECT o.party_id::text AS id, o.party_key AS key, o.display_name AS name,
               o.party_kind AS kind, a.relation, a.share_bps,
               a.version_id, a.valid_from, a.valid_to, a.system_from, a.system_to
        FROM ownership_assertion a JOIN party o ON o.party_id = a.object_party_id
        WHERE a.subject_party_id = :party_id AND a.verification_status = 'verified'
        ORDER BY o.party_key, a.relation, a.system_from, a.valid_from
    """,
    "profile_facts": """
        SELECT f.version_id, f.fact_key AS key, f.fact_type AS type, f.amount_minor,
               f.currency, f.verification_status,
               f.valid_from, f.valid_to, f.system_from, f.system_to
        FROM financial_profile_fact f WHERE f.party_id = :party_id
        ORDER BY f.fact_type, f.system_from, f.valid_from
    """,
    # Declared interest (wealth 5C): each reaction is a version from the day it was recorded
    # until the next reaction to the same sector (system time = when it was recorded). Empty
    # when wealth is off. Suitability never reads this.
    "interests": """
        SELECT f.feedback_id AS version_id, f.sector_key AS key, s.name, f.response, f.aspect,
               f.recorded_at::date AS valid_from, NULL::date AS valid_to,
               f.recorded_at AS system_from,
               lead(f.recorded_at) OVER (PARTITION BY f.sector_key
                                         ORDER BY f.recorded_at, f.feedback_id) AS system_to
        FROM interest_feedback f JOIN sector s
          ON s.institution_id = f.institution_id AND s.sector_key = f.sector_key
        WHERE f.party_id = :party_id
        ORDER BY f.sector_key, f.recorded_at, f.feedback_id
    """,
    # Investor goals (wealth 5A): every bitemporal version, like profile facts. Empty when
    # wealth is off.
    "goals": """
        SELECT g.version_id, g.goal_key AS key, g.label, g.kind AS type,
               g.target_amount_minor AS amount_minor, g.currency, g.target_date, g.status,
               g.valid_from, g.valid_to, g.system_from, g.system_to
        FROM investor_goal g WHERE g.party_id = :party_id
        ORDER BY g.goal_key, g.system_from, g.valid_from
    """,
    # RM plans (wealth 5E): one node per plan from the day it was made; its current status is
    # a node property (status changes are audited in PostgreSQL). `goal_version` is the goal
    # version the plan was built on, for ADDRESSES_GOAL.
    "plans": """
        SELECT w.plan_id AS version_id, 'plan-' || w.plan_id AS key, w.goal_key, w.status,
               (w.fingerprint ->> 'goal_version')::bigint AS goal_version,
               w.created_at::date AS valid_from, NULL::date AS valid_to,
               w.created_at AS system_from, NULL::timestamptz AS system_to
        FROM wealth_plan w WHERE w.party_id = :party_id
        ORDER BY w.created_at, w.plan_id
    """,
    # Merge lineage: merges have system time only (a merge is a decision, not a business fact).
    "merged_into": """
        SELECT s.party_id::text AS id, s.party_key AS key, s.display_name AS name,
               s.party_kind AS kind, m.merge_id AS version_id,
               NULL::date AS valid_from, NULL::date AS valid_to, m.system_from, m.system_to
        FROM party_merge m JOIN party s ON s.party_id = m.survivor_party_id
        WHERE m.merged_party_id = :party_id
        ORDER BY m.system_from
    """,
}


def _plain(value: Any) -> Any:
    """JSON-friendly values for the Neo4j driver: dates as YYYY-MM-DD, timestamps as ISO 8601
    with offset (the write queries convert them with date() and datetime())."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


LISTS = tuple(QUERIES)


async def read_party(
    engine: AsyncEngine, institution_id: UUID, party_id: UUID
) -> dict[str, Any] | None:
    """Projection state of one party: its own attributes and every version of its outgoing
    relationships."""
    async with tenant_transaction(engine, institution_id) as conn:
        row = (
            (
                await conn.execute(
                    text(
                        "SELECT party_id::text AS id, party_key AS key, party_kind AS kind,"
                        " display_name, segment, status FROM party WHERE party_id = :party_id"
                    ),
                    {"party_id": party_id},
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        state: dict[str, Any] = {"party": dict(row)}
        for name, query in QUERIES.items():
            result = await conn.execute(text(query), {"party_id": party_id})
            state[name] = [{k: _plain(v) for k, v in r.items()} for r in result.mappings()]
    return state
