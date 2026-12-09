"""Reads one party's current state from the canonical model for projection (worker role, RLS
scoped to the event's institution). Current = latest system version whose valid interval
contains today. Transactions stay in PostgreSQL; the graph gets holdings and relationships only
(handbook §4)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import current_version, tenant_transaction

# Fixed SQL: the f-strings interpolate only current_version() of constant aliases.
QUERIES: dict[str, str] = {
    "accounts": f"""
        SELECT a.account_id::text AS id, a.account_key AS key, a.account_type AS type,
               a.currency, a.status, a.opened_on AS opened_on, a.product_code, h.role,
               h.valid_from
        FROM account_holder h JOIN account a USING (account_id)
        WHERE h.party_id = ANY(:party_ids) AND {current_version("h")}
        ORDER BY a.account_key
    """,  # noqa: S608 - constant aliases only
    "loans": """
        SELECT l.loan_id::text AS id, l.loan_key AS key, l.loan_type AS type, t.currency,
               l.status, t.disbursed_on AS opened_on, l.product_code, 'borrower' AS role,
               t.disbursed_on AS valid_from
        FROM loan l JOIN loan_terms t ON t.loan_id = l.loan_id AND t.system_to IS NULL
             AND t.valid_to IS NULL
        WHERE l.borrower_party_id = ANY(:party_ids)
        ORDER BY l.loan_key
    """,
    "cards": """
        SELECT c.card_id::text AS id, c.card_key AS key, c.card_type AS type, c.currency,
               c.status, c.issued_on AS opened_on, c.product_code, 'cardholder' AS role,
               c.issued_on AS valid_from
        FROM card c WHERE c.cardholder_party_id = ANY(:party_ids) ORDER BY c.card_key
    """,
    "policies": f"""
        SELECT p.policy_key AS id, p.policy_key AS key, p.policy_type AS type, p.currency,
               p.status, p.start_date AS opened_on, NULL AS product_code,
               'policyholder' AS role, p.valid_from
        FROM insurance_policy p
        WHERE p.policyholder_party_id = ANY(:party_ids) AND {current_version("p")}
        ORDER BY p.policy_key
    """,  # noqa: S608 - constant aliases only
    "holdings": f"""
        SELECT w.holding_key AS id, w.holding_key AS key, w.instrument_type AS type,
               w.currency, 'active' AS status, w.valid_from AS opened_on, NULL AS product_code,
               'investor' AS role, w.valid_from, w.instrument_ref
        FROM wealth_holding w WHERE w.investor_party_id = ANY(:party_ids) AND {current_version("w")}
        ORDER BY w.holding_key
    """,  # noqa: S608 - constant aliases only
    "complaints": """
        SELECT c.complaint_id::text AS id, c.complaint_key AS key, c.category AS type,
               c.severity, c.opened_at::date AS opened_on,
               (SELECT e.status FROM complaint_status_event e
                 WHERE e.complaint_id = c.complaint_id AND e.system_to IS NULL
                 ORDER BY e.status_at DESC LIMIT 1) AS status
        FROM complaint c WHERE c.party_id = ANY(:party_ids) ORDER BY c.complaint_key
    """,
    "managers": f"""
        SELECT r.rm_id::text AS id, r.rm_key AS key, r.display_name, a.valid_from
        FROM rm_assignment a JOIN relationship_manager r USING (rm_id)
        WHERE a.party_id = ANY(:party_ids) AND {current_version("a")}
    """,  # noqa: S608 - constant aliases only
    "relations": f"""
        SELECT o.party_id::text AS id, o.party_key AS key, o.display_name AS name,
               o.party_kind AS kind, a.relation, a.share_bps, a.valid_from
        FROM ownership_assertion a JOIN party o ON o.party_id = a.object_party_id
        WHERE a.subject_party_id = ANY(:party_ids) AND a.verification_status = 'verified'
          AND {current_version("a")}
        ORDER BY o.party_key, a.relation
    """,  # noqa: S608 - constant aliases only
}


def _plain(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()[:10]
    return value


LISTS = (*QUERIES, "merged_into")


async def read_party(
    engine: AsyncEngine, institution_id: UUID, party_id: UUID
) -> dict[str, Any] | None:
    """Current projection state of one party. A survivor of merges also shows the holdings of
    the parties merged into it (read-time, nothing copied); a merged party shows only its
    MERGED_INTO link."""
    async with tenant_transaction(engine, institution_id) as conn:
        row = (
            (
                await conn.execute(
                    text(
                        "SELECT party_id::text AS id, party_key AS key, party_kind AS kind,"
                        " display_name, segment, status, merged_into_party_id"
                        " FROM party WHERE party_id = :party_id"
                    ),
                    {"party_id": party_id},
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        party = dict(row)
        merged_into = party.pop("merged_into_party_id")
        state: dict[str, Any] = {"party": party, **{name: [] for name in LISTS}}
        if merged_into is not None:
            target = (
                (
                    await conn.execute(
                        text(
                            "SELECT party_id::text AS id, party_key AS key,"
                            " display_name AS name, party_kind AS kind"
                            " FROM party WHERE party_id = :id"
                        ),
                        {"id": merged_into},
                    )
                )
                .mappings()
                .one()
            )
            state["merged_into"] = [dict(target)]
            return state
        ids = [party_id] + [
            r[0]
            for r in await conn.execute(
                text(
                    "SELECT merged_party_id FROM party_merge"
                    " WHERE survivor_party_id = :party_id AND system_to IS NULL"
                ),
                {"party_id": party_id},
            )
        ]
        for name, query in QUERIES.items():
            result = await conn.execute(text(query), {"party_ids": ids})
            state[name] = [{k: _plain(v) for k, v in r.items()} for r in result.mappings()]
    return state
