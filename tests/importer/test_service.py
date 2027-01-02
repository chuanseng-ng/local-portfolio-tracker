"""Writing a parsed workbook: all of it or nothing, and only once."""

import datetime as dt
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from tests.importer.workbook import build

from domain.ledger import compute_position
from importer.model import ParsedWorkbook
from importer.parser import parse_workbook
from importer.service import (
    DatabaseNotEmpty,
    ImportRejected,
    database_is_empty,
    run_import,
    wipe,
)
from repository import imports, instruments, prices, snapshots, transactions
from setup.db import connect, migrate

D = Decimal
NOW = dt.datetime(2024, 7, 15, 7, 30, tzinfo=ZoneInfo("Asia/Singapore"))
TABLES = {
    "instruments": 6,
    "transactions": 10,
    "cash_entries": 2,
    "snapshots": 2,
    "manual_holdings": 2,
    "retirement_balances": 3,
    "fx_rates": 2,
    "import_runs": 1,
    "import_sheet_figures": 15,  # 5 summary rows and 10 transaction rows
    "prices": 0,
}


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "portfolio.db"


@pytest.fixture
def conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(db_path)
    migrate(connection)
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def parsed() -> ParsedWorkbook:
    book, problems = parse_workbook(build(), NOW.date())
    assert problems == []
    assert book is not None
    return book


def count(conn: sqlite3.Connection, table: str) -> int:
    # The table names are the ones written above.
    return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])  # noqa: S608


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {table: count(conn, table) for table in TABLES}


NOTHING = dict.fromkeys(TABLES, 0)


def test_everything_is_written(
    conn: sqlite3.Connection, db_path: Path, parsed: ParsedWorkbook
) -> None:
    assert database_is_empty(conn)
    run_id = run_import(conn, parsed, "Portfolio.xlsx", NOW)
    assert not conn.in_transaction
    # As another connection sees it: committed.
    other = connect(db_path)
    assert counts(other) == TABLES
    other.close()
    assert not database_is_empty(conn)
    run = imports.latest_run(conn)
    assert run is not None
    assert (run.id, run.file_name) == (run_id, "Portfolio.xlsx")
    assert run.imported_at == NOW
    assert run.counts["transactions"] == 10
    assert run.counts["history_duplicates"] == 0
    assert run.counts["skipped_rows"]["Transactions"] == 2
    assert run.formulas == parsed.formulas
    assert imports.get_run(conn, run_id) == run
    assert imports.get_run(conn, run_id + 1) is None


def test_an_instrument_without_a_ticker_is_unlisted(
    conn: sqlite3.Connection, parsed: ParsedWorkbook
) -> None:
    run_import(conn, parsed, "a.xlsx", NOW)
    rows = conn.execute("SELECT ticker, unlisted FROM instruments").fetchall()
    assert {bool(row["unlisted"]) for row in rows} == {True, False}
    assert all(bool(row["unlisted"]) == (row["ticker"] is None) for row in rows)
    kinds = conn.execute("SELECT DISTINCT kind FROM manual_holdings").fetchall()
    assert [row["kind"] for row in kinds] == ["fund"]


def test_what_is_written(conn: sqlite3.Connection, parsed: ParsedWorkbook) -> None:
    run_import(conn, parsed, "a.xlsx", NOW)
    orchid = instruments.find_by_name(conn, "SGD", "Orchid Bank")
    assert orchid is not None
    assert (orchid.category, orchid.sector, orchid.ticker) == (
        "Dividend",
        "Banks",
        "ORC.SI",
    )
    assert orchid.annual_dividend_per_unit == D("0.4")
    assert (orchid.ticker_checked, orchid.ticker_currency) == (False, None)
    assert (orchid.manual_price, orchid.manual_price_date) == (None, None)
    northwind = instruments.find_by_name(conn, "USD", "Northwind Tech")
    assert northwind is not None
    assert northwind.manual_price == D("150.25")
    assert northwind.manual_price_date == dt.date(2024, 6, 30)
    split = transactions.list_for_instrument(conn, northwind.id)[1]
    assert (split.split_ratio, split.split_new, split.split_old) == (D(2), D(2), D(1))
    gone = instruments.find_by_name(conn, "SGD", "Old Pier Trust")
    assert gone is not None
    assert gone.category == "Archive"
    # Cash stands on its own, tied to no transaction.
    assert [
        tuple(row)
        for row in conn.execute(
            "SELECT date, flow, amount, transaction_id FROM cash_entries ORDER BY id"
        )
    ] == [
        ("2024-01-01", "Inflow", "20000", None),
        ("2024-01-10", "Outflow", "2701.35", None),
    ]
    history = conn.execute("SELECT * FROM snapshots ORDER BY date").fetchall()
    assert history[1]["date"] == "2024-06-30"
    assert D(history[1]["cost"]) == D("4100.55")
    assert D(history[1]["dividends_collected"]) == D(20)
    assert {
        row["as_of_date"]
        for table in ("manual_holdings", "retirement_balances")
        for row in conn.execute(f"SELECT as_of_date FROM {table}")  # noqa: S608
    } == {"2024-06-30"}
    assert prices.latest_rate(conn, "USD-SGD") == (D("1.35"), NOW.date())


def test_positions_equal_the_sheets_figures(
    conn: sqlite3.Connection, parsed: ParsedWorkbook
) -> None:
    run_import(conn, parsed, "a.xlsx", NOW)
    summaries = [f for f in parsed.sheet_figures if f.kind == "instrument"]
    assert len(summaries) == 5
    for figure in summaries:
        found = instruments.find_by_name(conn, figure.market_code, figure.name)
        assert found is not None
        position = compute_position(transactions.list_for_instrument(conn, found.id))
        assert (
            position.units,
            position.cost,
            position.realised,
            position.dividends,
        ) == (figure.units, figure.cost, figure.realised, figure.dividends)


def test_each_figure_is_linked_to_its_row(
    conn: sqlite3.Connection, parsed: ParsedWorkbook
) -> None:
    run_id = run_import(conn, parsed, "a.xlsx", NOW)
    figures = imports.figures_for_run(conn, run_id)
    sale = next(f for f in figures if f.sheet == "Transactions" and f.row == 7)
    assert sale.transaction_id is not None
    saved = transactions.get(conn, sale.transaction_id)
    assert saved is not None
    assert (saved.type, saved.instrument_id) == ("Sell", sale.instrument_id)
    assert (sale.name, sale.market_code, sale.units) == ("Orchid Bank", "SGD", D(60))


def test_only_the_base_name_of_the_file_is_kept(
    conn: sqlite3.Connection, parsed: ParsedWorkbook
) -> None:
    run_import(conn, parsed, "C:\\Users\\someone/money\\" + "n" * 200 + ".xlsx", NOW)
    run = imports.latest_run(conn)
    assert run is not None
    assert run.file_name == "n" * 100


def oversold(parsed: ParsedWorkbook) -> ParsedWorkbook:
    sale = replace(parsed.transactions[5], units=D(500))
    return replace(
        parsed,
        transactions=(*parsed.transactions[:5], sale, *parsed.transactions[6:]),
    )


def test_a_ledger_problem_writes_nothing(
    conn: sqlite3.Connection, parsed: ParsedWorkbook
) -> None:
    with pytest.raises(ImportRejected) as refused:
        run_import(conn, oversold(parsed), "a.xlsx", NOW)
    (problem,) = refused.value.problems
    assert (problem.sheet, problem.row) == ("Transactions", 7)
    assert "Cannot sell" in problem.message
    assert not conn.in_transaction
    assert counts(conn) == NOTHING


def test_a_database_error_half_way_writes_nothing(
    conn: sqlite3.Connection,
    parsed: ParsedWorkbook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        assert count(conn, "transactions") == 10  # it had got that far
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(snapshots, "save", fail)
    with pytest.raises(sqlite3.OperationalError):
        run_import(conn, parsed, "a.xlsx", NOW)
    assert not conn.in_transaction
    assert counts(conn) == NOTHING


def test_a_second_import_is_refused(
    conn: sqlite3.Connection, db_path: Path, parsed: ParsedWorkbook
) -> None:
    run_import(conn, parsed, "a.xlsx", NOW)
    other = connect(db_path)  # another tab's request
    with pytest.raises(DatabaseNotEmpty) as refused:
        run_import(other, parsed, "a.xlsx", NOW)
    assert refused.value.problems
    assert counts(other) == TABLES
    other.close()


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO instruments (name, market_code, category) "
        "VALUES ('Quill', 'SGD', 'Growth')",
        "INSERT INTO cash_entries (date, flow, sub_flow, amount) "
        "VALUES ('2024-01-01', 'Inflow', 'Savings', '1')",
        "INSERT INTO manual_holdings (name, cost, current_value, as_of_date) "
        "VALUES ('Fern Plan', '1', '1', '2024-01-01')",
        "INSERT INTO retirement_balances (account, amount, as_of_date) "
        "VALUES ('SRS', '1', '2024-01-01')",
    ],
)
def test_anything_the_owner_holds_counts_as_not_empty(
    conn: sqlite3.Connection, parsed: ParsedWorkbook, statement: str
) -> None:
    conn.execute(statement)
    conn.commit()
    assert not database_is_empty(conn)
    with pytest.raises(DatabaseNotEmpty):
        run_import(conn, parsed, "a.xlsx", NOW)


def fill(conn: sqlite3.Connection, parsed: ParsedWorkbook) -> None:
    """A database in use: an import, and what the app has added since."""
    run_import(conn, parsed, "old.xlsx", NOW)
    for statement in (
        "INSERT INTO prices VALUES (1, '2024-07-01', '1', 'feed')",
        "INSERT INTO snapshot_skips VALUES ('2024-07-02', 'USD')",
        "INSERT INTO feed_runs (started_at, kind) VALUES ('2024-07-01', 'daily')",
        "INSERT INTO undo_entries (token, payload) VALUES ('t', '{}')",
        "INSERT INTO form_submissions (id, result_url) VALUES ('s', '/')",
        "INSERT INTO settings VALUES ('colour', 'green')",
        "INSERT INTO snapshots VALUES ('2020-01-01', '1', '1', '1', '1', '1', '1', "
        "'1', 'all')",
    ):
        conn.execute(statement)
    conn.commit()


def test_wipe_keeps_markets_and_settings(
    conn: sqlite3.Connection, parsed: ParsedWorkbook
) -> None:
    fill(conn, parsed)
    wipe(conn)
    conn.commit()
    assert counts(conn) == NOTHING
    for table in ("snapshot_skips", "feed_runs", "undo_entries"):
        assert count(conn, table) == 0, table
    assert count(conn, "markets") == 4
    # The setting there was, and the mark that the data was replaced.
    rows = conn.execute("SELECT key FROM settings ORDER BY key")
    assert [row[0] for row in rows] == ["colour", "data_generation"]
    # So that a form sent twice is still known the second time.
    assert count(conn, "form_submissions") == 1


def test_wipe_then_import(conn: sqlite3.Connection, parsed: ParsedWorkbook) -> None:
    fill(conn, parsed)
    wipe(conn)
    run_import(conn, parsed, "new.xlsx", NOW)
    assert counts(conn) == TABLES
    run = imports.latest_run(conn)
    assert run is not None
    assert run.file_name == "new.xlsx"


def test_a_failed_import_takes_its_wipe_back(
    conn: sqlite3.Connection, parsed: ParsedWorkbook
) -> None:
    fill(conn, parsed)
    before = counts(conn)
    wipe(conn)
    with pytest.raises(ImportRejected):
        run_import(conn, oversold(parsed), "new.xlsx", NOW)
    assert counts(conn) == before


def test_the_caller_can_commit(
    conn: sqlite3.Connection, db_path: Path, parsed: ParsedWorkbook
) -> None:
    run_import(conn, parsed, "a.xlsx", NOW, commit=False)
    assert conn.in_transaction
    other = connect(db_path)
    assert counts(other) == NOTHING
    conn.commit()
    assert counts(other) == TABLES
    other.close()
