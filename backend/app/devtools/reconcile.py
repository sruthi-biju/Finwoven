"""`dev.py reconcile`: source reconciliation report, plus (for simulated data) how many of the
injected defects the data-quality rules found.

Detection figures are measured on synthetic data with deliberately injected defects. They show
the rules work as designed; they are not evidence of performance on real bank data.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import psycopg

from app.core.settings import Settings, get_settings
from app.devtools.seed_users import DEMO_INSTITUTION_ID
from app.ingestion.reconcile import Report, reconcile

# Which simulator defect kind each data-quality rule is evidence of.
RULE_KIND = {
    "landing.duplicate_delivery": "duplicate_delivery",
    "landing.conflicting_duplicate": "conflicting_duplicate",
    "contract.invalid": "missing_field",
    "reference.orphan": "orphan_reference",
    "reference.unknown_currency": "unknown_currency",
    "identity.unverified_xref": "unverified_xref",
    "identity.xref_conflict": "xref_conflict",
    "reference.parent_not_loaded": "parent_not_loaded",
    "temporal.backdated_correction": "backdated_correction",
    "timeliness.late_arrival": "late_arrival",
    "identity.matched_link": "missing_xref",
    "identity.candidate_match": "partial_identity",
    "identity.possible_duplicate": "duplicate_onboarding",
}
# Defects that change or drop a posted transaction and so legitimately break balances.
BALANCE_BREAKING = {"orphan_reference", "unknown_currency", "missing_field"}


@dataclass
class KindScore:
    injected: int = 0
    detected: int = 0
    false_alarms: int = 0

    @property
    def recall(self) -> float | None:
        return self.detected / self.injected if self.injected else None

    @property
    def precision(self) -> float | None:
        flagged = self.detected + self.false_alarms
        return self.detected / flagged if flagged else None


@dataclass
class Detection:
    window_end: date
    scores: dict[str, KindScore] = field(default_factory=dict)
    unexplained_balance_breaks: list[str] = field(default_factory=list)
    unexplained_deposit_breaks: list[str] = field(default_factory=list)
    unmapped_rules: dict[str, int] = field(default_factory=dict)
    # Current verified identity links whose source customer truly belongs to another person.
    wrong_links: list[str] = field(default_factory=list)
    links_checked: int = 0


def simulation_window_end(settings: Settings, inst: uuid.UUID) -> date | None:
    with psycopg.connect(settings.pg_conninfo("migrator")) as conn:
        row = conn.execute(
            "SELECT params->>'window_end' FROM sim_truth.generation_run WHERE institution_id = %s",
            (inst,),
        ).fetchone()
    return date.fromisoformat(row[0]) if row else None


def detection(settings: Settings, inst: uuid.UUID, report: Report, window_end: date) -> Detection:
    """Compare data-quality issues with the simulator's ground truth (migrator only)."""
    result = Detection(window_end)
    with psycopg.connect(settings.pg_conninfo("migrator")) as conn:
        truth: dict[tuple[str, str, int], set[str]] = {
            (r[0], r[1], int(r[2])): set(r[3])
            for r in conn.execute(
                "SELECT source_system, source_record_id, source_version, defect_kinds"
                " FROM sim_truth.record_truth WHERE institution_id = %s",
                (inst,),
            )
        }
        flagged: dict[str, set[tuple[str, str, int]]] = {}
        for rule, system, rid, version in conn.execute(
            "SELECT d.rule_code, s.source_system, s.source_record_id, s.source_version"
            " FROM data_quality_issue d JOIN source_record s"
            "  ON s.source_record_pk = d.source_record_pk WHERE d.institution_id = %s",
            (inst,),
        ):
            kind = RULE_KIND.get(rule)
            if kind is None:
                result.unmapped_rules[rule] = result.unmapped_rules.get(rule, 0) + 1
                continue
            flagged.setdefault(kind, set()).add((system, rid, int(version)))
        for kind in sorted(set(RULE_KIND.values())):
            injected = {k for k, kinds in truth.items() if kind in kinds}
            found = flagged.get(kind, set())
            result.scores[kind] = KindScore(
                injected=len(injected),
                detected=len(found & injected),
                false_alarms=len(found - injected),
            )
        # A balance break is explained when the account's owner had a balance-breaking defect
        # injected into one of their transactions.
        owners = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT s.entity_key, t.true_entity_ref FROM source_record s"
                " JOIN sim_truth.record_truth t ON t.institution_id = s.institution_id"
                "  AND t.source_system = s.source_system"
                "  AND t.source_record_id = s.source_record_id"
                "  AND t.source_version = s.source_version"
                " WHERE s.institution_id = %s AND s.entity_type = 'account'",
                (inst,),
            )
        }
        affected = {
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT true_entity_ref FROM sim_truth.record_truth"
                " WHERE institution_id = %s AND source_record_id LIKE 'cb.txn.%%'"
                " AND defect_kinds && %s",
                (inst, sorted(BALANCE_BREAKING)),
            )
        }
        result.unexplained_balance_breaks = sorted(
            key for key in report.balance_breaks if owners.get(key) not in affected
        )
        result.unexplained_deposit_breaks = sorted(
            key for key in report.deposit_breaks if owners.get(key) not in affected
        )
        # False merges: a linked source customer must be the same simulated person as the party.
        for system, key, method, linked, actual in conn.execute(
            """
            SELECT i.id_source_system, i.source_party_key, i.link_method,
                   tp.true_entity_ref, tc.true_entity_ref
            FROM party_identifier i
            JOIN party p ON p.institution_id = i.institution_id AND p.party_id = i.party_id
            JOIN sim_truth.record_truth tp ON tp.institution_id = p.institution_id
                 AND tp.source_system = p.source_system AND tp.source_record_id = p.source_record_id
                 AND tp.source_version = p.source_version
            JOIN source_record c ON c.institution_id = i.institution_id
                 AND c.source_system = i.id_source_system AND c.entity_type = 'source_customer'
                 AND c.entity_key = i.source_party_key
            JOIN sim_truth.record_truth tc ON tc.institution_id = c.institution_id
                 AND tc.source_system = c.source_system AND tc.source_record_id = c.source_record_id
                 AND tc.source_version = c.source_version
            WHERE i.institution_id = %s AND i.system_to IS NULL AND i.verified
            """,
            (inst,),
        ):
            result.links_checked += 1
            if linked != actual:
                result.wrong_links.append(f"{system}/{key} ({method})")
    return result


def _fmt(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.3f}"


def run(*, institution_id: str | None = None, as_json: bool = False) -> int:
    settings = get_settings()
    inst = uuid.UUID(institution_id) if institution_id else DEMO_INSTITUTION_ID
    window_end = simulation_window_end(settings, inst)
    as_of = window_end or datetime.now(UTC).date()
    with psycopg.connect(settings.pg_conninfo("worker")) as conn:
        report = reconcile(conn, inst, as_of)
    det = detection(settings, inst, report, window_end) if window_end else None
    # Balance and deposit breaks are expected where source records were rejected; with ground
    # truth they must all be explained by injected defects. Without it they are reported.
    explainable = {"2 balances", "4 deposits"}
    failed = [c.name for c in report.checks if not c.ok and c.name not in explainable]
    if det is not None:
        if det.unexplained_balance_breaks:
            failed.append("2 balances (unexplained)")
        if det.unexplained_deposit_breaks:
            failed.append("4 deposits (unexplained)")
        if det.wrong_links:
            failed.append("identity (false links)")
    else:
        failed += [c.name for c in report.checks if not c.ok and c.name in explainable]
    if as_json:
        out: dict[str, Any] = {"checks": report.as_dict(), "failed": failed}
        if det is not None:
            out["detection"] = {
                k: {"injected": s.injected, "detected": s.detected, "false_alarms": s.false_alarms}
                for k, s in det.scores.items()
            }
            out["identity"] = {"links_checked": det.links_checked, "wrong_links": det.wrong_links}
        print(json.dumps(out, indent=2, default=str))
    else:
        for c in report.checks:
            print(
                f"{'PASS ' if c.ok else 'BREAK'} {c.name}: {c.checked} checked, {c.breaks} breaks"
            )
            for example in c.examples[:5]:
                print(f"        {example}")
        if det is not None:
            print("\ninjected defects found (synthetic data only; not real-world evidence):")
            for kind, s in det.scores.items():
                print(
                    f"  {kind:22} injected {s.injected:6}  found {s.detected:6}  "
                    f"false alarms {s.false_alarms:4}  recall {_fmt(s.recall)}  "
                    f"precision {_fmt(s.precision)}"
                )
            print(
                f"  balance breaks not explained by injected defects: "
                f"{len(det.unexplained_balance_breaks)}"
            )
            print(
                f"  deposit breaks not explained by injected defects: "
                f"{len(det.unexplained_deposit_breaks)}"
            )
            print(
                f"  identity links checked against ground truth: {det.links_checked}, "
                f"linked to the wrong person: {len(det.wrong_links)}"
            )
        print("\nRESULT:", "PASS" if not failed else f"FAIL ({', '.join(failed)})")
    return 0 if not failed else 1
