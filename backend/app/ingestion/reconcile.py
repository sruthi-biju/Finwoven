"""Source reconciliation (Phase 1 exit criterion; docs/plans/phase1-plan.md checks 1-8).

`reconcile()` runs read-only against one institution's canonical model (any role that can read
it; RLS scopes it). It reports facts about the data, never fixes them:

1 completeness   every landed record is loaded, rejected with an issue, superseded, or held
                 on an identity review case
2 balances       ledger balance = opening balance + posted transactions, per source snapshot
3 loans          schedule principal = loan principal; repaid principal <= principal; closed
                 loans fully repaid
4 deposits       matured deposits paid out at the value the terms imply, and closed
5 time           no overlapping current valid intervals for any bitemporal fact key
6 references     every account has a current primary holder; linked records use verified IDs
8 currency       nothing combines amounts of different currencies

Check 7 (injected defects found) needs simulator ground truth and lives in
app.devtools.reconcile (finwoven_migrator only).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import psycopg

from app.core.finance import deposit_maturity_minor
from app.ingestion.landing import set_scope

BITEMPORAL_KEYS = {
    "rm_assignment": ("party_id",),
    "financial_profile_fact": ("party_id", "fact_type"),
    "ownership_assertion": ("subject_party_id", "object_party_id", "relation"),
    "account_holder": ("account_id", "party_id"),
    "deposit_terms": ("account_id",),
    "loan_terms": ("loan_id",),
    "card_limit": ("card_id",),
    "wealth_holding": ("holding_key",),
    "insurance_policy": ("policy_key",),
}


@dataclass
class Check:
    name: str
    checked: int = 0
    breaks: int = 0
    examples: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.breaks == 0

    def add_break(self, example: str) -> None:
        self.breaks += 1
        if len(self.examples) < 10:
            self.examples.append(example)


@dataclass
class Report:
    institution_id: uuid.UUID
    checks: list[Check]
    balance_breaks: set[str] = field(default_factory=set)  # account keys
    deposit_breaks: set[str] = field(default_factory=set)  # account keys

    def as_dict(self) -> dict[str, Any]:
        return {
            c.name: {"checked": c.checked, "breaks": c.breaks, "examples": c.examples}
            for c in self.checks
        }


def _completeness(conn: psycopg.Connection) -> Check:
    check = Check("1 completeness")
    for system, status, count in conn.execute(
        "SELECT source_system, ingest_status, count(*) FROM source_record GROUP BY 1, 2"
    ):
        check.checked += int(count)
        if status == "received":
            check.breaks += int(count)
            check.examples.append(f"{system}: {count} not processed")
    for (count,) in conn.execute(
        "SELECT count(*) FROM source_record s WHERE s.ingest_status = 'rejected'"
        " AND NOT EXISTS (SELECT 1 FROM data_quality_issue d"
        "  WHERE d.source_record_pk = s.source_record_pk AND d.severity <> 'info')"
    ):
        if count:
            check.breaks += int(count)
            check.examples.append(f"{count} rejected without an issue")
    for (count,) in conn.execute(
        "SELECT count(*) FROM source_record s WHERE s.ingest_status = 'held'"
        " AND NOT EXISTS (SELECT 1 FROM identity_case_record r JOIN identity_review_case c"
        "  ON c.institution_id = r.institution_id AND c.case_id = r.case_id"
        "  WHERE r.source_record_pk = s.source_record_pk AND c.status IN ('open', 'approved'))"
    ):
        if count:
            check.breaks += int(count)
            check.examples.append(f"{count} held without an open review case")
    return check


def _balances(conn: psycopg.Connection, report: Report) -> Check:
    check = Check("2 balances")
    rows = conn.execute(
        """
        SELECT a.account_key, b.as_of, b.ledger_balance_minor,
               a.opening_balance_minor + coalesce((
                   SELECT sum(t.amount_minor) FROM txn t
                   WHERE t.account_id = a.account_id AND t.system_to IS NULL
                     AND t.value_date <= b.as_of), 0) AS computed
        FROM account_balance_snapshot b
        JOIN account a ON a.account_id = b.account_id
        WHERE b.system_to IS NULL
        """
    ).fetchall()
    for key, as_of, reported, computed in rows:
        check.checked += 1
        if int(reported) != int(computed):
            check.add_break(f"{key} as of {as_of}: source {reported}, ledger {computed}")
            report.balance_breaks.add(key)
    return check


def _loans(conn: psycopg.Connection) -> Check:
    check = Check("3 loans")
    rows = conn.execute(
        """
        SELECT l.loan_key, l.status, t.principal_minor,
               (SELECT coalesce(sum(s.principal_minor), 0) FROM loan_schedule_item s
                 WHERE s.loan_id = l.loan_id AND s.system_to IS NULL),
               (SELECT count(*) FROM loan_schedule_item s
                 WHERE s.loan_id = l.loan_id AND s.system_to IS NULL),
               t.tenor_months,
               (SELECT coalesce(sum(r.principal_minor), 0) FROM loan_repayment r
                 WHERE r.loan_id = l.loan_id AND r.system_to IS NULL),
               (SELECT max(r.installment_no) FROM loan_repayment r
                 WHERE r.loan_id = l.loan_id AND r.system_to IS NULL)
        FROM loan l
        JOIN loan_terms t ON t.loan_id = l.loan_id AND t.system_to IS NULL AND t.valid_to IS NULL
        """
    ).fetchall()
    for key, status, principal, scheduled, items, tenor, repaid, last in rows:
        check.checked += 1
        if items == tenor and int(scheduled) != int(principal):
            check.add_break(f"{key}: schedule principal {scheduled} != principal {principal}")
        if int(repaid) > int(principal):
            check.add_break(f"{key}: repaid {repaid} exceeds principal {principal}")
        # Repayments before the source's history window are not sent, so payoff is checked
        # through the final instalment rather than by summing all repayments.
        if status == "closed" and items == tenor and last != tenor:
            check.add_break(f"{key}: closed but final instalment {tenor} not repaid")
    return check


def _deposits(conn: psycopg.Connection, as_of: date, report: Report) -> Check:
    check = Check("4 deposits")
    rows = conn.execute(
        """
        SELECT a.account_key, a.status, d.principal_minor, d.rate_bps, d.start_date,
               d.maturity_date, d.compounding,
               (SELECT sum(-t.amount_minor) FROM txn t WHERE t.account_id = a.account_id
                 AND t.system_to IS NULL AND t.category = 'deposit_maturity')
        FROM deposit_terms d JOIN account a ON a.account_id = d.account_id
        WHERE d.system_to IS NULL AND d.valid_to IS NULL AND d.maturity_date < %s
        """,
        (as_of,),
    ).fetchall()
    for key, status, principal, rate, start, maturity, compounding, paid in rows:
        check.checked += 1
        expected = deposit_maturity_minor(int(principal), int(rate), start, maturity, compounding)
        before = check.breaks
        if paid is None:
            check.add_break(f"{key}: matured {maturity} but no payout")
        elif int(paid) != expected:
            check.add_break(f"{key}: paid {paid}, terms imply {expected}")
        if status != "closed":
            check.add_break(f"{key}: matured {maturity} but account is {status}")
        if check.breaks > before:
            report.deposit_breaks.add(key)
    return check


def _time(conn: psycopg.Connection) -> Check:
    check = Check("5 time")
    for table, keys in BITEMPORAL_KEYS.items():
        join = " AND ".join(f"a.{k} = b.{k}" for k in keys)
        (count,) = conn.execute(  # type: ignore[misc]
            f"SELECT count(*) FROM {table} a JOIN {table} b ON {join}"  # noqa: S608 - fixed names
            " AND a.version_id < b.version_id"
            " AND a.system_to IS NULL AND b.system_to IS NULL"
            " AND daterange(a.valid_from, a.valid_to, '[)')"
            " && daterange(b.valid_from, b.valid_to, '[)')"
        ).fetchone()
        (rows,) = conn.execute(  # type: ignore[misc]
            f"SELECT count(*) FROM {table} WHERE system_to IS NULL"  # noqa: S608 - fixed names
        ).fetchone()
        check.checked += int(rows)
        if count:
            check.add_break(f"{table}: {count} overlapping current versions")
            check.breaks += int(count) - 1
    return check


def _references(conn: psycopg.Connection) -> Check:
    check = Check("6 references")
    for key, holders in conn.execute(
        """
        SELECT a.account_key, (SELECT count(*) FROM account_holder h
            WHERE h.account_id = a.account_id AND h.system_to IS NULL AND h.role = 'primary')
        FROM account a
        """
    ):
        check.checked += 1
        if holders == 0:
            check.add_break(f"{key}: no current primary holder")
    links = {
        "loan": ("borrower_party_id", "loans", "borrower_source_key"),
        "card": ("cardholder_party_id", "cards", "cardholder_source_key"),
        "complaint": ("party_id", "complaints", "complainant_source_key"),
    }
    for table, (party_col, system, payload_key) in links.items():
        (bad,) = conn.execute(  # type: ignore[misc]
            f"""
            SELECT count(*) FROM {table} x
            JOIN source_record s ON s.institution_id = x.institution_id
             AND s.source_system = x.source_system AND s.source_record_id = x.source_record_id
             AND s.source_version = x.source_version
            WHERE NOT EXISTS (
                SELECT 1 FROM party_identifier i WHERE i.id_source_system = %s
                 AND i.source_party_key = s.payload->>%s AND i.party_id = x.{party_col}
                 AND i.verified AND i.system_to IS NULL)
            """,  # noqa: S608 - fixed names
            (system, payload_key),
        ).fetchone()
        check.checked += 1
        if bad:
            check.add_break(f"{table}: {bad} linked without a verified identifier")
    return check


def _currency(conn: psycopg.Connection) -> Check:
    check = Check("8 currency")
    pairs = {
        "transactions": "SELECT count(*), count(*) FILTER (WHERE t.currency <> a.currency)"
        " FROM txn t JOIN account a USING (account_id) WHERE t.system_to IS NULL",
        "balance snapshots": "SELECT count(*), count(*) FILTER (WHERE b.currency <> a.currency)"
        " FROM account_balance_snapshot b JOIN account a USING (account_id)"
        " WHERE b.system_to IS NULL",
        "loan schedule": "SELECT count(*), count(*) FILTER (WHERE s.currency <> t.currency)"
        " FROM loan_schedule_item s JOIN loan_terms t ON t.loan_id = s.loan_id"
        " AND t.system_to IS NULL AND t.valid_to IS NULL WHERE s.system_to IS NULL",
        "loan repayments": "SELECT count(*), count(*) FILTER (WHERE r.currency <> t.currency)"
        " FROM loan_repayment r JOIN loan_terms t ON t.loan_id = r.loan_id"
        " AND t.system_to IS NULL AND t.valid_to IS NULL WHERE r.system_to IS NULL",
        "card statements": "SELECT count(*), count(*) FILTER (WHERE s.currency <> c.currency)"
        " FROM card_statement s JOIN card c USING (card_id) WHERE s.system_to IS NULL",
    }
    for name, query in pairs.items():
        total, mismatched = conn.execute(query).fetchone()  # type: ignore[misc]
        check.checked += int(total)
        if mismatched:
            check.add_break(f"{name}: {mismatched} in a different currency")
            check.breaks += int(mismatched) - 1
    return check


def reconcile(conn: psycopg.Connection, institution_id: uuid.UUID, as_of: date) -> Report:
    """Read-only checks in one transaction (consistent snapshot)."""
    report = Report(institution_id, [])
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        set_scope(conn, institution_id)
        report.checks = [
            _completeness(conn),
            _balances(conn, report),
            _loans(conn),
            _deposits(conn, as_of, report),
            _time(conn),
            _references(conn),
            _currency(conn),
        ]
    return report
