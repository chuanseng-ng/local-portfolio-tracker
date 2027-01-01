"""What an adjustment may explain, and what stays a difference. Invented data."""

import datetime as dt
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from tests.importer.workbook import Sheets, build, day, happy, txn

from domain.reconcile import ReconcileReport, reconcile
from importer.model import ParsedWorkbook
from importer.parser import parse_workbook
from importer.service import run_import
from repository import instruments
from setup.db import connect, migrate

D = Decimal
NOW = dt.datetime(2024, 7, 15, 7, 30, tzinfo=dt.UTC)
NAME = "Fern Estate"
# Columns of a Stock Summary row.
UNITS, COST, REALISED, DIVIDENDS = 5, 6, 7, 8


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "portfolio.db")
    migrate(connection)
    yield connection
    connection.close()


def parsed(sheets: Sheets) -> ParsedWorkbook:
    book, problems = parse_workbook(build(sheets), NOW.date())
    assert problems == []
    assert book is not None
    return book


def report(conn: sqlite3.Connection, sheets: Sheets) -> ReconcileReport:
    return reconcile(conn, run_import(conn, parsed(sheets), "a.xlsx", NOW))


def oversold(*extra: list[Any], **summary: Any) -> Sheets:
    """Buy 100, sell 40, sell 70 of the 60 held, buy 50.

    The sheet's own figures follow its typed units; they differ from the app's
    only from the sell of 70 on.
    """
    sheets = happy()
    sheets["Transactions"][1:1] = [
        txn(day(2024, 1, 5), "Buy", NAME, 100, 1, None, None, 100, 100),
        txn(day(2024, 1, 6), "Sell", NAME, 40, 2, None, None, 60, 60, 40),
        txn(day(2024, 1, 7), "Sell", NAME, 70, 2, None, None, -10, -10, 70),
        txn(day(2024, 1, 8), "Buy", NAME, 50, 1, None, None, 40, 40),
        *extra,
    ]
    figures = {"units": 50, "cost": 50, "realised": 100, "dividends": 0, **summary}
    sheets["Stock Summary"].insert(
        1,
        [
            "Growth",
            NAME,
            None,
            None,
            None,
            figures["units"],
            figures["cost"],
            figures["realised"],
            figures["dividends"],
        ],
    )
    return sheets


def fern(conn: sqlite3.Connection) -> int:
    found = instruments.find_by_name(conn, "SGD", NAME)
    assert found is not None
    return found.id


def test_a_dividends_difference_is_not_explained_by_a_reduced_sell(
    conn: sqlite3.Connection,
) -> None:
    found = report(conn, oversold(dividends=77))
    assert not found.matches
    assert found.unexplained == 1
    (wrong,) = found.differences
    assert (wrong.name, wrong.field, wrong.sheet_value) == (NAME, "dividends", D(77))


@pytest.mark.parametrize(("column", "field"), [(8, "cost"), (9, "realised")])
def test_a_row_before_the_adjusted_one_is_not_explained(
    conn: sqlite3.Connection, column: int, field: str
) -> None:
    sheets = oversold()
    sheets["Transactions"][2][column] += 3  # the sell of 40, before the sell of 70
    found = report(conn, sheets)
    assert not found.matches
    parted = found.first_divergence[fern(conn)]
    assert (parted.row, parted.field) == (3, field)
    changed = found.changed[fern(conn)].parted
    assert changed is not None
    assert changed.row == 4


def test_units_before_the_adjusted_row_are_not_explained(
    conn: sqlite3.Connection,
) -> None:
    sheets = oversold()
    # Entered out of date order: the sheet's total follows the rows as typed,
    # the app's follows the dates.
    sheets["Transactions"][1:1] = [
        txn(day(2024, 6, 1), "Buy", NAME, 5, 1, None, None, 5, 5)
    ]
    for row, total in zip(sheets["Transactions"][2:6], (105, 65, -5, 45), strict=True):
        row[7] = total
        row[8] = None
    found = report(conn, sheets)
    assert not found.matches
    parted = found.first_divergence[fern(conn)]
    assert (parted.row, parted.field) == (3, "units")


def test_from_the_adjusted_row_on_units_cost_and_realised_are_explained(
    conn: sqlite3.Connection,
) -> None:
    found = report(conn, oversold())
    assert found.matches
    assert found.differences == ()
    assert found.first_divergence == {}
    changed = found.changed[fern(conn)]
    assert changed.parted is not None
    assert changed.parted.row == 4


def test_a_dividend_rows_amount_is_compared(conn: sqlite3.Connection) -> None:
    sheets = happy()
    sheets["Transactions"][3][9] = 9999
    found = report(conn, sheets)
    assert not found.matches
    (parted,) = found.first_divergence.values()
    assert (parted.row, parted.field, parted.app, parted.sheet_value) == (
        4,
        "dividends",
        D(20),
        D(9999),
    )


def test_a_dividend_after_an_adjusted_row_is_not_explained(
    conn: sqlite3.Connection,
) -> None:
    sheets = oversold(
        txn(day(2024, 2, 1), "Div", NAME, 50, 0.1, None, None, 40, 40, 999),
        dividends=5,
    )
    found = report(conn, sheets)
    assert not found.matches
    parted = found.first_divergence[fern(conn)]
    assert (parted.row, parted.field) == (6, "dividends")


def test_a_sell_rows_gain_is_compared(conn: sqlite3.Connection) -> None:
    sheets = happy()
    sheets["Transactions"][6][9] = 9999
    found = report(conn, sheets)
    assert not found.matches
    (parted,) = found.first_divergence.values()
    assert (parted.row, parted.field, parted.app, parted.sheet_value) == (
        7,
        "realised",
        D(75),
        D(9999),
    )


def test_a_total_that_differs_means_the_report_does_not_match(
    conn: sqlite3.Connection,
) -> None:
    sheets = happy()
    sheets["Stock Summary"][1][COST] = 603.004
    sheets["Stock Summary"][2][COST] = 502.004
    found = report(conn, sheets)
    assert found.unexplained == 0
    assert not found.matches
    (total,) = found.differing_totals
    assert (total.market, total.field) == ("SGD", "cost")


def test_totals_include_adjusted_instruments(conn: sqlite3.Connection) -> None:
    sheets = oversold(realised=70)
    found = report(conn, sheets)
    (total,) = [t for t in found.totals if (t.market, t.field) == ("SGD", "realised")]
    assert (total.app, total.sheet_value) == (D(175), D(145))
    assert total.explained
    assert found.differing_totals == ()
    assert found.matches


def test_a_total_wrong_apart_from_the_explained_figures_is_a_difference(
    conn: sqlite3.Connection,
) -> None:
    sheets = oversold(realised=70)
    sheets["Stock Summary"][2][REALISED] = 80  # Orchid Bank's: the app has 75
    found = report(conn, sheets)
    (total,) = [t for t in found.totals if (t.market, t.field) == ("SGD", "realised")]
    assert (total.matched, total.explained) == (False, False)
    assert total in found.differing_totals


def test_an_instrument_without_any_figure_is_not_counted_as_compared(
    conn: sqlite3.Connection,
) -> None:
    sheets = happy()
    for column in (UNITS, COST, REALISED, DIVIDENDS):
        sheets["Stock Summary GBP"][1][column] = None
        sheets["Stock Summary TWD"][1][column] = None
    for sheet in ("Transactions GBP", "Transactions TWD"):
        sheets[sheet][1][7] = sheets[sheet][1][8] = None
    found = report(conn, sheets)
    assert (found.instruments_compared, found.instruments_not_compared) == (3, 2)
    assert found.matches


# --- a running total typed over ---------------------------------------------


def typed_over() -> Sheets:
    """The sheet's running total is typed over, and later it oversells."""
    sheets = happy()
    sheets["Transactions"][1:1] = [
        txn(day(2024, 1, 5), "Buy", NAME, 100, 1, None, None, 100, 100),
        # Should read 110.
        txn(day(2024, 1, 6), "Buy", NAME, 10, 1, None, None, 200, 110),
        txn(day(2024, 1, 7), "Div", NAME, 110, 0.1, None, None, 200, 110, 11),
        txn(day(2024, 1, 8), "Sell", NAME, 150, 1, None, None, 50, 0, 40),
    ]
    sheets["Stock Summary"].insert(1, ["Growth", NAME, None, None, None, 50, 0, 40, 11])
    return sheets


def test_a_typed_over_total_is_an_adjustment_of_its_row() -> None:
    changes = parsed(typed_over()).adjustments
    assert [(a.row, a.kind) for a in changes] == [
        (3, "running_total_typed_over"),
        (5, "sell_reduced"),
    ]
    assert changes[0].message == (
        f"{NAME}: the running total on this row was typed in as 200 where the "
        "rows give 110, so the rows are used."
    )


def test_figures_from_the_typed_over_row_on_are_explained(
    conn: sqlite3.Connection,
) -> None:
    found = report(conn, typed_over())
    assert found.matches
    changed = found.changed[fern(conn)]
    assert [a.kind for a in changed.adjustments] == [
        "running_total_typed_over",
        "sell_reduced",
    ]
    assert changed.parted is not None
    assert changed.parted.row == 3


def test_running_totals_follow_splits_and_rows_without_a_figure() -> None:
    sheets = happy()
    sheets["Transactions"][1:1] = [
        txn(day(2024, 1, 5), "Buy", NAME, 300, 1, None, None, 300),
        txn(day(2024, 1, 6), "Split", NAME, ratio=1 / 3, total_units=100),
        txn(day(2024, 1, 7), "Buy", NAME, 5, 1, None, None, "#REF!"),
        txn(day(2024, 1, 8), "Sell", NAME, 5, 1, None, None, 100.0000005),
        txn(day(2024, 1, 9), "Buy", NAME, 1, 1, None, None, 101.00001),
    ]
    changes = parsed(sheets).adjustments
    assert [(a.row, a.kind) for a in changes] == [(6, "running_total_typed_over")]
