"""The owner's choice to leave crypto out of the import, or to bring it in.

Invented names and figures only.
"""

import datetime as dt
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from tests.importer.workbook import Sheets, build, day, happy, txn

from domain.reconcile import reconcile
from importer.model import ParsedWorkbook, Problem
from importer.parser import parse_workbook
from importer.service import run_import
from repository import imports, instruments, transactions
from setup.db import connect, migrate

D = Decimal
TODAY = dt.date(2024, 7, 15)
NOW = dt.datetime(2024, 7, 15, 7, 30, tzinfo=dt.UTC)
UNITS = D("0.12345678")


def parsed(sheets: Sheets, *, leave_out: bool) -> ParsedWorkbook:
    book, problems = parse_workbook(build(sheets), TODAY, leave_out_crypto=leave_out)
    assert problems == []
    assert book is not None
    return book


def problems_of(sheets: Sheets) -> list[Problem]:
    book, problems = parse_workbook(build(sheets), TODAY, leave_out_crypto=False)
    assert book is None
    return problems


def row(name: str, sector: str | None = "Crypto", units: Any = 0, cost: Any = 0) -> Any:
    return ["Growth", name, "BTB-USD", None, None, units, cost, 0, 0, sector]


def with_crypto() -> Sheets:
    """One buy of a crypto instrument, paid for from the cash register."""
    sheets = happy()
    sheets["Stock Summary"].insert(
        1, row("Bitby Coin", "Crypto", 0.12345678, 37.037034)
    )
    sheets["Transactions"].insert(
        1,
        txn(
            day(2024, 1, 5),
            "Buy",
            "bitby  COIN",
            0.12345678,
            300,
            total_units=0.12345678,
            total_cost=37.037034,
        ),
    )
    sheets["Cash Register"].insert(
        1,
        [day(2024, 1, 5), "Outflow", "Purchase", 50, "Bitby Coin", None, None],
    )
    return sheets


def test_crypto_is_left_out_unless_asked_for() -> None:
    book, _ = parse_workbook(build(with_crypto()), TODAY)
    assert book is not None
    assert book == parsed(with_crypto(), leave_out=True)
    assert book.crypto_left_out is True
    assert [a.kind for a in book.adjustments] == ["left_out"]
    assert "Bitby Coin" not in {item.name for item in book.instruments}


def test_included_crypto_comes_in_like_any_other_instrument() -> None:
    book = parsed(with_crypto(), leave_out=False)
    assert book.crypto_left_out is False
    assert book.adjustments == ()
    [coin] = [item for item in book.instruments if item.name == "Bitby Coin"]
    assert (coin.sector, coin.ticker) == ("Crypto", "BTB-USD")
    [trade] = [t for t in book.transactions if t.instrument_name == "Bitby Coin"]
    assert trade.units == UNITS
    assert "Bitby Coin" in [entry.related_asset for entry in book.cash_entries]
    assert "Bitby Coin" in {figure.name for figure in book.sheet_figures}


def test_an_included_crypto_oversell_is_reduced_and_listed() -> None:
    sheets = with_crypto()
    sheets["Transactions"].insert(
        2, txn(day(2024, 1, 6), "Sell", "Bitby Coin", 1, 300, total_units=-0.87654322)
    )
    book = parsed(sheets, leave_out=False)
    [change] = book.adjustments
    assert change.kind == "sell_reduced"
    assert "0.12345678 are held" in change.message
    sell = [t for t in book.transactions if t.instrument_name == "Bitby Coin"][1]
    assert str(sell.units) == "0.12345678"


def test_an_included_crypto_typed_over_total_is_listed() -> None:
    sheets = with_crypto()
    sheets["Transactions"][1][7] = 5
    [change] = parsed(sheets, leave_out=False).adjustments
    assert change.kind == "running_total_typed_over"


def test_a_name_shared_across_markets_matters_only_when_dropping_by_name() -> None:
    sheets = happy()
    sheets["Stock Summary USD"].insert(1, row("Orchid Bank"))
    book = parsed(sheets, leave_out=False)
    assert [i.market_code for i in book.instruments if i.name == "Orchid Bank"] == [
        "SGD",
        "USD",
    ]


def test_a_name_twice_in_one_market_is_still_a_problem() -> None:
    sheets = happy()
    sheets["Stock Summary"].insert(2, row("orchid bank"))
    assert any("already on a row above" in p.message for p in problems_of(sheets))


def test_an_included_crypto_row_is_checked_like_any_other() -> None:
    sheets = with_crypto()
    sheets["Stock Summary"][1][0] = None
    [problem] = problems_of(sheets)
    assert "The Category in column A is blank." in problem.message


def test_without_crypto_rows_the_choice_makes_no_difference() -> None:
    book = parsed(happy(), leave_out=True)
    assert book == parsed(happy(), leave_out=False)
    assert book.crypto_left_out is None


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[Any]:
    connection = connect(tmp_path / "portfolio.db")
    migrate(connection)
    yield connection
    connection.close()


@pytest.mark.parametrize("leave_out", [True, False])
def test_the_choice_is_stored_with_the_run(conn: Any, leave_out: bool) -> None:
    book = parsed(with_crypto(), leave_out=leave_out)
    run = imports.get_run(conn, run_import(conn, book, "p.xlsx", NOW))
    assert run is not None
    assert run.counts["crypto_left_out"] is leave_out


def test_no_choice_is_stored_without_crypto_rows(conn: Any) -> None:
    run = imports.get_run(
        conn, run_import(conn, parsed(happy(), leave_out=False), "p.xlsx", NOW)
    )
    assert run is not None
    assert "crypto_left_out" not in run.counts


def test_included_crypto_is_stored_exactly_and_reconciled(conn: Any) -> None:
    book = parsed(with_crypto(), leave_out=False)
    found = reconcile(conn, run_import(conn, book, "p.xlsx", NOW))
    coin = instruments.find_by_name(conn, "SGD", "Bitby Coin")
    assert coin is not None
    [trade] = transactions.list_for_instrument(conn, coin.id)
    assert str(trade.units) == "0.12345678"
    assert found.matches
    assert found.instruments_compared == 6
    assert found.rows_compared == 11
