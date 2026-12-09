"""Derive aggregate simulator parameters from the two approved reference datasets.

Owner decision 2026-12-09: UCI Bank Marketing (CC BY 4.0) and IBM Transactions for AML
(data CDLA-Sharing-1.0) only. See docs/data-sources/reference-datasets.md.

Only aggregate numbers are written (to derived_params.json), with dataset name, licence,
citation, file hash, row count and date. No record or field value is copied. Raw files stay
outside git (put them under var/reference/). Columns that describe people (age, job, marital
status, education) are never read.

UCI Bank Marketing (bank-additional-full.csv, `;`-separated): p_opportunity_won = share of
contacted clients with y = "yes". Representativeness: one Portuguese bank's 2008-2010 phone
campaigns, not Indian retail banking.

IBM AML (e.g. HI-Small_Trans.csv; columns are found by the header names "Amount Paid",
"Payment Currency" and "Payment Format", and the run fails clearly if they are absent):
txn_log_sigma = robust spread of ln(Amount Paid) for US Dollar ACH, Cheque, Credit Card and
Wire payments, IQR / 1.349 (insensitive to the extreme tails). Shape only: INR medians stay
hand-set. Fully synthetic data; laundering labels unused.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import statistics
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from finwoven_sim.params import DERIVED_FILE

UCI = {
    "name": "UCI Bank Marketing",
    "licence": "CC BY 4.0",
    "citation": "Moro, S., Rita, P., & Cortez, P. (2014). Bank Marketing [Dataset]. "
    "UCI Machine Learning Repository. https://doi.org/10.24432/C5K306",
}
IBM_AML = {
    "name": "IBM Transactions for Anti Money Laundering (AML)",
    "licence": "CDLA-Sharing-1.0 (data); computed results are not Data under CDLA",
    "citation": "Altman, E., Blanuša, J., von Niederhäusern, L., Egressy, B., Anghel, A., & "
    "Atasu, K. (2023). Realistic Synthetic Financial Transactions for Anti-Money Laundering "
    "Models. NeurIPS 2023 Datasets and Benchmarks Track. https://arxiv.org/abs/2306.16424; "
    "data: https://github.com/IBM/AML-Data",
}
IBM_FORMATS = {"ACH", "Cheque", "Credit Card", "Wire"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def derive_uci(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    rows = yes = 0
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter=";")
        header = next(reader)
        y = header.index("y")
        for row in reader:
            rows += 1
            yes += row[y].strip().strip('"') == "yes"
    if rows == 0:
        raise ValueError(f"{path.name}: no rows")
    dataset = {**UCI, "file": path.name, "sha256": _sha256(path), "rows": rows}
    params = {
        "p_opportunity_won": {
            "value": round(yes / rows, 4),
            "source": f"{UCI['name']} ({UCI['licence']}): share of contacted clients who "
            "subscribed",
        }
    }
    return dataset, params


def derive_ibm_aml(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    logs: list[float] = []
    rows = 0
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        amount, currency, fmt = (
            header.index("Amount Paid"),
            header.index("Payment Currency"),
            header.index("Payment Format"),
        )
        for row in reader:
            rows += 1
            if row[currency] != "US Dollar" or row[fmt] not in IBM_FORMATS:
                continue
            try:
                value = Decimal(row[amount])
            except InvalidOperation:
                continue
            if value > 0:
                logs.append(math.log(value))  # a statistic of the distribution, not money
    if len(logs) < 4:
        raise ValueError(f"{path.name}: too few usable rows ({len(logs)})")
    q1, _, q3 = statistics.quantiles(logs, n=4)
    dataset = {
        **IBM_AML,
        "file": path.name,
        "sha256": _sha256(path),
        "rows": rows,
        "rows_used": len(logs),
    }
    params = {
        "txn_log_sigma": {
            "value": round((q3 - q1) / 1.349, 4),
            "source": f"{IBM_AML['name']} ({IBM_AML['licence']}): robust log-amount spread "
            "of USD ACH/Cheque/Credit Card/Wire payments",
        }
    }
    return dataset, params


def run(uci: Path | None, ibm_aml: Path | None, out: Path = DERIVED_FILE) -> dict[str, Any]:
    if uci is None and ibm_aml is None:
        raise ValueError("give --uci and/or --ibm-aml")
    datasets: list[dict[str, Any]] = []
    parameters: dict[str, Any] = {}
    for path, fn in ((uci, derive_uci), (ibm_aml, derive_ibm_aml)):
        if path is not None:
            dataset, params = fn(path)
            datasets.append(dataset)
            parameters.update(params)
    doc = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "note": "Aggregate parameters only; no dataset records. Not evidence of real-world "
        "performance. See docs/data-sources/reference-datasets.md.",
        "datasets": datasets,
        "parameters": parameters,
    }
    out.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return doc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="finwoven_sim derive")
    parser.add_argument("--uci", type=Path, help="bank-additional-full.csv")
    parser.add_argument("--ibm-aml", type=Path, help="e.g. HI-Small_Trans.csv")
    parser.add_argument("--out", type=Path, default=DERIVED_FILE)
    args = parser.parse_args(argv)
    doc = run(args.uci, args.ibm_aml, args.out)
    for name, entry in doc["parameters"].items():
        print(f"{name} = {entry['value']}  ({entry['source']})")
    print(f"wrote {args.out}")
    return 0
