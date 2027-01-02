"""Which rows of history counted holdings only. All figures invented."""

import datetime as dt
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from domain.cash import CashEntry
from domain.snapshot_scope import classify
from repository import cash_entries, imports, other_assets
from repository.other_assets import UnlistedFund
from setup import db

SINGAPORE = ZoneInfo("Asia/Singapore")
JOB_TIME = dt.time(0, 5)
DAYS = ("2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02", "2027-01-03")
A, H = "all", "holdings"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = db.connect(tmp_path / "portfolio.db")
    db.migrate(connection)
    # Created long before other holdings came, and upgraded at 23:00 on 2 Jan
    # by the owner's clock.
    applied(connection, "0001", "2026-12-01 00:00:00")
    applied(connection, "0008", "2027-01-02 15:00:00")
    for day in DAYS:
        connection.execute(
            "INSERT INTO snapshots (date, cost, value, cash, unrealised, realised, "
            "dividends_collected, expected_annual_dividends) "
            "VALUES (?, '1', '2', '0', '1', '0', '0', '0')",
            (day,),
        )
    connection.commit()
    yield connection
    connection.close()


def applied(conn: sqlite3.Connection, number: str, utc: str) -> None:
    conn.execute(
        "UPDATE schema_migrations SET applied_at = ? WHERE name LIKE ?",
        (utc, f"{number}_%"),
    )
    conn.commit()


def add_cash(conn: sqlite3.Connection) -> None:
    cash_entries.add(
        conn,
        CashEntry(
            None, dt.date(2026, 12, 1), "Inflow", "Money Injection", Decimal("5")
        ),
    )
    conn.commit()


def add_import(conn: sqlite3.Connection, when: dt.datetime) -> None:
    imports.create_run(conn, when, "invented.xlsx", {}, [], [])
    conn.commit()


def scopes(conn: sqlite3.Connection) -> list[str | None]:
    return [r[0] for r in conn.execute("SELECT scope FROM snapshots ORDER BY date")]


def test_rows_from_after_the_import_to_the_upgrade_are_marked(
    conn: sqlite3.Connection,
) -> None:
    add_cash(conn)
    # 31 Dec by the owner's clock, though still the 30th in UTC.
    add_import(conn, dt.datetime(2026, 12, 30, 17, tzinfo=dt.UTC))
    assert classify(conn, SINGAPORE, JOB_TIME) == 2
    assert scopes(conn) == [A, A, H, H, A]
    assert not conn.in_transaction


def test_without_an_import_every_row_to_the_upgrade_is_marked(
    conn: sqlite3.Connection,
) -> None:
    other_assets.add_fund(
        conn,
        UnlistedFund(
            None,
            "Invented Fund",
            "SGD",
            Decimal(5),
            Decimal(6),
            None,
            dt.date(2027, 1, 2),
        ),
    )
    conn.commit()
    assert classify(conn, SINGAPORE, JOB_TIME) == 4
    assert scopes(conn) == [H, H, H, H, A]


def test_an_import_after_the_upgrade_leaves_nothing_to_mark(
    conn: sqlite3.Connection,
) -> None:
    add_cash(conn)
    add_import(conn, dt.datetime(2027, 1, 3, 12, tzinfo=SINGAPORE))
    assert classify(conn, SINGAPORE, JOB_TIME) == 0
    assert scopes(conn) == [A] * 5


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        # 00:01 on 2 Jan in Singapore: the old version had not yet written it.
        ("2027-01-01 16:01:00", [H, H, H, A, A]),
        # 00:05: it had.
        ("2027-01-01 16:05:00", [H, H, H, H, A]),
    ],
)
def test_the_upgrade_day_counts_only_if_its_row_was_written(
    conn: sqlite3.Connection, utc: str, expected: list[str]
) -> None:
    add_cash(conn)
    applied(conn, "0008", utc)
    classify(conn, SINGAPORE, JOB_TIME)
    assert scopes(conn) == expected


def test_a_database_created_with_other_holdings_marks_nothing(
    conn: sqlite3.Connection,
) -> None:
    add_cash(conn)
    applied(conn, "0001", "2027-01-02 14:59:30")
    assert classify(conn, SINGAPORE, JOB_TIME) == 0
    assert scopes(conn) == [A] * 5


def test_without_cash_or_other_holdings_old_and_new_rows_mean_the_same(
    conn: sqlite3.Connection,
) -> None:
    assert classify(conn, SINGAPORE, JOB_TIME) == 0
    assert scopes(conn) == [A] * 5


def test_a_second_run_changes_nothing(conn: sqlite3.Connection) -> None:
    assert classify(conn, SINGAPORE, JOB_TIME) == 0
    add_cash(conn)
    before = conn.total_changes
    assert classify(conn, SINGAPORE, JOB_TIME) == 0
    assert conn.total_changes == before
    assert scopes(conn) == [A] * 5


def test_a_fresh_install_has_nothing_to_do(tmp_path: Path) -> None:
    connection = db.connect(tmp_path / "fresh.db")
    db.migrate(connection)
    before = connection.total_changes
    assert classify(connection, SINGAPORE, JOB_TIME) == 0
    assert connection.total_changes == before
    connection.close()
