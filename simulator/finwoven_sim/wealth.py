"""Synthetic wealth fact-finds (Phase 5A S4, plan choice P3).

For a share of the loaded person customers, write what an RM fact-find would record: consent,
financial facts, goals and questionnaire answers, all with source 'simulator'. Facts are derived
from the customer's own synthetic core data (salary credits, spending, loan instalments, bank
balances), so the wealth profile is coherent with Customer 360. Nothing is derived from age,
birth date, gender, name, education, occupation or segment: questionnaire answers and goals are
drawn independently of every personal attribute.

Defects are injected on purpose and recorded in sim_truth.wealth_truth so tests can check that
readiness abstains: a missing fact, a stale fact, a disputed fact, an income correction (two
system versions), a consent withdrawal, no consent at all, no questionnaire, and an unconfirmed
questionnaire. Runs as finwoven_migrator after the core load; refuses unless the database is
synthetic; a second run for the same institution is a no-op.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import psycopg
from psycopg.types.json import Jsonb

from app.core.settings import Settings
from app.devtools.seed_users import ensure_default_wealth
from app.suitability.engine import add_months
from finwoven_sim.store import assert_database_synthetic

DEFECTS: tuple[tuple[str, float], ...] = (
    ("missing_fact", 0.12),
    ("stale_fact", 0.10),
    ("disputed_fact", 0.06),
    ("income_corrected", 0.10),
    ("consent_withdrawn", 0.06),
    ("no_consent", 0.05),
    ("no_questionnaire", 0.08),
    ("questionnaire_unconfirmed", 0.06),
)
GOAL_KINDS = ("emergency_fund", "home", "education", "retirement", "wealth_creation", "other")
# Months ahead for each horizon band, so every band (and its boundaries) appears in the data.
HORIZON_MONTHS = (3, 5, 6, 24, 35, 36, 72, 119, 120, 180, 300, 360)
LOOKBACK_DAYS = 90

# What core data shows for each person, today, in one statement (INR accounts only: no FX).
OBSERVED_SQL = """
WITH held AS (
    SELECT h.party_id, a.account_id, a.account_type FROM account_holder h
    JOIN account a ON a.institution_id = h.institution_id AND a.account_id = h.account_id
    WHERE h.institution_id = %(inst)s AND h.system_to IS NULL AND h.valid_from <= %(d)s
      AND (h.valid_to IS NULL OR h.valid_to > %(d)s) AND a.currency = 'INR'
      AND (a.closed_on IS NULL OR a.closed_on > %(d)s)
),
flows AS (
    SELECT h.party_id,
           sum(t.amount_minor) FILTER (WHERE t.category = 'salary' AND t.amount_minor > 0)
               AS salary,
           -sum(t.amount_minor) FILTER (WHERE t.amount_minor < 0
               AND t.category IN ('bill_payment', 'cash', 'transfer')) AS spend
    FROM held h JOIN txn t ON t.institution_id = %(inst)s AND t.account_id = h.account_id
    WHERE t.system_to IS NULL AND t.value_date >= %(since)s AND t.value_date < %(d)s
    GROUP BY h.party_id
),
balances AS (
    SELECT h.party_id, sum(GREATEST(b.ledger_balance_minor, 0)) AS reserve
    FROM held h JOIN LATERAL (
        SELECT s.ledger_balance_minor FROM account_balance_snapshot s
        WHERE s.institution_id = %(inst)s AND s.account_id = h.account_id
          AND s.system_to IS NULL AND s.as_of <= %(d)s
        ORDER BY s.as_of DESC LIMIT 1
    ) b ON TRUE
    WHERE h.account_type IN ('savings_account', 'current_account', 'term_deposit')
    GROUP BY h.party_id
),
debt AS (
    SELECT l.borrower_party_id AS party_id, sum(lt.installment_minor) AS instalments
    FROM loan l JOIN loan_terms lt ON lt.institution_id = l.institution_id
        AND lt.loan_id = l.loan_id AND lt.system_to IS NULL AND lt.valid_from <= %(d)s
        AND (lt.valid_to IS NULL OR lt.valid_to > %(d)s) AND lt.currency = 'INR'
    WHERE l.institution_id = %(inst)s AND l.status = 'active'
    GROUP BY l.borrower_party_id
),
declared AS (
    SELECT f.party_id, f.amount_minor / 12 AS income FROM financial_profile_fact f
    WHERE f.institution_id = %(inst)s AND f.fact_type = 'annual_income'
      AND f.system_to IS NULL AND f.valid_from <= %(d)s
      AND (f.valid_to IS NULL OR f.valid_to > %(d)s) AND f.currency = 'INR'
)
SELECT p.party_id, p.party_key, f.salary, f.spend, b.reserve, d.instalments, x.income
FROM party p
LEFT JOIN flows f ON f.party_id = p.party_id
LEFT JOIN balances b ON b.party_id = p.party_id
LEFT JOIN debt d ON d.party_id = p.party_id
LEFT JOIN declared x ON x.party_id = p.party_id
WHERE p.institution_id = %(inst)s AND p.party_kind = 'person'
  AND NOT EXISTS (SELECT 1 FROM party_merge m WHERE m.institution_id = p.institution_id
                  AND m.merged_party_id = p.party_id AND m.system_to IS NULL)
ORDER BY p.party_key
"""


@dataclass
class WealthResult:
    created: bool
    profiles: int = 0
    defects: dict[str, int] = field(default_factory=dict)


@dataclass
class _Profile:
    """Rows for one customer, collected before they are written."""

    party_id: uuid.UUID
    facts: list[dict[str, Any]] = field(default_factory=list)
    corrections: list[tuple[dict[str, Any], dict[str, Any]]] = field(default_factory=list)
    consents: list[dict[str, Any]] = field(default_factory=list)
    goals: list[dict[str, Any]] = field(default_factory=list)
    response: dict[str, Any] | None = None
    defects: list[str] = field(default_factory=list)
    observed: dict[str, Any] = field(default_factory=dict)


def _money(fact: str, amount: int, start: date, status: str, note: str) -> dict[str, Any]:
    return {
        "fact_type": fact,
        "amount_minor": max(int(amount), 0),
        "currency": "INR",
        "verification_status": status,
        "valid_from": start,
        "note": note,
    }


def _answers(rng: np.random.Generator, definition: dict[str, Any]) -> dict[str, str]:
    """Answers drawn independently of any personal attribute."""
    out: dict[str, str] = {}
    for qid, q in definition["questions"].items():
        options = sorted(q["options"])
        out[qid] = options[int(rng.integers(0, len(options)))]
    return out


def _build(
    rng: np.random.Generator, row: Any, as_of: date, definition: dict[str, Any]
) -> _Profile | None:
    party_id, party_key = row[0], row[1]
    # SQL sums arrive as Decimal; minor units are whole numbers.
    salary, spend, reserve, instalments, declared_income = (
        int(v) if v is not None else None for v in row[2:]
    )
    months = LOOKBACK_DAYS / 30
    income = int(salary / months) if salary else (int(declared_income) if declared_income else 0)
    if income <= 0:
        return None  # nothing to base a fact-find on: an RM would not start one
    p = _Profile(party_id=party_id)
    p.defects = [name for name, prob in DEFECTS if rng.random() < prob]
    if "no_consent" in p.defects and "consent_withdrawn" in p.defects:
        p.defects.remove("consent_withdrawn")
    if "no_questionnaire" in p.defects and "questionnaire_unconfirmed" in p.defects:
        p.defects.remove("questionnaire_unconfirmed")
    found = as_of - timedelta(days=int(rng.integers(5, 60)))  # the fact-find meeting

    observed_spend = int(spend / months) if spend else 0
    estimate = int(observed_spend * float(rng.uniform(0.85, 1.15)))  # the customer's estimate
    debt = int(instalments or 0)
    surplus = max(income - estimate - debt, 0) * float(rng.uniform(0.3, 0.8))
    p.observed = {
        "income_monthly": income,
        "income_source": "salary_credits" if salary else "declared_annual_income",
        "spend_monthly": observed_spend,
        "reserve": int(reserve or 0),
        "debt_service_monthly": debt,
    }
    income_status = "verified" if salary else "declared"
    p.facts = [
        _money(
            "net_income_monthly",
            income,
            found,
            income_status,
            "Salary credits in core banking (synthetic)" if salary else "Customer stated",
        ),
        _money("essential_expenses_monthly", estimate, found, "declared", "Customer estimate"),
        _money("emergency_reserve", reserve or 0, found, "verified", "Bank balances (synthetic)"),
        _money("debt_service_monthly", debt, found, "verified", "Loan schedules (synthetic)"),
        _money("investable_surplus", int(surplus), found, "declared", "Customer stated"),
        {
            "fact_type": "legal_age_verified",
            "flag_value": True,
            "verification_status": "verified",
            "valid_from": found,
            "note": "KYC record (synthetic)",
        },
        {
            "fact_type": "external_holdings_known",
            "flag_value": bool(rng.random() < 0.5),
            "verification_status": "declared",
            "valid_from": found,
            "note": None,
        },
        {
            "fact_type": "dependants",
            "count_value": int(rng.integers(0, 4)),
            "verification_status": "declared",
            "valid_from": found,
            "note": None,
        },
    ]
    required = [f for f in p.facts if "amount_minor" in f]
    if "missing_fact" in p.defects:
        gone = required[int(rng.integers(0, len(required)))]
        p.facts.remove(gone)
        required.remove(gone)
        p.observed["missing"] = gone["fact_type"]
    if "stale_fact" in p.defects and required:
        old = required[int(rng.integers(0, len(required)))]
        old["valid_from"] = as_of - timedelta(days=int(rng.integers(400, 700)))
        p.observed["stale"] = old["fact_type"]
    if "disputed_fact" in p.defects and required:
        bad = required[int(rng.integers(0, len(required)))]
        bad["verification_status"] = "disputed"
        p.observed["disputed"] = bad["fact_type"]
    if "income_corrected" in p.defects:
        first = next((f for f in p.facts if f["fact_type"] == "net_income_monthly"), None)
        if first is not None:
            wrong = {**first, "amount_minor": int(income * 1.4), "verification_status": "declared"}
            wrong["note"] = "Customer stated (later corrected)"
            p.facts.remove(first)
            p.corrections.append((wrong, first))

    if "no_consent" not in p.defects:
        p.consents.append({"status": "granted", "valid_from": found, "valid_to": None})
        if "consent_withdrawn" in p.defects:
            stop = found + timedelta(days=max((as_of - found).days // 2, 1))
            p.consents = [
                {"status": "granted", "valid_from": found, "valid_to": stop},
                {"status": "withdrawn", "valid_from": stop, "valid_to": None},
            ]

    for i in range(int(rng.integers(0, 4))):
        ahead = HORIZON_MONTHS[int(rng.integers(0, len(HORIZON_MONTHS)))]
        p.goals.append(
            {
                "goal_key": f"sim-{party_key}-{i + 1}",
                "kind": GOAL_KINDS[int(rng.integers(0, len(GOAL_KINDS)))],
                "label": f"Synthetic goal {i + 1}",
                "target_amount_minor": max(income, 1) * int(rng.integers(3, 60)),
                "currency": "INR",
                "target_date": add_months(as_of, ahead),
                "priority": int(rng.integers(1, 6)),
                "status": "active",
                "valid_from": found,
            }
        )
    if "no_questionnaire" not in p.defects:
        p.response = {
            "answers": _answers(rng, definition),
            "customer_confirmed": "questionnaire_unconfirmed" not in p.defects,
            "valid_from": found,
            "review_due": add_months(found, 12),
        }
    return p


def _write(conn: psycopg.Connection, inst: uuid.UUID, p: _Profile, qid: int, now: datetime) -> None:
    base = {"institution_id": inst, "party_id": p.party_id, "source": "simulator"}

    def insert(table: str, values: dict[str, Any]) -> None:
        cols = list(values)
        conn.execute(
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",  # noqa: S608 - fixed names
            [Jsonb(v) if isinstance(v, dict) else v for v in values.values()],
        )

    for c in p.consents:
        insert("wealth_consent", {**base, "purpose": "wealth_fact_find", **c})
    for f in p.facts:
        insert("investor_fact", {**base, **f})
    for wrong, right in p.corrections:
        # Known first as the customer's figure, replaced two days ago by the verified one.
        corrected_at = now - timedelta(days=2)
        recorded = datetime.combine(wrong["valid_from"], datetime.min.time(), tzinfo=UTC)
        insert(
            "investor_fact",
            {**base, **wrong, "system_from": recorded, "system_to": corrected_at},
        )
        insert("investor_fact", {**base, **right, "system_from": corrected_at})
    for g in p.goals:
        insert("investor_goal", {**base, **g})
    if p.response is not None:
        insert("questionnaire_response", {**base, "questionnaire_id": qid, **p.response})


def fact_finds(
    settings: Settings,
    institution_id: uuid.UUID,
    *,
    seed: int,
    as_of: date | None = None,
    share: float = 0.6,
    database: str | None = None,
) -> WealthResult:
    as_of = as_of or datetime.now(UTC).date()
    with psycopg.connect(settings.pg_conninfo("migrator", database=database)) as conn:
        assert_database_synthetic(conn)
        done = conn.execute(
            "SELECT 1 FROM investor_fact WHERE institution_id = %s AND source = 'simulator'"
            " LIMIT 1",
            (institution_id,),
        ).fetchone()
        if done:
            return WealthResult(created=False)
        ensure_default_wealth(conn, institution_id)
        qrow = conn.execute(
            "SELECT questionnaire_id, definition FROM questionnaire_version"
            " WHERE institution_id = %s AND status <> 'retired' ORDER BY version DESC LIMIT 1",
            (institution_id,),
        ).fetchone()
        assert qrow is not None
        qid, definition = qrow[0], qrow[1]
        rows = conn.execute(
            OBSERVED_SQL,
            {"inst": institution_id, "d": as_of, "since": as_of - timedelta(days=LOOKBACK_DAYS)},
        ).fetchall()
        now = conn.execute("SELECT clock_timestamp()").fetchone()[0]  # type: ignore[index]
        result = WealthResult(created=True)
        with conn.transaction():
            for n, row in enumerate(rows):
                rng = np.random.default_rng([seed, 70, n])
                if rng.random() >= share:
                    continue
                profile = _build(rng, row, as_of, definition)
                if profile is None:
                    continue
                _write(conn, institution_id, profile, qid, now)
                conn.execute(
                    "INSERT INTO sim_truth.wealth_truth (institution_id, party_id, seed, as_of,"
                    " defects, observed) VALUES (%s, %s, %s, %s, %s, %s)",
                    (
                        institution_id,
                        profile.party_id,
                        seed,
                        as_of,
                        profile.defects,
                        Jsonb(profile.observed),
                    ),
                )
                result.profiles += 1
                for d in profile.defects:
                    result.defects[d] = result.defects.get(d, 0) + 1
    return result
