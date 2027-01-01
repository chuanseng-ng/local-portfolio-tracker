"""The parser, each case from a workbook built here. All names are invented."""

import datetime as dt
import io
import zipfile
from decimal import Decimal
from typing import Any

import openpyxl.xml
import pytest
from tests.importer.workbook import (
    Sheets,
    build,
    day,
    happy,
    padding,
    rezip,
    txn,
    with_member,
)

from importer import archive
from importer.model import ParsedWorkbook, Problem
from importer.parser import parse_workbook

TODAY = dt.date(2024, 7, 15)
D = Decimal


def parsed(sheets: Sheets | None = None, **kwargs: Any) -> ParsedWorkbook:
    book, problems = parse_workbook(build(sheets, **kwargs), TODAY)
    assert problems == []
    assert book is not None
    return book


def problems_of(data: bytes) -> list[Problem]:
    book, problems = parse_workbook(data, TODAY)
    assert book is None
    assert problems
    return problems


def only_problem(sheets: Sheets) -> Problem:
    problems = problems_of(build(sheets))
    assert len(problems) == 1, problems
    return problems[0]


def check(problem: Problem, sheet: str, row: int | None, *words: str) -> None:
    assert (problem.sheet, problem.row) == (sheet, row), problem
    for word in words:
        assert word in problem.message
    assert problem.message.endswith(".")


def set_cell(sheets: Sheets, sheet: str, row: int, header: str, value: Any) -> None:
    column = [str(h) for h in sheets[sheet][0]].index(header)
    sheets[sheet][row - 1][column] = value


def add(sheets: Sheets, sheet: str, row: list[Any]) -> int:
    """Append a row and return its spreadsheet row number."""
    sheets[sheet].append(row)
    return len(sheets[sheet])


# --- a good file ------------------------------------------------------------


def test_instruments_come_from_the_summaries_and_the_transactions() -> None:
    book = parsed()
    found = {(i.market_code, i.name): i for i in book.instruments}
    assert set(found) == {
        ("SGD", "Orchid Bank"),
        ("SGD", "Harbourfront REIT"),
        ("SGD", "Old Pier Trust"),
        ("USD", "Northwind Tech"),
        ("GBP", "Meridian World Fund"),
        ("TWD", "Lotus Foundry"),
    }
    orchid = found["SGD", "Orchid Bank"]
    assert orchid.category == "Dividend"
    assert orchid.sector == "Banks"
    assert orchid.ticker == "ORC.SI"
    assert orchid.manual_price is None
    assert orchid.annual_dividend_per_unit == D("0.4")
    assert found["USD", "Northwind Tech"].manual_price == D("150.25")
    assert found["USD", "Northwind Tech"].sector is None
    meridian = found["GBP", "Meridian World Fund"]
    assert (meridian.ticker, meridian.manual_price) == (None, D(90))
    assert meridian.annual_dividend_per_unit is None
    gone = found["SGD", "Old Pier Trust"]
    assert (gone.category, gone.ticker, gone.sector) == ("Archive", None, None)


def test_transactions_keep_sheet_order_and_one_spelling() -> None:
    book = parsed()
    sgd = [t for t in book.transactions if t.market_code == "SGD"]
    assert [t.row for t in sgd] == [2, 3, 4, 5, 6, 7]
    dividend = sgd[2]
    assert dividend.instrument_name == "Orchid Bank"
    assert (dividend.type, dividend.units, dividend.price, dividend.fees) == (
        "Div",
        D(100),
        D("0.2"),
        D(0),
    )
    assert dividend.remarks == "Half-year payout"
    assert dividend.date == dt.date(2024, 3, 1)
    split = next(t for t in book.transactions if t.type == "Split")
    assert (split.units, split.price, split.split_ratio) == (D(0), D(0), D(2))


def test_the_other_tabs() -> None:
    book = parsed()
    assert [(c.flow, c.sub_flow, c.amount) for c in book.cash_entries] == [
        ("Inflow", "Savings", D(20000)),
        ("Outflow", "Purchase", D("2701.35")),
    ]
    assert book.cash_entries[1].related_asset == "Northwind Tech"
    assert book.cash_entries[1].conversion_ratio == D("1.35")
    assert book.cash_entries[0].remarks == "Opening"
    assert [h.date for h in book.history] == [
        dt.date(2024, 5, 31),
        dt.date(2024, 6, 30),
    ]
    assert book.history[1].cost == D("4100.55")
    assert book.history[1].expected_annual_dividends == D(95)
    assert book.as_of == dt.date(2024, 6, 30)
    assert [(u.name, u.cost, u.current_value) for u in book.unlisted] == [
        ("Maple Savings Plan", D(5000), D(5600)),
        ("Cedar Bond Note", D(2000), D(2050)),
    ]
    assert [(r.account, r.amount, r.remarks) for r in book.retirement] == [
        ("SRS", D("15300.5"), None),
        ("Ordinary Account", D(40000), None),
        ("Special Account", D("12000.25"), "Top-up in June"),
    ]
    assert {r.pair: r.rate for r in book.rates} == {
        "USD-SGD": D("1.35"),
        "TWD-SGD": D("0.042"),
    }


def test_the_sheets_own_figures_are_kept() -> None:
    book = parsed()
    summary = next(
        f
        for f in book.sheet_figures
        if f.kind == "instrument" and f.name == "Orchid Bank"
    )
    assert (summary.sheet, summary.row, summary.market_code) == (
        "Stock Summary",
        2,
        "SGD",
    )
    assert (summary.units, summary.cost, summary.realised, summary.dividends) == (
        D(60),
        D(603),
        D(75),
        D(20),
    )
    rows = [f for f in book.sheet_figures if f.kind == "transaction"]
    assert len(rows) == len(book.transactions)
    sale = next(f for f in rows if f.sheet == "Transactions" and f.row == 7)
    assert sale.transaction_index is not None
    assert book.transactions[sale.transaction_index].row == 7
    assert (sale.units, sale.cost, sale.realised, sale.dividends) == (
        D(60),
        D(603),
        D(75),
        None,
    )


@pytest.mark.parametrize("value", ["#N/A", "Error", "n/a", None])
def test_an_unreadable_figure_is_only_not_available(value: Any) -> None:
    sheets = happy()
    set_cell(sheets, "Transactions", 2, "Cumulative Cost", value)
    sheets["Stock Summary"][1][6] = value
    book = parsed(sheets)
    figures = [f for f in book.sheet_figures if f.name == "Orchid Bank"]
    assert figures[0].cost is None  # the transaction row comes first
    assert next(f for f in figures if f.kind == "instrument").cost is None


def test_counts_and_padding() -> None:
    book = parsed()
    assert book.skipped_rows["Transactions"] == 2
    assert book.skipped_rows["Stock Summary"] == 1
    assert book.skipped_rows["Cash Register"] == 1
    assert book.skipped_rows["Portfolio History"] == 1
    assert book.history_duplicates == 0
    assert book.counts == {
        "instruments": 6,
        "transactions": 10,
        "cash_entries": 2,
        "history": 2,
        "unlisted": 2,
        "retirement": 3,
        "rates": 2,
    }


def test_no_float_survives() -> None:
    book = parsed()
    for group in (
        book.instruments,
        book.transactions,
        book.cash_entries,
        book.history,
        book.unlisted,
        book.retirement,
        book.rates,
        book.sheet_figures,
    ):
        for item in group:
            assert not any(isinstance(v, float) for v in vars(item).values())


def test_headers_are_found_by_name_and_sheet_names_trimmed() -> None:
    sheets = happy()
    sheets["Transactions"] = [list(reversed(row)) for row in sheets["Transactions"]]
    sheets["Transactions"][0] = [f"  {h.upper()} " for h in sheets["Transactions"][0]]
    sheets = {f" {name} ": rows for name, rows in sheets.items()}
    assert parsed(sheets, cached={(" Ref ", "B1"): 1.35}).counts["transactions"] == 10


def test_dates_and_numbers_typed_as_text() -> None:
    sheets = happy()
    set_cell(sheets, "Transactions", 2, "Date", "2 Jan 2024")
    set_cell(sheets, "Transactions", 2, "Transacted Price (per unit)", "$10.00")
    set_cell(sheets, "Transactions", 2, "Fees", "$5")
    set_cell(sheets, "Transactions", 3, "Date", "2024-02-01")
    first = parsed(sheets).transactions[0]
    assert (first.date, first.price, first.fees) == (
        dt.date(2024, 1, 2),
        D(10),
        D(5),
    )


def test_amounts_are_cut_to_what_the_app_holds() -> None:
    sheets = happy()
    set_cell(sheets, "Transactions", 3, "Transacted Units", 1000.000000001)
    set_cell(sheets, "Transactions", 3, "Fees", 0.1 + 0.2)
    reit = parsed(sheets).transactions[1]
    assert (reit.units, reit.fees) == (D(1000), D("0.3"))


def test_an_instrument_spelt_two_ways_is_one() -> None:
    sheets = happy()
    sheets["Stock Summary"][1][1] = "ORCHID   BANK"
    book = parsed(sheets)
    names = [i.name for i in book.instruments if i.market_code == "SGD"]
    assert sorted(names) == ["Harbourfront REIT", "ORCHID BANK", "Old Pier Trust"]
    assert {t.instrument_name for t in book.transactions if t.row in (2, 4, 7)} >= {
        "ORCHID BANK"
    }


def test_a_manual_update_date_that_is_not_there_means_today() -> None:
    for value in (None, "soon"):
        sheets = happy()
        sheets["Portfolio Summary"][0][1] = value
        assert parsed(sheets).as_of == TODAY


def test_the_later_of_two_history_rows_wins() -> None:
    sheets = happy()
    add(sheets, "Portfolio History", [day(2024, 5, 31), 1, 2, 3, 4, 5, 6, 7])
    book = parsed(sheets)
    assert book.history_duplicates == 1
    assert [h.cost for h in book.history] == [D(1), D("4100.55")]


# --- formulas ---------------------------------------------------------------


def test_formulas_are_collected() -> None:
    book = parsed()
    assert {(f.sheet, f.cell): f.formula for f in book.formulas} == {
        ("Portfolio Summary", "B4"): "=SUM('Cash Register'!D2:D9)",
        ("Portfolio Summary", "C4"): "=B4",
        ("Portfolio Summary", "B5"): "='Stock Summary USD'!G2*Ref!B1",
        ("Ref", "B1"): '=GOOGLEFINANCE("CURRENCY:USDSGD")',
        ("Yrly", "B2"): "=SUM(Transactions!J2:J99)",
        ("Yrly", "C2"): "='Stock Summary'!H2",
    }


def test_a_workbook_of_values_has_no_formulas() -> None:
    sheets = happy()
    sheets["Portfolio Summary"][3][1:3] = [1, 2]
    sheets["Portfolio Summary"][4][1] = 3
    sheets["Ref"][0][1] = 1.35
    del sheets["Yrly"]
    assert parsed(sheets).formulas == ()


def test_formulas_are_limited_in_length_and_number() -> None:
    sheets = happy()
    sheets["Yrly"][1] = ["=" + "1+" * 400 + "1"] * 80
    book = parsed(sheets)
    assert len(book.formulas) == 60
    assert max(len(f.formula) for f in book.formulas) == 500
    # The rates' own are not crowded out.
    assert ("Ref", "B1") in {(f.sheet, f.cell) for f in book.formulas}


# --- rows that cannot be read -----------------------------------------------


@pytest.mark.parametrize(
    ("header", "value", "word"),
    [
        ("Date", None, "Date"),
        ("Date", "02/01/2024", "02/01/2024"),
        ("Date", day(2024, 7, 16), "future"),
        ("Date", "#REF!", "#REF!"),
        ("Type", None, "Type"),
        ("Type", "Gift", "Gift"),
        ("Type", "#N/A", "#N/A"),
        ("Stock", None, "Stock"),
        ("Stock", "Error", "Error"),
        ("Stock", "x" * 201, "200"),
        ("Transacted Units", None, "Transacted Units"),
        ("Transacted Units", 0, "Transacted Units"),
        ("Transacted Units", -1, "Transacted Units"),
        ("Transacted Units", "#DIV/0!", "#DIV/0!"),
        ("Transacted Price (per unit)", None, "Price"),
        ("Transacted Price (per unit)", "ten", "ten"),
        ("Fees", "Error", "Fees"),
        ("Fees", -1, "Fees"),
        ("Remarks", "#REF!", "Remarks"),
    ],
)
def test_a_bad_transaction_cell(header: str, value: Any, word: str) -> None:
    sheets = happy()
    set_cell(sheets, "Transactions", 3, header, value)
    check(only_problem(sheets), "Transactions", 3, word)


@pytest.mark.parametrize("ratio", [None, 0, -2, "#N/A"])
def test_a_split_needs_its_ratio(ratio: Any) -> None:
    sheets = happy()
    set_cell(sheets, "Transactions USD", 3, "Stock Split Ratio", ratio)
    check(only_problem(sheets), "Transactions USD", 3, "Split Ratio")


def test_a_padding_row_is_one_with_no_date_type_or_stock() -> None:
    sheets = happy()
    row = padding()
    row[2] = "Orchid Bank"
    number = add(sheets, "Transactions", row)
    found = problems_of(build(sheets))
    assert {(p.sheet, p.row) for p in found} == {("Transactions", number)}


def test_selling_more_than_is_held() -> None:
    sheets = happy()
    # The owner's rule: it sells what is held. See test_awkward_rows.py.
    set_cell(sheets, "Transactions", 7, "Transacted Units", 101)
    set_cell(sheets, "Transactions", 7, "Cumulative Units", -1)
    book, problems = parse_workbook(build(sheets), TODAY)
    assert problems == []
    assert book is not None
    assert [(a.sheet, a.row, a.kind) for a in book.adjustments] == [
        ("Transactions", 7, "sell_reduced")
    ]


@pytest.mark.parametrize(
    ("column", "value", "word"),
    [
        (0, "Speculative", "Speculative"),
        (0, None, "Category"),
        (2, "#N/A", "Yahoo Quote"),
        (2, "...", "ticker"),
        (2, "A" * 21, "20"),
        (3, "#REF!", "Manual Price"),
        (3, -1, "Manual Price"),
        (4, "Error", "Last DPU"),
        (9, "s" * 41, "40"),
        (9, "#N/A", "Category"),
    ],
)
def test_a_bad_summary_cell(column: int, value: Any, word: str) -> None:
    sheets = happy()
    sheets["Stock Summary"][2][column] = value
    check(only_problem(sheets), "Stock Summary", 3, word)


def test_two_summary_rows_for_one_instrument() -> None:
    sheets = happy()
    sheets["Stock Summary"].append(
        ["Growth", "orchid BANK", None, None, None, 0, 0, 0, 0, None]
    )
    check(only_problem(sheets), "Stock Summary", 5, "already")


@pytest.mark.parametrize(
    ("column", "value", "word"),
    [
        (0, None, "Date"),
        (0, "01/02/2024", "01/02/2024"),
        (1, None, "Money Flow"),
        (1, "Sideways", "Sideways"),
        (2, "#N/A", "Sub Money Flow"),
        (3, None, "Amount"),
        (3, "Error", "Amount"),
        (5, "#REF!", "Ratio"),
    ],
)
def test_a_bad_cash_cell(column: int, value: Any, word: str) -> None:
    sheets = happy()
    sheets["Cash Register"][2][column] = value
    check(only_problem(sheets), "Cash Register", 3, word)


def test_negative_cash_amounts_are_read_and_refused() -> None:
    sheets = happy()
    sheets["Cash Register"][1][3] = "-$12.00"
    sheets["Cash Register"][2][3] = "($12.00)"
    found = problems_of(build(sheets))
    assert [(p.sheet, p.row) for p in found] == [
        ("Cash Register", 2),
        ("Cash Register", 3),
    ]
    assert all("is negative" in p.message for p in found)


@pytest.mark.parametrize(
    ("column", "value", "word"),
    [
        (0, "June", "June"),
        (1, None, "Portfolio Cost"),
        (2, "#N/A", "Portfolio Value"),
        (7, "Error", "Expected Annual Dividends"),
    ],
)
def test_a_bad_history_cell(column: int, value: Any, word: str) -> None:
    sheets = happy()
    sheets["Portfolio History"][2][column] = value
    check(only_problem(sheets), "Portfolio History", 3, word)


@pytest.mark.parametrize(
    ("row", "column", "value", "word"),
    [
        (9, 5, "#N/A", "cost"),
        (10, 6, "lots", "current value"),
        (14, 5, "Error", "SRS"),
        (17, 5, "#REF!", "amount"),
    ],
)
def test_a_bad_labelled_figure(row: int, column: int, value: Any, word: str) -> None:
    sheets = happy()
    sheets["Portfolio Summary"][row - 1][column] = value
    check(only_problem(sheets), "Portfolio Summary", row, word)


def test_the_unlisted_table_must_be_there() -> None:
    sheets = happy()
    sheets["Portfolio Summary"][7][4] = "Something else"
    check(only_problem(sheets), "Portfolio Summary", None, "Unlisted Securities")


@pytest.mark.parametrize("value", [None, "#N/A", "soon", 0, -1.2])
def test_a_bad_rate(value: Any) -> None:
    sheets = happy()
    sheets["Ref"][0][2] = value
    check(only_problem(sheets), "Ref", 1, "TWD-SGD")


def test_several_problems_are_reported_together() -> None:
    sheets = happy()
    set_cell(sheets, "Transactions", 2, "Fees", "x")
    sheets["Cash Register"][1][1] = "x"
    sheets["Ref"][0][2] = "x"
    found = problems_of(build(sheets))
    assert {(p.sheet, p.row) for p in found} == {
        ("Transactions", 2),
        ("Cash Register", 2),
        ("Ref", 1),
    }


def test_at_most_200_problems_are_listed() -> None:
    sheets = happy()
    for _ in range(230):
        add(sheets, "Cash Register", [day(2024, 1, 1), "x", None, 1])
    found = problems_of(build(sheets))
    assert len(found) == 201
    assert found[-1] == Problem("", None, "And 30 more problems.")


# --- files that are refused -------------------------------------------------


def one_message(data: bytes) -> str:
    (problem,) = problems_of(data)
    assert (problem.sheet, problem.row) == ("", None)
    return problem.message


@pytest.mark.parametrize("data", [b"", b"Date,Type,Stock\n", b"PK\x03\x04 cut short"])
def test_not_a_zip(data: bytes) -> None:
    assert one_message(data) == "This file is not an .xlsx workbook."


def test_a_zip_that_is_not_a_workbook() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as made:
        made.writestr("notes.txt", "hello")
    assert one_message(out.getvalue()) == "This file is not an .xlsx workbook."


def test_an_old_or_encrypted_workbook() -> None:
    data = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600)
    assert "password" in one_message(data)


def test_an_encrypted_member() -> None:
    data = bytearray(build())
    # Set the "encrypted" bit of the first entry in the zip directory.
    data[data.index(b"PK\x01\x02") + 8] |= 1
    assert "password" in one_message(bytes(data))


def test_macros() -> None:
    data = with_member(build(), "xl/vbaProject.bin", b"x")
    assert "macros" in one_message(data)


def test_larger_than_10_mb() -> None:
    assert "10 MB" in one_message(b"PK" + bytes(10 * 1024 * 1024))


def test_unpacks_to_too_much() -> None:
    data = with_member(build(), "xl/media/blank.bin", bytes(101 * 1024 * 1024))
    assert len(data) < 10 * 1024 * 1024
    assert "100 MB" in one_message(data)


def test_too_many_members() -> None:
    data = build()
    out = io.BytesIO(data)
    with zipfile.ZipFile(out, "a") as made:
        for number in range(archive.MAX_MEMBERS):
            made.writestr(f"extra/{number}", b"")
    assert "too many" in one_message(out.getvalue())


def test_more_than_40_sheets() -> None:
    sheets = happy()
    for number in range(40):
        sheets[f"Spare {number}"] = [["x"]]
    assert "40 sheets" in one_message(build(sheets))


@pytest.mark.parametrize("sheet", ["Transactions", "Spare"])
def test_more_than_20000_rows(sheet: str) -> None:
    sheets = happy()
    rows = sheets.setdefault(sheet, [["x"]])
    rows.extend([] for _ in range(20_000 - len(rows)))
    rows.append(padding())
    assert one_message(build(sheets)) == f"The sheet {sheet} has more than 20,000 rows."


def test_a_damaged_part() -> None:
    data = rezip(build(), {"xl/worksheets/sheet1.xml": lambda *_: b"<worksheet"})
    assert "could not be read" in one_message(data)


def test_entities_are_not_expanded() -> None:
    assert openpyxl.xml.DEFUSEDXML
    attack = (
        b'<?xml version="1.0"?><!DOCTYPE w [<!ENTITY a "aaaaaaaaaa">]>'
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/'
        b'2006/main"><sheetData><row r="1"><c r="A1" t="str"><v>&a;</v></c></row>'
        b"</sheetData></worksheet>"
    )
    data = rezip(build(), {"xl/worksheets/sheet1.xml": lambda *_: attack})
    assert "could not be read" in one_message(data)


@pytest.mark.parametrize(
    "sheet",
    [
        "Transactions",
        "Transactions USD",
        "Stock Summary TWD",
        "Cash Register",
        "Portfolio History",
        "Portfolio Summary",
        "Ref",
    ],
)
def test_a_missing_sheet(sheet: str) -> None:
    sheets = happy()
    del sheets[sheet]
    found = problems_of(build(sheets))
    assert Problem(sheet, None, f"The sheet {sheet} is missing.") in found


@pytest.mark.parametrize(
    ("sheet", "header"),
    [
        ("Transactions", "Fees"),
        ("Transactions GBP", "Cumulative Cost"),
        ("Stock Summary", "Yahoo Quote"),
        ("Cash Register", "Remarks"),
        ("Portfolio History", "Cash"),
    ],
)
def test_a_missing_header(sheet: str, header: str) -> None:
    sheets = happy()
    set_cell(sheets, sheet, 1, header, "Renamed")
    check(only_problem(sheets), sheet, 1, header)


def test_without_transactions_in_a_market_there_is_nothing_wrong() -> None:
    sheets = happy()
    sheets["Transactions TWD"] = sheets["Transactions TWD"][:1]
    sheets["Transactions TWD"].append(txn(None, None, None))
    assert parsed(sheets).counts["transactions"] == 9
