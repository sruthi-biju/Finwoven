"""Owner workbook import, securities and dated prices only (wealth tracking W3, ADR-078).

Reads a .xlsx with the standard library (zipfile + ElementTree; no new dependency), takes only
the Securities sheet's ticker, company name and one dated price, and turns each row into the
research envelopes the market loader already validates (record type `price`, source
`owner-workbook`, freshness none: every price is stale for decisions, labelled owner-provided).

Never loaded from the workbook (decided by the owner 2026-12-10 and in the plan):
- personal trades, dividends, holdings, plans and targets (the Trades, Dividends, Holdings, Plans
  sheets): they are the owner's own records and opinions, not institution data;
- the Research, Links, Reference and Sources sheets, which hold third-party social media accounts
  and notes with unrecorded usage rights;
- risk, size, dividend, tag, stock-type, monitoring and sector labels, which are the owner's
  opinions about securities.

Every row is either a price envelope or a rejection with a reason; the import report counts both
and lists the rejected rows, so no defect is silently lost (the workbook has duplicate stock ids,
a duplicate ticker, a text date and a missing price, see the plan section 2).
"""

from __future__ import annotations

import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
SOURCE_KEY = "owner-workbook"
MAX_BYTES = 20 * 1024 * 1024  # refuse anything larger than this
EXCEL_EPOCH = date(1899, 12, 30)
TEXT_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")  # dd/mm/yyyy as the owner typed it
TICKER = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,31}$")  # the research key pattern, no '&'


class WorkbookError(ValueError):
    pass


def _parse(data: bytes) -> ET.Element:
    """Parse one XML part. DTDs and entity declarations are refused first (no entity expansion,
    no external references); the workbook is untrusted input."""
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise WorkbookError("workbook XML declares a DTD or entities; refused")
    return ET.fromstring(data)  # noqa: S314 - DTDs and entities refused above


def read_sheet(path: Path, sheet_name: str) -> list[dict[str, Any]]:  # noqa: PLR0912 - reader steps
    """Rows of one sheet as dicts keyed by the header row. Empty rows are skipped."""
    if path.stat().st_size > MAX_BYTES:
        raise WorkbookError("workbook is larger than the import limit")
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        if "xl/workbook.xml" not in names:
            raise WorkbookError("not an .xlsx workbook")
        wb = _parse(z.read("xl/workbook.xml"))
        rels = _parse(z.read("xl/_rels/workbook.xml.rels"))
        target = {r.get("Id"): r.get("Target") for r in rels}
        sheet_path = None
        sheets = wb.find("m:sheets", NS)
        for s in sheets if sheets is not None else []:
            if s.get("name") == sheet_name:
                rid = s.get(REL)
                sheet_path = "xl/" + str(target[rid]).lstrip("/").removeprefix("xl/")
        if sheet_path is None or sheet_path not in names:
            raise WorkbookError(f"sheet {sheet_name!r} not found")
        strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            sst = _parse(z.read("xl/sharedStrings.xml"))
            for si in sst.findall("m:si", NS):
                strings.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))
        sheet = _parse(z.read(sheet_path))
    rows: list[list[Any]] = []
    for row in sheet.iter(f"{{{NS['m']}}}row"):
        values: dict[int, Any] = {}
        for c in row.findall("m:c", NS):
            col = _column_index(c.get("r", ""))
            values[col] = _cell_value(c, strings)
        if values:
            width = max(values) + 1
            rows.append([values.get(i) for i in range(width)])
    if not rows:
        return []
    header = [str(h).strip() if h is not None else "" for h in rows[0]]
    out: list[dict[str, Any]] = []
    for r in rows[1:]:
        if all(v is None or v == "" for v in r):
            continue
        out.append({h: (r[i] if i < len(r) else None) for i, h in enumerate(header) if h})
    return out


def _column_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref)
    if not letters:
        return 0
    n = 0
    for ch in letters.group(0):
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n - 1


def _cell_value(c: ET.Element, strings: list[str]) -> Any:
    kind = c.get("t")
    v = c.find("m:v", NS)
    if kind == "inlineStr":
        return "".join(t.text or "" for t in c.iter(f"{{{NS['m']}}}t")) or None
    if v is None or v.text is None:
        return None
    if kind == "s":
        return strings[int(v.text)]
    if kind in ("str", "e", "b"):
        return v.text
    return Decimal(v.text)  # numbers stay exact; dates arrive as serial numbers


@dataclass(frozen=True)
class Rejection:
    row: int
    ticker: str | None
    reason: str


@dataclass
class ImportReport:
    envelopes: list[dict[str, Any]] = field(default_factory=list)
    instruments: set[str] = field(default_factory=set)
    names: dict[str, str] = field(default_factory=dict)
    rejected: list[Rejection] = field(default_factory=list)
    reasons: Counter[str] = field(default_factory=Counter)

    def as_dict(self) -> dict[str, Any]:
        return {
            "prices": len(self.envelopes),
            "instruments": len(self.instruments),
            "rejected": len(self.rejected),
            "reasons": dict(self.reasons),
            "rejected_rows": [
                {"row": r.row, "ticker": r.ticker, "reason": r.reason} for r in self.rejected
            ],
            "source": SOURCE_KEY,
            "label": "Owner-provided prices, unverified, internal demonstration only; stale for "
            "every decision.",
        }


def _date(value: Any) -> date | None:  # noqa: PLR0911 - one return per input form
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, Decimal)) and not isinstance(value, bool):
        try:
            return EXCEL_EPOCH + timedelta(days=int(value))  # Excel serial day
        except OverflowError, ValueError:
            return None
    if isinstance(value, str):
        m = TEXT_DATE.match(value.strip())
        if m:
            try:
                return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            except ValueError:
                return None
    return None


def _minor(value: Any) -> int | None:
    """Major units (rupees) to minor units (paise), exact, half-even on the paise."""
    if value is None or value == "":
        return None
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        return None
    if not d.is_finite():
        return None
    return int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def securities_import(rows: list[dict[str, Any]], *, as_of: datetime) -> ImportReport:
    """Map Securities rows to price envelopes and instrument/issuer keys. Pure: no database."""
    report = ImportReport()
    seen_tickers: set[str] = set()
    for idx, row in enumerate(rows, start=2):  # header is row 1
        ticker = str(row.get("ticker") or "").strip().upper() or None

        def reject(reason: str, *, _t: str | None = ticker, _i: int = idx) -> None:
            report.rejected.append(Rejection(_i, _t, reason))
            report.reasons[reason.partition(":")[0]] += 1

        if ticker is None or not TICKER.match(ticker):
            reject("missing or invalid ticker")
            continue
        if ticker in seen_tickers:
            reject("duplicate ticker: first row kept")
            continue
        seen_tickers.add(ticker)
        price = _minor(row.get("historical_price"))
        if price is None or price <= 0:
            reject("missing or zero price")
            continue
        pdate = _date(row.get("price_date"))
        if pdate is None:
            reject("price date missing or unreadable")
            continue
        if pdate > as_of.date():
            reject("price dated after the import date")
            continue
        report.names[ticker] = str(row.get("company") or ticker).strip()[:200] or ticker
        report.instruments.add(ticker)
        published = datetime(pdate.year, pdate.month, pdate.day, 18, 0, tzinfo=UTC)
        report.envelopes.append(
            {
                "source_key": SOURCE_KEY,
                "source_record_id": f"sec-{ticker}-{pdate.isoformat()}"[:100],
                "source_version": 1,
                "record_type": "price",
                "published_at": max(published, as_of.astimezone(UTC)).isoformat(),
                "payload": {
                    "instrument_key": ticker,
                    "price_date": pdate.isoformat(),
                    "kind": "close",
                    "price_minor": price,
                    "currency": "INR",
                },
            }
        )
    return report


def catalog_for(report: ImportReport) -> dict[str, Any]:
    """Reference data the loader registers before the prices: one owner-reference source (never
    verified as licensed, never fresh) and one issuer and direct-equity instrument per ticker.
    Returned as plain data so the caller validates it with market_intelligence.contracts.Catalog.
    """
    return {
        "sources": [
            {
                "source_key": SOURCE_KEY,
                "name": "Owner-provided securities workbook",
                "kind": "owner_reference",
                "rights_note": "Owner-provided, unverified; internal demonstration only. "
                "No licence recorded.",
                "excerpts_allowed": False,
                "synthetic": False,  # real securities named by the owner
                "verified_note": "Owner-provided workbook; not verified against an exchange.",
                "freshness_days": None,
            }
        ],
        "issuers": [
            {
                "issuer_key": f"ISS-{t}"[:100],
                "name": report.names[t],
                "listed": True,
                "synthetic": False,  # real listed company: the owner's data, not invented
            }
            for t in sorted(report.instruments)
        ],
        "instruments": [
            {
                "instrument_key": t,
                "issuer_key": f"ISS-{t}"[:100],
                "name": report.names[t],
                "family": "direct_equity",
                "currency": "INR",
                "synthetic": False,  # real listed security, owner-provided price
            }
            for t in sorted(report.instruments)
        ],
    }


STAND_IN_SOURCE = "workbook-shape-synthetic"


def stand_ins(report: ImportReport, *, seed: int) -> ImportReport:
    """Synthetic stand-ins with the workbook's shape (owner's choice 2026-12-10): the same number
    of securities and the same price dates, but fictional tickers (WB001...), fictional names and
    prices drawn at random between half and one and a half times a row's price, rounded to five
    paise. No real name, ticker or price reaches the database. The rejection list is kept, so the
    defects the workbook has are still reported."""
    import random

    rng = random.Random(seed)  # noqa: S311 - synthetic test data, not security
    out = ImportReport(rejected=list(report.rejected), reasons=Counter(report.reasons))
    mapping = {t: f"WB{n:03d}" for n, t in enumerate(sorted(report.instruments), start=1)}
    for env in report.envelopes:
        payload = dict(env["payload"])
        key = mapping[str(payload["instrument_key"])]
        factor = Decimal(rng.randint(50, 150)) / 100
        price = int(payload["price_minor"]) * factor
        price_minor = max(5, int((price / 5).quantize(Decimal(1), rounding=ROUND_HALF_EVEN)) * 5)
        out.instruments.add(key)
        out.names[key] = f"Synthetic workbook company {key}"
        out.envelopes.append(
            {
                **env,
                "source_key": STAND_IN_SOURCE,
                "source_record_id": f"wb-{key}-{payload['price_date']}",
                "payload": {**payload, "instrument_key": key, "price_minor": price_minor},
            }
        )
    return out


def stand_in_catalog(report: ImportReport) -> dict[str, Any]:
    """Catalog for the stand-ins: one synthetic source (never fresh) and fictional issuers and
    instruments, all marked synthetic."""
    base = catalog_for(report)
    base["sources"][0] = {
        **base["sources"][0],
        "source_key": STAND_IN_SOURCE,
        "name": "Synthetic stand-ins shaped like the owner's workbook",
        "rights_note": "Synthetic fixture generated from the workbook's shape; no real names or "
        "prices; no third-party rights.",
        "synthetic": True,
        "verified_note": "Synthetic fixture registered by the workbook import.",
    }
    for row in (*base["issuers"], *base["instruments"]):
        row["synthetic"] = True
    return base
