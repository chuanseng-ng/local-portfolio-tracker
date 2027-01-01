"""The app's figures beside the spreadsheet's. All data is invented."""

import datetime as dt
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from tests.importer.workbook import Sheets, build, happy

from domain.reconcile import Difference, ReconcileReport, reconcile
from importer.parser import parse_workbook
from importer.service import run_import
from repository import instruments, transactions
from setup.db import connect, migrate

D = Decimal
NOW = dt.datetime(2024, 7, 15, 7, 30, tzinfo=dt.UTC)
# Columns of a Stock Summary row, and of a transaction row.
UNITS, COST, REALISED, DIVIDENDS = 5, 6, 7, 8
TOTAL_UNITS, TOTAL_COST = 7, 8


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "portfolio.db")
    migrate(connection)
    yield connection
    connection.close()


def imported(conn: sqlite3.Connection, sheets: Sheets) -> int:
    book, problems = parse_workbook(build(sheets), NOW.date())
    assert problems == []
    assert book is not None
    return run_import(conn, book, "a.xlsx", NOW)


def report(conn: sqlite3.Connection, sheets: Sheets) -> ReconcileReport:
    return reconcile(conn, imported(conn, sheets))


def instrument_id(conn: sqlite3.Connection, name: str) -> int:
    found = instruments.find_by_name(conn, "SGD", name)
    assert found is not None
    return found.id


def test_all_match(conn: sqlite3.Connection) -> None:
    found = report(conn, happy())
    # Five summary rows of four figures, ten transaction rows of two, and the
    # gain of two sales and the amount of one dividend.
    assert (found.compared, found.matched, found.not_available) == (43, 43, 0)
    assert (found.instruments_compared, found.rows_compared) == (5, 10)
    assert found.differences == ()
    assert found.first_divergence == {}
    assert found.matches
    assert all(total.matched for total in found.totals)
    sgd = {t.field: (t.app, t.sheet_value) for t in found.totals if t.market == "SGD"}
    assert sgd == {
        "cost": (D(1105), D(1105)),
        "realised": (D(75), D(75)),
        "dividends": (D(20), D(20)),
    }
    assert [t.market for t in found.totals][::3] == ["SGD", "USD", "GBP", "TWD"]


def test_a_wrong_cost(conn: sqlite3.Connection) -> None:
    sheets = happy()
    sheets["Stock Summary"][1][COST] = 600
    # The sheet went wrong at the dividend row and stayed wrong.
    for row in (3, 6):  # spreadsheet rows 4 and 7
        sheets["Transactions"][row][TOTAL_COST] = 1000
    found = report(conn, sheets)
    orchid = instrument_id(conn, "Orchid Bank")
    assert found.differences == (
        Difference(
            "instrument",
            "SGD",
            "Orchid Bank",
            "Stock Summary",
            2,
            "cost",
            D(603),
            D(600),
            orchid,
        ),
    )
    assert found.first_divergence == {
        orchid: Difference(
            "transaction",
            "SGD",
            "Orchid Bank",
            "Transactions",
            4,
            "cost",
            D(1005),
            D(1000),
            orchid,
        )
    }
    assert found.compared - found.matched == 3
    assert not found.matches
    (total,) = [t for t in found.totals if not t.matched]
    assert (total.market, total.field, total.app, total.sheet_value) == (
        "SGD",
        "cost",
        D(1105),
        D(1102),
    )


def test_a_row_alone_can_differ(conn: sqlite3.Connection) -> None:
    sheets = happy()
    # Units that do not follow are a typed-over total: test_reconcile_adjusted.
    sheets["Transactions"][1][TOTAL_COST] = 1
    found = report(conn, sheets)
    assert found.differences == ()
    assert not found.matches
    (first,) = found.first_divergence.values()
    assert (first.row, first.field) == (2, "cost")


def test_the_first_divergence_is_the_earliest_by_date(
    conn: sqlite3.Connection,
) -> None:
    sheets = happy()
    rows = sheets["Transactions"]
    rows[3][0] = dt.datetime(2024, 1, 1)  # row 4 is dated before the buy
    rows[3][3] = 0.5
    for index in (1, 3):
        rows[index][TOTAL_COST] = 7
    (first,) = report(conn, sheets).first_divergence.values()
    assert first.row == 4


@pytest.mark.parametrize("value", ["#REF!", None])
def test_a_figure_that_is_not_available(
    conn: sqlite3.Connection, value: str | None
) -> None:
    sheets = happy()
    sheets["Stock Summary"][1][COST] = value
    sheets["Transactions"][1][TOTAL_COST] = value
    found = report(conn, sheets)
    assert (found.compared, found.matched, found.not_available) == (41, 41, 2)
    assert found.matches
    # The total is of the instruments the sheet gave a figure for.
    (cost,) = [t for t in found.totals if (t.market, t.field) == ("SGD", "cost")]
    assert (cost.app, cost.sheet_value, cost.left_out, cost.matched) == (
        D(502),
        D(502),
        1,
        True,
    )


@pytest.mark.parametrize(
    ("column", "value", "matches"),
    [
        (UNITS, 60.000001, True),
        (UNITS, 60.000002, False),
        (UNITS, 59.999999, True),
        (COST, 603.005, True),
        (COST, 603.0051, False),
        (REALISED, 74.995, True),
        (DIVIDENDS, 20.006, False),
    ],
)
def test_tolerances(
    conn: sqlite3.Connection, column: int, value: float, matches: bool
) -> None:
    sheets = happy()
    sheets["Stock Summary"][1][column] = value
    assert report(conn, sheets).matches is matches


def test_what_has_since_been_deleted_is_not_compared(
    conn: sqlite3.Connection,
) -> None:
    run_id = imported(conn, happy())
    orchid = instrument_id(conn, "Orchid Bank")
    sale = transactions.list_for_instrument(conn, orchid)[-1]
    assert sale.id is not None
    transactions.delete(conn, sale.id)
    conn.commit()
    found = reconcile(conn, run_id)
    assert found.rows_compared == 9
    assert {d.field for d in found.differences} == {"units", "cost", "realised"}


def test_an_unknown_run(conn: sqlite3.Connection) -> None:
    with pytest.raises(LookupError):
        reconcile(conn, 1)
