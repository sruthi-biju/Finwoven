"""Lifecycle simulator: determinism, contract validity, coherence, and derivation."""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from pathlib import Path

import pytest

from app.core.finance import deposit_maturity_minor
from app.identity.tokens import Tokenizer
from app.ingestion.contracts import SourceEnvelope, validate_payload
from finwoven_sim.derive import run as derive_run
from finwoven_sim.lifecycle import simulate
from finwoven_sim.params import Scale, load_params

BREAKING = {"orphan_reference", "unknown_currency", "missing_field", "conflicting_duplicate"}


@pytest.fixture(scope="module")
def sim():  # type: ignore[no-untyped-def]
    return simulate(7, "tiny")


def test_deterministic_and_scale_stable(sim) -> None:  # type: ignore[no-untyped-def]
    again = simulate(7, "tiny")
    assert [e.envelope() for e in sim.emissions] == [e.envelope() for e in again.emissions]
    # Person N is the same at every scale (own random stream and name seed).
    bigger = simulate(7, Scale("bigger", retail=40, corporate=5, months=4))
    for rid in ("cb.party.CIF0000003", "cb.fact.INC0000005.1", "cb.acct.SB000000801"):
        small = [e.payload for e in sim.emissions if e.source_record_id == rid]
        large = [e.payload for e in bigger.emissions if e.source_record_id == rid]
        assert small and small == large


def test_every_clean_record_matches_its_contract(sim) -> None:  # type: ignore[no-untyped-def]
    # Identity attributes become match hashes at landing; contracts describe the stored form.
    tokenizer, inst = Tokenizer("t" * 32), uuid.uuid4()
    for e in sim.emissions:
        env = SourceEnvelope.model_validate(e.envelope())
        if "missing_field" in e.defect_kinds:
            continue
        validate_payload(
            env.model_copy(update={"payload": tokenizer.tokenize_payload(inst, env.payload)})
        )


def test_identity_scenarios_are_present_and_synthetic(sim) -> None:  # type: ignore[no-untyped-def]
    customers = [e for e in sim.emissions if e.entity_type == "source_customer"]
    assert customers
    for e in customers + [x for x in sim.emissions if x.entity_type == "party"]:
        identity = e.payload.get("identity")
        if identity is None:
            continue
        assert identity.get("national_id", "SYN").startswith("SYN")
        assert identity["mobile"].startswith("+999")  # unassigned country code
    partial = [e for e in customers if "partial_identity" in e.defect_kinds]
    assert all("national_id" not in e.payload["identity"] for e in partial)


def test_synthetic_only_and_no_gender(sim) -> None:  # type: ignore[no-untyped-def]
    for e in sim.emissions:
        assert "gender" not in json.dumps(e.payload).lower()
        if e.entity_type in {"party", "relationship_manager"}:
            assert e.payload["synthetic"] is True
            assert e.payload["display_name"].endswith("(synthetic)")


def test_defects_are_injected_and_recorded(sim) -> None:  # type: ignore[no-untyped-def]
    std = simulate(7, "standard")
    kinds = {k for e in std.emissions for k in e.defect_kinds}
    assert kinds >= {
        "late_arrival",
        "duplicate_delivery",
        "conflicting_duplicate",
        "missing_field",
        "orphan_reference",
        "unknown_currency",
        "unverified_xref",
        "xref_conflict",
        "backdated_correction",
        "parent_not_loaded",
    }
    txns = sum(1 for e in std.emissions if e.entity_type == "transaction")
    assert 100_000 <= txns <= 300_000  # handbook §7 standard size


def _latest_clean(sim):  # type: ignore[no-untyped-def]
    first: dict[tuple[str, str, int], object] = {}
    for e in sim.emissions:
        first.setdefault((e.source_system, e.source_record_id, e.source_version), e)
    latest: dict[tuple[str, str], object] = {}
    for (system, rid, version), e in first.items():
        cur = latest.get((system, rid))
        if cur is None or cur.source_version < version:  # type: ignore[attr-defined]
            latest[(system, rid)] = e
    return list(latest.values())


def test_balance_snapshots_reconcile_except_injected_defects(sim) -> None:  # type: ignore[no-untyped-def]
    records = _latest_clean(sim)
    accounts = {e.payload["account_key"]: e for e in records if e.entity_type == "account"}
    txns = defaultdict(list)
    broken_owners = set()
    for e in records:
        if e.entity_type == "transaction":
            if set(e.defect_kinds) & BREAKING:
                broken_owners.add(e.true_entity_ref)
            else:
                txns[e.payload["account_key"]].append(e.payload)
    checked = 0
    for e in records:
        if e.entity_type != "balance_snapshot" or "missing_field" in e.defect_kinds:
            continue
        acct = accounts[e.payload["account_key"]]
        expected = acct.payload["opening_balance_minor"] + sum(
            t["amount_minor"]
            for t in txns[e.payload["account_key"]]
            if t["value_date"] <= e.payload["as_of"]
        )
        if acct.true_entity_ref not in broken_owners:
            assert expected == e.payload["ledger_balance_minor"]
            checked += 1
    assert checked > 50


def test_loans_amortise_and_deposits_mature(sim) -> None:  # type: ignore[no-untyped-def]
    records = _latest_clean(sim)
    sched: dict[str, int] = defaultdict(int)
    for e in records:
        if e.entity_type == "loan_schedule_item":
            sched[e.payload["loan_key"]] += e.payload["principal_minor"]
    loans = [e.payload for e in records if e.entity_type == "loan"]
    assert loans
    assert all(sched[p["loan_key"]] == p["principal_minor"] for p in loans)
    accounts = {e.payload["account_key"]: e.payload for e in records if e.entity_type == "account"}
    payouts = {
        (e.payload["account_key"]): e.payload["amount_minor"]
        for e in records
        if e.entity_type == "transaction"
        and e.payload.get("category") == "deposit_maturity"
        and e.payload.get("account_key", "").startswith("TD")
    }
    for e in records:
        if e.entity_type == "deposit_terms" and e.payload["account_key"] in payouts:
            t = e.payload
            value = deposit_maturity_minor(
                t["principal_minor"],
                t["rate_bps"],
                _d(t["start_date"]),
                _d(t["maturity_date"]),
                t["compounding"],
            )
            assert payouts[t["account_key"]] == -value
            assert accounts[t["account_key"]]["status"] == "closed"


def _d(s: str):  # type: ignore[no-untyped-def]
    from datetime import date

    return date.fromisoformat(s)


def test_derivation_writes_aggregates_only(tmp_path: Path) -> None:
    uci = tmp_path / "bank-additional-full.csv"
    uci.write_text(
        '"age";"job";"campaign";"y"\n30;"admin.";1;"no"\n40;"x";2;"yes"\n'
        '50;"y";1;"no"\n60;"z";3;"no"\n',
        encoding="utf-8",
    )
    ibm = tmp_path / "trans.csv"
    rows = [
        "Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,"
        "Amount Paid,Payment Currency,Payment Format,Is Laundering"
    ]
    for i, amt in enumerate(["10.00", "100.00", "1000.00", "10000.00", "5.5", "77"]):
        rows.append(f"2022/09/01 00:20,1,A{i},2,B{i},{amt},US Dollar,{amt},US Dollar,ACH,0")
    rows.append("2022/09/01 00:20,1,Z,2,Y,9,Euro,9,Euro,ACH,0")
    ibm.write_text("\n".join(rows) + "\n", encoding="utf-8")
    out = tmp_path / "derived.json"
    doc = derive_run(uci, ibm, out)
    assert doc["parameters"]["p_opportunity_won"]["value"] == 0.25
    assert doc["parameters"]["txn_log_sigma"]["value"] > 0
    text = out.read_text(encoding="utf-8")
    assert "admin." not in text and "A0" not in text  # no record values copied
    params = load_params(out)
    assert params.p_opportunity_won == 0.25
    assert params.provenance["p_opportunity_won"].startswith("derived: UCI Bank Marketing")
    assert params.provenance["income_log_sigma"] == "hand-set"
