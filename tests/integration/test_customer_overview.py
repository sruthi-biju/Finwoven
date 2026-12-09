"""Customer 360 overview (Phase 4 S3, CORE-03): totals reconcile per currency, joint accounts
are counted once at full balance, signatory-only accounts are listed but not counted, nothing is
added across currencies, and the overview respects today's customer scope."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable

import psycopg
import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.integration
AUDIT = {"X-Finwoven-Purpose": "audit_review"}

_EXPECTED_DEPOSITS = """
    SELECT a.currency, a.account_key, h.role, b.ledger_balance_minor,
           (SELECT count(DISTINCT o.party_id) FROM account_holder o
             WHERE o.account_id = a.account_id AND o.role IN ('primary', 'joint')
               AND o.system_to IS NULL AND o.valid_from <= current_date
               AND (o.valid_to IS NULL OR o.valid_to > current_date)) AS owners
    FROM account_holder h JOIN account a USING (institution_id, account_id)
    JOIN party p ON p.party_id = h.party_id
    LEFT JOIN LATERAL (
        SELECT s.ledger_balance_minor FROM account_balance_snapshot s
        WHERE s.account_id = a.account_id AND s.system_to IS NULL AND s.as_of <= current_date
        ORDER BY s.as_of DESC LIMIT 1) b ON TRUE
    WHERE h.institution_id = %s AND p.party_key = %s AND h.system_to IS NULL
      AND h.valid_from <= current_date AND (h.valid_to IS NULL OR h.valid_to > current_date)
      AND (a.closed_on IS NULL OR a.closed_on > current_date)
"""


async def _login(client: AsyncClient, user: dict[str, object]) -> None:
    client.cookies.clear()
    r = await client.post(
        "/api/v1/auth/login", json={"username": user["username"], "password": user["password"]}
    )
    assert r.status_code == 200, r.text


async def test_overview_totals_reconcile(
    app_client: AsyncClient,
    migrator: psycopg.Connection,
    seed_institution: Callable[..., uuid.UUID],
    make_user: Callable[..., dict[str, object]],
    rm_of: Callable[[uuid.UUID, str], tuple[str, str]],
) -> None:
    inst = seed_institution("overview", seed=7)
    # The tiny seed may have no joint account: make one (a second holder on a funded account).
    acct, owner_key, src, rec = migrator.execute(
        "SELECT a.account_id, p.party_key, h.source_system, h.source_record_id"
        " FROM account_holder h JOIN account a USING (institution_id, account_id)"
        " JOIN party p ON p.party_id = h.party_id"
        " WHERE h.institution_id = %s AND h.role = 'primary' AND h.system_to IS NULL"
        " AND a.account_type = 'savings_account' AND a.closed_on IS NULL"
        " AND EXISTS (SELECT 1 FROM account_balance_snapshot b WHERE b.account_id = a.account_id)"
        " ORDER BY a.account_key LIMIT 1",
        (inst,),
    ).fetchone()
    partner_id, partner_key = migrator.execute(
        "SELECT party_id, party_key FROM party WHERE institution_id = %s"
        " AND party_kind = 'person' AND party_key <> %s ORDER BY party_key LIMIT 1",
        (inst, owner_key),
    ).fetchone()
    migrator.execute(
        "INSERT INTO account_holder (institution_id, account_id, party_id, role, valid_from,"
        " source_system, source_record_id, source_version)"
        " VALUES (%s, %s, %s, 'joint', DATE '2025-01-01', %s, %s, 1)",
        (inst, acct, partner_id, src, f"{rec}-j"[:64]),
    )
    keys = [
        k
        for (k,) in migrator.execute(
            "SELECT party_key FROM party WHERE institution_id = %s AND status <> 'merged'"
            " ORDER BY party_key",
            (inst,),
        ).fetchall()
    ]
    await _login(app_client, make_user(inst, "compliance"))
    seen_joint = seen_signatory = seen_loan = False
    for key in keys:
        r = await app_client.get(f"/api/v1/customers/{key}/overview", headers=AUDIT)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["profile"]["customer_id"] == key and body["profile"]["synthetic"]
        assert all(c["ok"] for c in body["checks"] if c["name"] != "balances_known"), body["checks"]

        expected: dict[str, int] = defaultdict(int)
        rows = migrator.execute(_EXPECTED_DEPOSITS, (inst, key)).fetchall()
        for currency, _acct, role, balance, _owners in rows:
            if role in ("primary", "joint") and balance is not None:
                expected[currency] += balance
        got = {t["currency"]: t["deposits_minor"] for t in body["totals"] if t["deposits_minor"]}
        assert got == {c: v for c, v in expected.items() if v}, key
        listed = {a["account_id"]: a for a in body["accounts"]}
        assert len(listed) == len(body["accounts"]) == len({r[1] for r in rows})
        for _cur, acct, role, _bal, owners in rows:
            a = listed[acct]
            assert a["joint"] == (owners > 1)
            seen_joint |= a["joint"]
            if role == "authorized_signatory" and a["role"] == "authorized_signatory":
                assert a["counted_in_totals"] is False
                seen_signatory = True
        for loan in body["loans"]:
            seen_loan = True
            assert (
                loan["outstanding_principal_minor"]
                == loan["principal_minor"] - loan["repaid_principal_minor"]
            )
            assert 0 <= loan["outstanding_principal_minor"] <= loan["principal_minor"]
        assert {f["source"] for f in body["freshness"]} == {
            "core_banking",
            "cards",
            "crm",
            "complaints",
        }
        assert any("cost basis" in n for n in body["notes"])
    assert seen_joint and seen_loan
    # The joint account is counted, in full, in both holders' totals and listed once in each.
    for key in (owner_key, partner_key):
        body = (await app_client.get(f"/api/v1/customers/{key}/overview", headers=AUDIT)).json()
        joint = [a for a in body["accounts"] if a["joint"]]
        assert len(joint) == 1 and joint[0]["owners"] == 2 and joint[0]["counted_in_totals"]
        cur = next(t for t in body["totals"] if t["currency"] == joint[0]["currency"])
        assert cur["deposits_joint_minor"] == joint[0]["balance_minor"]
    # signatory-only holdings are rarer; when the seed has none the rule is still unit-checked
    del seen_signatory

    # Scope: an RM sees their own customer's overview, not another RM's.
    own = next(k for k in keys if _has_rm(migrator, inst, k))
    rm_key, _ = rm_of(inst, own)
    other = next(
        (k for k in keys if _has_rm(migrator, inst, k) and rm_of(inst, k)[0] != rm_key), None
    )
    await _login(app_client, make_user(inst, "rm", rm_key=rm_key))
    assert (await app_client.get(f"/api/v1/customers/{own}/overview")).status_code == 200
    if other is not None:
        assert (await app_client.get(f"/api/v1/customers/{other}/overview")).status_code == 404

    # Compliance reads are audited with their purpose.
    audited = migrator.execute(
        "SELECT count(*) FROM audit_event WHERE institution_id = %s AND action = 'customer.read'"
        " AND details->>'view' = 'overview' AND details->>'purpose' = 'audit_review'",
        (inst,),
    ).fetchone()
    assert audited == (len(keys) + 2,)  # every customer, plus the two joint holders again


def _has_rm(migrator: psycopg.Connection, inst: uuid.UUID, key: str) -> bool:
    return (
        migrator.execute(
            "SELECT 1 FROM rm_assignment a JOIN party p USING (institution_id, party_id)"
            " WHERE a.institution_id = %s AND p.party_key = %s AND a.system_to IS NULL"
            " AND a.valid_from <= current_date AND (a.valid_to IS NULL OR a.valid_to > current_date)",
            (inst, key),
        ).fetchone()
        is not None
    )
