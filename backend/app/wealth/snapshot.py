"""Customer wealth snapshot as an .xlsx file (guide p1 "Customers can request an Excel snapshot",
proposed WEALTH-12). Standard library only: a minimal Office Open XML workbook with one sheet per
section, every cell written as an inline string or a number. Nothing is a formula, so a value
that starts with "=" stays text (no formula injection); control characters are removed.

The snapshot is a dated copy of what the RM sees: it states its as-of date, that money is shown
in major units of the stated currency, which totals are partial and that it is not advice.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Sequence
from decimal import Decimal
from typing import Any
from xml.sax.saxutils import escape

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_SHEET_NAME = re.compile(r"[\[\]:*?/\\]")
Cell = str | int | Decimal | None


def _col(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell(ref: str, value: Cell) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        value = "yes" if value else "no"
    if isinstance(value, (int, Decimal)):
        return f'<c r="{ref}"><v>{value}</v></c>'
    text = escape(_CONTROL.sub("", str(value)))[:32000]
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def _sheet(rows: Sequence[Sequence[Cell]]) -> str:
    body = "".join(
        f'<row r="{r + 1}">'
        + "".join(_cell(f"{_col(c)}{r + 1}", v) for c, v in enumerate(row))
        + "</row>"
        for r, row in enumerate(rows)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{body}</sheetData></worksheet>"
    )


def build_xlsx(sheets: dict[str, Sequence[Sequence[Cell]]]) -> bytes:
    names = [(_SHEET_NAME.sub(" ", n)[:31] or f"Sheet{i}") for i, n in enumerate(sheets, 1)]
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
        'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
        'officedocument.spreadsheetml.sheet.main+xml"/>'
        + "".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/'
            'vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(1, len(names) + 1)
        )
        + "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
        + "".join(
            f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"/>'
            for i, n in enumerate(names, 1)
        )
        + "</sheets></workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/'
            f'2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
            for i in range(1, len(names) + 1)
        )
        + "</Relationships>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        for i, rows in enumerate(sheets.values(), 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", _sheet(rows))
    return buf.getvalue()


def major(minor: int | None) -> Decimal | None:
    """Minor units to major units for display, exact (two decimals)."""
    return None if minor is None else (Decimal(minor) / 100).quantize(Decimal("0.01"))


def snapshot_sheets(customer_id: str, view: dict[str, Any]) -> dict[str, list[list[Cell]]]:
    cur = view["currency"]
    tot = view["totals"]
    about: list[list[Cell]] = [
        ["Finwoven wealth snapshot", None],
        ["Customer", customer_id],
        ["As of", view["as_of"]],
        ["Currency", f"{cur} (major units)"],
        ["Totals partial", "yes" if tot["partial"] else "no"],
        ["Cost", major(tot["cost_minor"])],
        ["Value (last observed prices)", major(tot["value_minor"])],
        ["Note", "Synthetic data. A dated copy for the customer; not advice and not a forecast."],
    ]
    positions: list[list[Cell]] = [
        [
            "Account",
            "Instrument",
            "Name",
            "Quantity",
            "Cost",
            "Price",
            "Price date",
            "Value",
            "Stale",
            "Reconciliation",
            "Position as of",
        ]
    ]
    for p in view["positions"]:
        positions.append(
            [
                p["account"],
                p["instrument_key"],
                p["name"],
                Decimal(p["quantity"]),
                major(p["cost_minor"]),
                major(p["price_minor"]),
                p["price_date"],
                major(p["value_minor"]),
                p["stale"],
                p["reconciliation"],
                p["position_as_of"],
            ]
        )
    income: list[list[Cell]] = [["Account", "Instrument", "Pay date", "Net", "Bank credit"]]
    for r in view["income"]:
        income.append(
            [
                r["account"],
                r["instrument_key"],
                r["pay_date"],
                major(r["net_minor"]),
                r.get("bank_credit") or "not matched",
            ]
        )
    watch: list[list[Cell]] = [["List", "Item", "Quantity"]]
    watch += [["Holding", h["name"], Decimal(h["quantity"])] for h in view["watchlist"]["holdings"]]
    watch += [["Confirmed interest", s, None] for s in view["watchlist"]["interests"]]
    questions: list[list[Cell]] = [["Open question"]] + [[q] for q in view["questions"]]
    return {
        "About": about,
        "Portfolio": positions,
        "Income": income,
        "Watchlist": watch,
        "Open questions": questions,
    }
