"""The owner's rules for awkward rows: crypto left out, an oversell reduced.

Invented names and figures only.
"""

import datetime as dt
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from tests.importer.workbook import Sheets, build, day, happy, txn

from domain.ledger import compute_position
from domain.reconcile import reconcile
from importer.model import Adjustment, ParsedWorkbook, Problem
from importer.parser import ledger_txn, parse_workbook
from importer.service import run_import
from repository import imports, instruments, transactions
from setup.db import connect, migrate

D = Decimal
TODAY = dt.date(2024, 7, 15)
NOW = dt.datetime(2024, 7, 15, 7, 30, tzinfo=dt.UTC)


def parsed(sheets: Sheets) -> ParsedWorkbook:
    book, problems = parse_workbook(build(sheets), TODAY)
    assert problems == []
    assert book is not None
    return book


def problems_of(sheets: Sheets) -> list[Problem]:
    book, problems = parse_workbook(build(sheets), TODAY)
    assert book is None
    return problems


def summary_row(name: str, sector: Any, **cells: Any) -> list[Any]:
    return [
        cells.get("category", "Growth"),
        name,
        cells.get("quote", "BTB-USD"),
        None,
        None,
        cells.get("units", 0),
        0,
        0,
        0,
        sector,
    ]


def cash_row(asset: str | None, amount: int = 100) -> list[Any]:
    return [day(2024, 2, 2), "Outflow", "Purchase", amount, asset, None, None]


def add_crypto(sheets: Sheets, name: str = "Bitby Coin", sector: str = "Crypto") -> int:
    """Put a crypto row on the SGD summary and return its row number."""
    sheets["Stock Summary"].insert(1, summary_row(name, sector))
    return 2


def adjustments(book: ParsedWorkbook, kind: str) -> list[Adjustment]:
    return [item for item in book.adjustments if item.kind == kind]


def units_of(book: ParsedWorkbook, name: str) -> Decimal:
    history = [ledger_txn(t) for t in book.transactions if t.instrument_name == name]
    return compute_position(history).units


def test_a_workbook_without_awkward_rows_has_no_adjustments() -> None:
    assert parsed(happy()).adjustments == ()


# --- crypto is left out --------------------------------------------------------


def test_a_crypto_row_goes_with_its_transactions_and_cash_rows() -> None:
    sheets = happy()
    row = add_crypto(sheets)
    sheets["Transactions"][1:1] = [
        txn(day(2024, 1, 5), "Buy", "Bitby Coin", 2, 300),
        # Not even read: nothing about it can be a problem.
        txn("not a date", "Stake", "bitby  COIN", "#REF!"),
    ]
    sheets["Cash Register"][1:1] = [
        cash_row(" bitby coin "),
        cash_row("Orchid Bank"),
        cash_row(None),
    ]
    book = parsed(sheets)
    assert "Bitby Coin" not in {item.name for item in book.instruments}
    assert len(book.transactions) == 10
    assert all(t.instrument_name != "Bitby Coin" for t in book.transactions)
    assert [e.related_asset for e in book.cash_entries] == [
        "Orchid Bank",
        None,
        None,
        "Northwind Tech",
    ]
    assert all(figure.name != "Bitby Coin" for figure in book.sheet_figures)
    assert book.adjustments == (
        Adjustment(
            "Stock Summary",
            row,
            "Bitby Coin",
            "left_out",
            "Bitby Coin is crypto, so it is left out, with 2 transaction rows "
            "and 1 cash row.",
        ),
    )


def test_a_crypto_row_with_nothing_recorded_is_still_named() -> None:
    sheets = happy()
    add_crypto(sheets, sector="  cRyPtO ")
    [change] = parsed(sheets).adjustments
    assert change.message == (
        "Bitby Coin is crypto, so it is left out, with 0 transaction rows and "
        "0 cash rows."
    )


def test_a_crypto_name_of_another_markets_instrument_is_a_problem() -> None:
    # Its cash rows could not be told apart, so nothing is dropped silently.
    sheets = happy()
    sheets["Stock Summary USD"].insert(1, summary_row("Orchid Bank", "Crypto"))
    (problem,) = problems_of(sheets)
    assert (problem.sheet, problem.row) == ("Stock Summary USD", 2)


@pytest.mark.parametrize("crypto_first", [True, False])
def test_a_name_both_crypto_and_not_is_a_problem(crypto_first: bool) -> None:
    sheets = happy()
    rows = sheets["Stock Summary"]
    rows.insert(1 if crypto_first else 2, summary_row("orchid bank", "Crypto"))
    found = problems_of(sheets)
    assert any("Crypto on one row and not on another" in p.message for p in found)


# --- a sell of more than is held -----------------------------------------------


def test_an_oversell_is_reduced_and_later_rows_still_follow() -> None:
    sheets = happy()
    sheets["Transactions"][6][3] = 150  # row 7: 100 are held
    sheets["Transactions"][6][7] = -50  # its running total, from the typed units
    workbook_rows = sheets["Transactions"]
    workbook_rows[7:7] = [
        txn(day(2024, 6, 4), "Buy", "Orchid Bank", 10, 11),
        txn(day(2024, 6, 5), "Sell", "Orchid Bank", 4, 12),
    ]
    book = parsed(sheets)
    sells = [
        t
        for t in book.transactions
        if t.instrument_name == "Orchid Bank" and t.type == "Sell"
    ]
    assert [t.units for t in sells] == [D(100), D(4)]
    assert (sells[0].price, sells[0].fees) == (D(12), D(3))
    assert units_of(book, "Orchid Bank") == D(6)
    assert book.adjustments == (
        Adjustment(
            "Transactions",
            7,
            "Orchid Bank",
            "sell_reduced",
            "Orchid Bank: the sheet sells 150 units on 3 Jun 2024 when 100 are "
            "held, so 100 are imported.",
        ),
    )


def test_a_split_before_the_oversell_counts() -> None:
    sheets = happy()
    sheets["Transactions USD"].insert(
        3, txn(day(2024, 6, 1), "Sell", "Northwind Tech", 25, 100)
    )
    book = parsed(sheets)
    [change] = adjustments(book, "sell_reduced")
    assert "sells 25 units" in change.message
    assert "20 are imported" in change.message
    assert units_of(book, "Northwind Tech") == 0


def test_rows_are_taken_in_date_order_not_sheet_order() -> None:
    sheets = happy()
    # Above the buy in the sheet, and after it in time: nothing to reduce.
    sheets["Transactions"].insert(
        1, txn(day(2024, 6, 10), "Sell", "Orchid Bank", 60, 12)
    )
    assert adjustments(parsed(sheets), "sell_reduced") == []


def test_a_sell_with_nothing_held_is_a_problem() -> None:
    sheets = happy()
    sheets["Transactions"].insert(
        7, txn(day(2024, 7, 1), "Sell", "Old Pier Trust", 5, 2)
    )
    [problem] = problems_of(sheets)
    assert (problem.sheet, problem.row) == ("Transactions", 8)
    assert "Cannot sell 5 units: only 0 held" in problem.message


def test_an_oversell_of_a_crypto_name_is_only_left_out() -> None:
    sheets = happy()
    add_crypto(sheets)
    sheets["Transactions"][1:1] = [
        txn(day(2024, 1, 5), "Buy", "Bitby Coin", 2, 300),
        txn(day(2024, 1, 6), "Sell", "Bitby Coin", 9, 300),
    ]
    assert [change.kind for change in parsed(sheets).adjustments] == ["left_out"]


# --- a ticker written with a colon ----------------------------------------------


def with_ticker(quote: str) -> ParsedWorkbook:
    sheets = happy()
    sheets["Stock Summary"].insert(1, summary_row("Fern Holding", None, quote=quote))
    return parsed(sheets)


def ticker_of(book: ParsedWorkbook) -> str | None:
    [item] = [i for i in book.instruments if i.name == "Fern Holding"]
    return item.ticker


@pytest.mark.parametrize(
    ("typed", "read"),
    [
        ("ABCD:L", "ABCD.L"),
        ("XY12:SI", "XY12.SI"),
        (" abcd:l ", "ABCD.L"),
        ("XY12:TWO", "XY12.TWO"),
        ("0005:HK", "0005.HK"),
        ("ABCD:AX", "ABCD.AX"),
    ],
)
def test_a_colon_before_the_suffix_becomes_a_dot(typed: str, read: str) -> None:
    book = with_ticker(typed)
    assert ticker_of(book) == read
    assert book.adjustments == (
        Adjustment(
            "Stock Summary",
            2,
            "Fern Holding",
            "ticker_corrected",
            f"Fern Holding: the ticker {typed.strip().upper()} is imported as "
            f"{read}, the form the price feed uses.",
        ),
    )


@pytest.mark.parametrize(
    "typed",
    [
        "LON:ABCD",
        "LON:ABC",
        "SGX:D05",
        "NYSE:IBM",
        "ABCD:LSEX",
        "A:B:L",
        "ABCD.L",
        "NYSEARCA:VOO",
        "ARCA:SPY",
        "TSX:RY",
        "BIT:ENI",
        "KLSE:MAY",
        "OTC:F",
        "BTC:USD",
        "ETH:SGD",
    ],
)
def test_other_tickers_are_left_as_they_are(typed: str) -> None:
    book = with_ticker(typed)
    assert ticker_of(book) == typed
    assert book.adjustments == ()


def test_a_corrected_ticker_explains_no_difference(conn: Any) -> None:
    sheets = happy()
    sheets["Stock Summary"][1][2] = "ORCH:SI"  # Orchid Bank
    sheets["Stock Summary"][1][6] = 999  # its cost
    found = reconcile(conn, run_import(conn, parsed(sheets), "p.xlsx", NOW))
    assert not found.matches
    assert found.explained == 0
    assert found.changed == {}


# --- written down, and compared ------------------------------------------------


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[Any]:
    connection = connect(tmp_path / "portfolio.db")
    migrate(connection)
    yield connection
    connection.close()


def oversold() -> ParsedWorkbook:
    """The sheet sells 101 of 100, and works out its figures from that."""
    sheets = happy()
    add_crypto(sheets)
    sheets["Transactions"][7 - 1][3] = 101
    sheets["Transactions"][7 - 1][7] = -1  # its running units
    sheets["Stock Summary"][2][5] = -1  # Orchid Bank, below the crypto row
    return parsed(sheets)


def test_the_changes_are_stored_with_the_run(conn: Any) -> None:
    book = oversold()
    run = imports.get_run(conn, run_import(conn, book, "p.xlsx", NOW))
    assert run is not None
    assert run.adjustments == book.adjustments
    assert len(run.adjustments) == 2
    assert instruments.find_by_name(conn, "SGD", "Bitby Coin") is None
    orchid = instruments.find_by_name(conn, "SGD", "Orchid Bank")
    assert orchid is not None
    assert transactions.list_for_instrument(conn, orchid.id)[-1].units == D(100)


def test_a_reduced_instruments_differences_are_explained(conn: Any) -> None:
    found = reconcile(conn, run_import(conn, oversold(), "p.xlsx", NOW))
    orchid = instruments.find_by_name(conn, "SGD", "Orchid Bank")
    assert orchid is not None
    assert found.matches
    assert found.differences == ()
    assert found.first_divergence == {}
    changed = found.changed[orchid.id]
    assert changed.name == "Orchid Bank"
    assert [a.kind for a in changed.adjustments] == ["sell_reduced"]
    assert "units" in {item.field for item in changed.differences}
    assert changed.parted is not None
    assert changed.parted.row == 7
    # Units, cost and realised of its summary row, and the same of row 7.
    assert found.explained == 6
    assert found.compared == found.matched + found.explained
    # The totals include it, and differ only by what is explained.
    assert all(total.matched or total.explained for total in found.totals)
    assert any(total.explained for total in found.totals)


def test_other_instruments_differences_still_count(conn: Any) -> None:
    sheets = happy()
    sheets["Transactions"][6][3] = 101
    sheets["Stock Summary"][2][6] = 999  # Harbourfront REIT's cost
    found = reconcile(conn, run_import(conn, parsed(sheets), "p.xlsx", NOW))
    assert not found.matches
    assert [d.name for d in found.differences] == ["Harbourfront REIT"]
