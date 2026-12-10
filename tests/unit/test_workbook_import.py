"""Owner workbook import (wealth tracking W3, ADR-078): reader and row mapping on a generated
fixture with the same defects as the real workbook (duplicate ticker, text date, missing price,
future date, invalid ticker). No real workbook is read or committed by these tests."""

from __future__ import annotations

import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from app.market_intelligence.contracts import Catalog
from app.wealth import workbook_import as wi

AS_OF = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


def _cell(ref: str, value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return f'<c r="{ref}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
    return f'<c r="{ref}"><v>{value}</v></c>'


def _write_xlsx(path: Path, rows: list[list[object]]) -> None:
    cols = "ABCDEFGH"
    body = "".join(
        f'<row r="{i + 1}">'
        + "".join(_cell(f"{cols[j]}{i + 1}", v) for j, v in enumerate(r))
        + "</row>"
        for i, r in enumerate(rows)
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{body}</sheetData></worksheet>"
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Securities" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="x" Target="/xl/worksheets/sheet1.xml"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", rels)
        z.writestr("xl/worksheets/sheet1.xml", sheet)


HEADER = ["source_row", "stock_id", "ticker", "company", "historical_price", "price_date"]


@pytest.fixture
def workbook(tmp_path: Path) -> Path:
    path = tmp_path / "fixture.xlsx"
    serial_2024_05_24 = 45436  # Excel serial for 2024-05-24
    _write_xlsx(
        path,
        [
            HEADER,
            [2, 1001, "ICICIBANK", "ICICI BANK LIMITED", 1130.5, serial_2024_05_24],
            [3, 1031, "TATASTEEL", "TATA STEEL LIMITED", 174.85, serial_2024_05_24],
            [4, 1044, "TATASTEEL", "TATA STEEL LIMITED", 105.8, serial_2024_05_24],
            [5, 1091, "PRESTIGE", "PRESTIGE ESTATES", 483.25, "30/5/2024"],
            [6, 1168, "CONCOR", "CONCOR", None, None],
            [7, 1200, "M&M", "BAD TICKER", 100, serial_2024_05_24],
            [8, 1201, "FUTURE", "FUTURE CO", 10, 50000],
            [9, 1202, "ZERO", "ZERO CO", 0, serial_2024_05_24],
        ],
    )
    return path


def test_reader_returns_header_keyed_rows(workbook: Path) -> None:
    rows = wi.read_sheet(workbook, "Securities")
    assert len(rows) == 8
    assert rows[0]["ticker"] == "ICICIBANK"
    assert str(rows[0]["historical_price"]) == "1130.5"


def test_unknown_sheet_is_refused(workbook: Path) -> None:
    with pytest.raises(wi.WorkbookError):
        wi.read_sheet(workbook, "Trades")


def test_mapping_keeps_exact_minor_units_and_rejects_defects(workbook: Path) -> None:
    report = wi.securities_import(wi.read_sheet(workbook, "Securities"), as_of=AS_OF)
    prices = {e["payload"]["instrument_key"]: e["payload"] for e in report.envelopes}
    assert prices["ICICIBANK"]["price_minor"] == 113_050
    assert prices["ICICIBANK"]["price_date"] == "2024-05-24"
    assert prices["PRESTIGE"]["price_date"] == "2024-05-30"  # text date read as dd/mm/yyyy
    assert prices["TATASTEEL"]["price_minor"] == 17_485  # first row kept
    assert report.reasons["duplicate ticker"] == 1
    assert report.reasons["missing or zero price"] == 2  # CONCOR and ZERO
    assert report.reasons["missing or invalid ticker"] == 1  # M&M
    assert report.reasons["price dated after the import date"] == 1


def test_mapped_envelopes_validate_against_the_price_contract(workbook: Path) -> None:
    from app.market_intelligence.contracts import PAYLOADS, Envelope

    report = wi.securities_import(wi.read_sheet(workbook, "Securities"), as_of=AS_OF)
    for raw in report.envelopes:
        env = Envelope.model_validate(raw)
        PAYLOADS["price"].model_validate(env.payload)


def test_catalog_validates_and_marks_the_source_as_never_fresh(workbook: Path) -> None:
    report = wi.securities_import(wi.read_sheet(workbook, "Securities"), as_of=AS_OF)
    cat = Catalog.model_validate(wi.catalog_for(report))
    assert cat.sources[0].kind == "owner_reference"
    assert cat.sources[0].freshness_days is None
    assert {i.instrument_key for i in cat.instruments} == report.instruments


def test_import_report_lists_rejections_and_labels_the_source(workbook: Path) -> None:
    report = wi.securities_import(wi.read_sheet(workbook, "Securities"), as_of=AS_OF).as_dict()
    assert report["source"] == "owner-workbook"
    assert report["rejected"] == len(report["rejected_rows"]) == 5
    assert "stale" in report["label"]


def test_date_helpers() -> None:
    assert wi._date(45436) == date(2024, 5, 24)
    assert wi._date("30/5/2024") == date(2024, 5, 30)
    assert wi._date("31/2/2024") is None
    assert wi._minor("1130.555") == 113_056  # half-even on the paise
    assert wi._minor("nan") is None


def test_stand_ins_keep_shape_but_no_real_name_ticker_or_price(workbook: Path) -> None:
    real = wi.securities_import(wi.read_sheet(workbook, "Securities"), as_of=AS_OF)
    fake = wi.stand_ins(real, seed=7)
    assert len(fake.envelopes) == len(real.envelopes)
    assert fake.rejected == real.rejected
    real_keys = {e["payload"]["instrument_key"] for e in real.envelopes}
    fake_keys = {e["payload"]["instrument_key"] for e in fake.envelopes}
    assert not real_keys & fake_keys
    assert all(k.startswith("WB") for k in fake_keys)
    assert all("Synthetic" in n for n in fake.names.values())
    assert sorted(e["payload"]["price_date"] for e in fake.envelopes) == sorted(
        e["payload"]["price_date"] for e in real.envelopes
    )
    assert all(e["payload"]["price_minor"] % 5 == 0 for e in fake.envelopes)
    cat = Catalog.model_validate(wi.stand_in_catalog(fake))
    assert cat.sources[0].synthetic and all(i.synthetic for i in cat.instruments)
    assert cat.sources[0].freshness_days is None
    assert wi.stand_ins(real, seed=7).envelopes == fake.envelopes  # deterministic
