"""How input cells are read, and what is refused. Invented data only."""

import datetime as dt
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from tests.importer.workbook import Sheets, build, day, happy, rezip, txn

from domain.ledger import compute_position
from domain.reconcile import reconcile
from importer.cells import CellError, parse_number
from importer.model import ParsedWorkbook, Problem
from importer.parser import ledger_txn, parse_workbook
from importer.service import run_import
from setup.db import connect, migrate

D = Decimal
TODAY = dt.date(2024, 7, 15)
NOW = dt.datetime(2024, 7, 15, 7, 30, tzinfo=dt.UTC)
NAME = "Fern Estate"
UNSAVED = (
    "has a formula with no saved value. Open the file in Google Sheets or Excel, "
    "save it, and try again."
)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "portfolio.db")
    migrate(connection)
    yield connection
    connection.close()


def parsed(sheets: Sheets, **kwargs: Any) -> ParsedWorkbook:
    book, problems = parse_workbook(build(sheets, **kwargs), TODAY)
    assert problems == []
    assert book is not None
    return book


def problems_of(data: bytes) -> list[Problem]:
    book, problems = parse_workbook(data, TODAY)
    assert book is None
    return problems


def only_problem(sheets: Sheets) -> Problem:
    problems = problems_of(build(sheets))
    assert len(problems) == 1, problems
    return problems[0]


def units_of(book: ParsedWorkbook, name: str) -> Decimal:
    history = [ledger_txn(t) for t in book.transactions if t.instrument_name == name]
    return compute_position(history).units


# --- split ratios -----------------------------------------------------------


def test_a_ratio_is_kept_as_the_cell_holds_it() -> None:
    sheets = happy()
    sheets["Transactions USD"][2][6] = 1 / 3
    split = next(t for t in parsed(sheets).transactions if t.type == "Split")
    assert split.split_ratio == D("0.3333333333333333")


def test_selling_all_after_a_third_split_needs_no_adjustment() -> None:
    sheets = happy()
    sheets["Transactions"][1:1] = [
        txn(day(2024, 1, 5), "Buy", NAME, 300, 1, None, None, 300),
        txn(day(2024, 1, 6), "Split", NAME, ratio=1 / 3, total_units=100),
        txn(day(2024, 1, 7), "Sell", NAME, 100, 4, None, None, 0),
    ]
    book = parsed(sheets)
    assert book.adjustments == ()
    assert units_of(book, NAME) == 0


def test_a_large_holding_split_by_a_third_reconciles(
    conn: sqlite3.Connection,
) -> None:
    sheets = happy()
    sheets["Transactions"][1:1] = [
        txn(day(2024, 1, 5), "Buy", NAME, 3_000_000, 1, None, None, 3_000_000),
        txn(day(2024, 1, 6), "Split", NAME, ratio=1 / 3, total_units=1_000_000),
    ]
    sheets["Stock Summary"].insert(
        1, ["Growth", NAME, None, None, None, 1_000_000, 3_000_000, 0, 0]
    )
    found = reconcile(conn, run_import(conn, parsed(sheets), "a.xlsx", NOW))
    assert found.matches
    assert found.explained == 0


@pytest.mark.parametrize(
    ("bought", "ratio", "sold"),
    [
        # The ledger's rounding leaves the holding 0.00000001 short...
        (300_000_000, 1 / 3, 100_000_000),
        # ...or over.
        (100.00000001, None, 100),
    ],
)
def test_a_sell_within_a_millionth_of_the_holding_sells_all_of_it(
    bought: float, ratio: float | None, sold: int
) -> None:
    sheets = happy()
    rows = [txn(day(2024, 1, 5), "Buy", NAME, bought, 1)]
    if ratio:
        rows.append(txn(day(2024, 1, 6), "Split", NAME, ratio=ratio))
    rows.append(txn(day(2024, 1, 7), "Sell", NAME, sold, 4))
    sheets["Transactions"][1:1] = rows
    book = parsed(sheets)
    assert book.adjustments == ()
    assert units_of(book, NAME) == 0


def test_more_than_a_millionth_over_is_still_reduced() -> None:
    sheets = happy()
    sheets["Transactions"][1:1] = [
        txn(day(2024, 1, 5), "Buy", NAME, 100, 1),
        txn(day(2024, 1, 7), "Sell", NAME, 100.000002, 4),
    ]
    assert [a.kind for a in parsed(sheets).adjustments] == ["sell_reduced"]


# --- crypto names -----------------------------------------------------------


def crypto_row(name: str) -> list[Any]:
    return ["Growth", name, None, None, None, 0, 0, 0, 0, "Crypto"]


@pytest.mark.parametrize(
    ("sheet", "other", "name"),
    [
        ("Stock Summary USD", "Stock Summary", "  ORCHID bank "),
        # Named only by its transactions.
        ("Stock Summary USD", "Transactions", "old pier TRUST"),
        ("Stock Summary", "Stock Summary USD", "Northwind Tech"),
    ],
)
def test_a_crypto_name_used_elsewhere_is_a_problem(
    sheet: str, other: str, name: str
) -> None:
    sheets = happy()
    sheets[sheet].insert(1, crypto_row(name))
    problem = only_problem(sheets)
    assert (problem.sheet, problem.row) == (sheet, 2)
    assert problem.message.endswith(
        f"is crypto on {sheet} and not on {other}; rename one so its cash rows "
        "can be told apart."
    )


# --- formulas without a saved value -----------------------------------------


@pytest.mark.parametrize(
    ("sheet", "row", "column", "words"),
    [
        ("Transactions", 2, 0, "Date"),
        ("Transactions", 2, 3, "Transacted Units"),
        ("Transactions", 2, 5, "Fees"),
        ("Transactions", 2, 10, "Remarks"),
        ("Transactions USD", 3, 6, "Stock Split Ratio"),
        ("Stock Summary", 2, 0, "The Category in column A"),
        ("Stock Summary", 2, 1, "Stock Name"),
        ("Stock Summary", 2, 2, "Yahoo Quote"),
        ("Stock Summary", 2, 3, "Manual Price"),
        ("Stock Summary", 2, 9, "Category"),
        ("Cash Register", 2, 0, "Date"),
        ("Cash Register", 2, 3, "Amount (Base Currency)"),
        ("Cash Register", 2, 4, "Corresponding Asset"),
        ("Portfolio History", 2, 3, "Cash"),
        ("Portfolio Summary", 1, 1, "The Manual Update Date"),
        ("Portfolio Summary", 9, 4, "The name in the unlisted table"),
        ("Portfolio Summary", 9, 5, "The cost of Maple Savings Plan"),
        ("Portfolio Summary", 9, 6, "The current value of Maple Savings Plan"),
        ("Portfolio Summary", 14, 5, "The SRS balance"),
        ("Portfolio Summary", 17, 4, "The CPF account"),
        ("Portfolio Summary", 17, 5, "The amount of Ordinary Account"),
        ("Portfolio Summary", 18, 6, "The remarks for Special Account"),
        ("Ref", 1, 2, "The rate for TWD-SGD"),
    ],
)
def test_an_input_formula_with_no_saved_value(
    sheet: str, row: int, column: int, words: str
) -> None:
    sheets = happy()
    sheets[sheet][row - 1][column] = "=1+1"
    problem = only_problem(sheets)
    assert (problem.sheet, problem.row) == (sheet, row)
    assert problem.message == f"{words} {UNSAVED}"


def test_a_figure_formula_with_no_saved_value_is_only_not_available() -> None:
    sheets = happy()
    sheets["Transactions"][1][8] = "=1+1"
    sheets["Stock Summary"][1][6] = "=1+1"
    figures = [f for f in parsed(sheets).sheet_figures if f.name == "Orchid Bank"]
    assert {f.cost for f in figures if f.row == 2} == {None}


def test_a_saved_empty_string_is_blank() -> None:
    sheets = happy()
    sheets["Transactions"][1][5] = '=""'  # Fees of row 2

    def saved(_name: str, content: bytes) -> bytes:
        old = b'<c r="F2"><f>""</f><v /></c>'
        assert old in content
        return content.replace(old, b'<c r="F2" t="str"><f>""</f><v></v></c>')

    data = rezip(build(sheets), {"xl/worksheets/sheet1.xml": saved})
    book, problems = parse_workbook(data, TODAY)
    assert problems == []
    assert book is not None
    assert book.transactions[0].fees == 0


def test_a_blank_cpf_amount_is_a_problem() -> None:
    sheets = happy()
    sheets["Portfolio Summary"][16][5] = None
    assert only_problem(sheets) == Problem(
        "Portfolio Summary", 17, "The amount of Ordinary Account is blank."
    )


# --- amounts typed as text --------------------------------------------------


@pytest.mark.parametrize(
    ("value", "symbol"),
    [("$5", "S$"), ("S$5", "S$"), ("US$5", "US$"), ("-NT$5", "NT$"), ("5", "S$")],
)
def test_a_sheets_own_symbol(value: str, symbol: str) -> None:
    assert parse_number(value, symbol) is not None


@pytest.mark.parametrize(
    ("value", "symbol"),
    [("US$5", "S$"), ("S$5", "US$"), ("NT$5", "US$"), ("HK$5", "S$"), ("5 SGD", "S$")],
)
def test_another_currency_is_refused(value: str, symbol: str) -> None:
    with pytest.raises(CellError) as refused:
        parse_number(value, symbol)
    assert value in str(refused.value)


def test_a_percent_sign_is_refused_where_none_is_meant() -> None:
    with pytest.raises(CellError):
        parse_number("5%", percent=False)


@pytest.mark.parametrize(
    ("sheet", "row", "column", "value"),
    [
        ("Transactions", 2, 4, "US$10"),
        ("Transactions USD", 2, 4, "S$200"),
        ("Transactions GBP", 2, 4, "S$80"),
        ("Transactions TWD", 2, 4, "US$30"),
        ("Stock Summary", 2, 3, "US$1"),
        ("Cash Register", 2, 3, "US$20000"),
        ("Portfolio History", 2, 1, "US$4000"),
        ("Portfolio Summary", 14, 5, "US$1"),
        ("Transactions", 2, 3, "100%"),
        ("Transactions", 2, 4, "10%"),
        ("Transactions", 2, 5, "5%"),
        ("Cash Register", 2, 3, "2%"),
        ("Cash Register", 3, 5, "135%"),
        ("Ref", 1, 2, "4.2%"),
    ],
)
def test_a_wrong_symbol_or_a_percentage_in_a_sheet(
    sheet: str, row: int, column: int, value: str
) -> None:
    sheets = happy()
    sheets[sheet][row - 1][column] = value
    problem = only_problem(sheets)
    assert (problem.sheet, problem.row) == (sheet, row)
    assert f'"{value}"' in problem.message


def test_us_dollars_on_the_london_sheet() -> None:
    sheets = happy()
    sheets["Transactions GBP"][1][4] = "US$80"
    assert parsed(sheets).transactions


def test_a_long_cell_is_cut_in_the_message() -> None:
    sheets = happy()
    sheets["Transactions"][1][4] = "HK$" + "9" * 200
    assert len(only_problem(sheets).message) < 150


@pytest.mark.parametrize("value", [-12, "-$12.00", "($12.00)"])
def test_a_negative_cash_amount_is_a_problem(value: Any) -> None:
    sheets = happy()
    sheets["Cash Register"][1][3] = value
    problem = only_problem(sheets)
    assert (problem.sheet, problem.row) == ("Cash Register", 2)
    assert "use Outflow for money going out" in problem.message


# --- the rest ---------------------------------------------------------------


@pytest.mark.parametrize("value", [0, "0.00", "$0"])
def test_a_manual_price_of_nothing_is_none(value: Any) -> None:
    sheets = happy()
    sheets["Stock Summary USD"][1][3] = value
    found = next(i for i in parsed(sheets).instruments if i.market_code == "USD")
    assert found.manual_price is None


def test_an_as_of_date_in_the_future_is_replaced() -> None:
    sheets = happy()
    sheets["Portfolio Summary"][0][1] = day(2030, 1, 2)
    book = parsed(sheets)
    assert book.as_of == TODAY
    (change,) = book.adjustments
    assert (change.sheet, change.row, change.kind) == (
        "Portfolio Summary",
        1,
        "as_of_replaced",
    )
    assert "2 Jan 2030" in change.message
    assert "15 Jul 2024" in change.message


def test_two_rates_for_one_pair_that_differ_are_a_problem() -> None:
    sheets = happy()
    sheets["Ref"] += [[None, 0.05], [None, "TWD-SGD"]]
    problem = only_problem(sheets)
    assert (problem.sheet, problem.row) == ("Ref", 3)
    assert problem.message == (
        "TWD-SGD has the rate 0.042 in one cell and 0.05 in another."
    )


def test_the_same_rate_twice_is_fine() -> None:
    sheets = happy()
    sheets["Ref"] += [[None, 0.042], [None, "TWD-SGD"]]
    assert len(parsed(sheets).rates) == 2
