"""Older exports, what the app can store, what it would never write, ids that
are not used again, and a restore that meets the daily job or is killed."""

import sqlite3
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from tests.restore import files, filled

from domain import refresh
from domain.snapshot import take_snapshot
from domain.snapshot_scope import classify
from export import dump
from feed.fake import FakeFeed
from restore import service
from restore.reader import Refused, read
from setup.config import DEFAULT_TIMEZONE
from setup.db import connect, migration_names
from setup.money import parse_decimal

ZONE = ZoneInfo(DEFAULT_TIMEZONE)
DAY = filled.NOW.date()


@pytest.fixture
def export(tmp_path: Path) -> bytes:
    filled.make(tmp_path / "source.db")
    return files.export_of(tmp_path / "source.db")


@pytest.fixture
def target(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    filled.empty(tmp_path / "target.db")
    with closing(connect(tmp_path / "target.db")) as conn:
        yield conn


def restore(conn: sqlite3.Connection, data: bytes) -> None:
    with closing(service.prepare(read(data))) as prepared:
        service.restore(conn, prepared)


def _set(table: str, row: int, column: str, value: object) -> Any:
    return lambda found: files.cell(found, table, row, column, value)


def _next_id(conn: sqlite3.Connection) -> int:
    cursor = conn.execute(
        "INSERT INTO transactions (date, type, instrument_id, units, price) "
        "VALUES ('2027-01-01', 'Buy', 3, '1', '1')"
    )
    conn.rollback()
    assert cursor.lastrowid is not None
    return cursor.lastrowid


# --- an export from before the latest migrations -----------------------------


def _at_0012(found: files.Document) -> None:
    found["migrations"] = [n for n in found["migrations"] if n[:4] <= "0012"]
    del found["tables"]["markets"]  # an export carries them only from 0016
    history = found["tables"]["snapshots"]
    at = history["columns"].index("scope")
    del history["columns"][at]
    for row in history["rows"]:
        del row[at]
    files.cell(found, "instruments", 1, "ticker", "ORCB:SI")


def test_an_export_from_0012_ends_as_a_fully_upgraded_database(
    export: bytes, target: sqlite3.Connection
) -> None:
    restore(target, files.changed(export, _at_0012))
    ticker = target.execute(
        "SELECT ticker, ticker_checked FROM instruments WHERE id = 3"
    ).fetchone()
    assert tuple(ticker) == ("ORCB.SI", 0)
    scopes = target.execute("SELECT DISTINCT scope FROM snapshots").fetchall()
    assert [row[0] for row in scopes] == ["all"]
    # So the next start has nothing to work out, and marks nothing.
    assert classify(target, ZONE, filled.NOW.time()) == 0
    applied = target.execute("SELECT name FROM schema_migrations ORDER BY name")
    assert [row[0] for row in applied] == migration_names()


def test_the_scope_of_a_history_row_comes_back(
    export: bytes, target: sqlite3.Connection
) -> None:
    restore(target, export)
    rows = target.execute("SELECT scope FROM snapshots ORDER BY date").fetchall()
    assert [row[0] for row in rows] == ["holdings", "all"]
    assert classify(target, ZONE, filled.NOW.time()) == 0


# --- what the app can store, and what it never would ---------------------------


@pytest.mark.parametrize(
    ("table", "column", "typed", "allow_zero"),
    [
        ("transactions", "units", "1." + "0" * 120, False),
        ("transactions", "fees", "0." + "0" * 200, True),
        ("transactions", "price", "0" * 150 + "2.5", False),
    ],
)
def test_whatever_a_form_would_store_can_be_restored(
    export: bytes,
    target: sqlite3.Connection,
    table: str,
    column: str,
    typed: str,
    allow_zero: bool,
) -> None:
    stored = str(parse_decimal(typed, max_dp=8, allow_zero=allow_zero))
    restore(target, files.changed(export, _set(table, 1, column, stored)))
    found = target.execute(
        f"SELECT {column} FROM {table} ORDER BY id"  # noqa: S608
    ).fetchone()
    assert found[0] == stored


@pytest.mark.parametrize("column", ["conversion_ratio"])
@pytest.mark.parametrize("value", ["0", "-1.3"])
def test_what_the_importer_takes_as_it_is_can_be_restored(
    export: bytes, target: sqlite3.Connection, column: str, value: str
) -> None:
    restore(target, files.changed(export, _set("cash_entries", 1, column, value)))


@pytest.mark.parametrize(
    ("table", "row", "column", "value", "said"),
    [
        ("transactions", 1, "units", "-1", "units is negative"),
        ("transactions", 1, "price", "-0.01", "price is negative"),
        ("transactions", 1, "fees", "-1", "fees is negative"),
        ("transactions", 2, "split_ratio", "-1.5", "split_ratio is not more than 0"),
        ("transactions", 2, "split_old", "0", "split_old is not more than 0"),
        ("cash_entries", 1, "amount", "-100", "amount is negative"),
        ("prices", 1, "price", "-40", "price is negative"),
        ("fx_rates", 1, "rate", "0", "rate is not more than 0"),
        ("fx_rates", 2, "rate", "-1.3", "rate is not more than 0"),
        ("instruments", 3, "manual_price", "-1", "manual_price is negative"),
        (
            "instruments",
            1,
            "annual_dividend_per_unit",
            "-1",
            "annual_dividend_per_unit is negative",
        ),
        ("instruments", 1, "feed_dividend", "-1", "feed_dividend is negative"),
        (
            "transactions",
            1,
            "units",
            "1." + "1" * 1000,
            "units is not a number the app can hold",
        ),
    ],
)
def test_a_figure_the_app_would_never_write_is_refused(
    export: bytes, table: str, row: int, column: str, value: str, said: str
) -> None:
    with pytest.raises(Refused) as caught:
        service.prepare(read(files.changed(export, _set(table, row, column, value))))
    assert f"{table}, row {row} ({said})" in str(caught.value)


# Text that is neither a date nor a figure. A new column must be put here, or be
# checked as the one or the other.
PLAIN_TEXT = {
    "markets": "code currency symbol label",
    "instruments": "name market_code category sector ticker ticker_currency",
    "transactions": "type remarks created_at closing",
    "cash_entries": "flow sub_flow related_asset remarks link_role",
    "manual_holdings": "name kind currency remarks",
    "retirement_balances": "account remarks",
    "snapshots": "scope",
    "snapshot_skips": "currencies",
    "prices": "source",
    "fx_rates": "pair",
    "import_runs": "imported_at file_name counts formulas adjustments",
    "import_sheet_figures": "kind sheet",
}


def test_every_column_is_checked_as_what_it_is(target: sqlite3.Connection) -> None:
    checked = service.DATE_COLUMNS | service.AMOUNT_COLUMNS
    for table in dump.RESTORE_TABLES:
        found = {
            column["name"]
            for column in dump.columns(target, table)
            if column["type"] == "TEXT" and (table, column["name"]) not in checked
        }
        assert found == set(PLAIN_TEXT.get(table, "").split()), table


# --- ids ------------------------------------------------------------------------


def test_the_counters_of_ids_are_exported_and_restored(
    export: bytes, target: sqlite3.Connection
) -> None:
    assert files.document(export)["sequences"] == {
        "import_runs": 3,
        "transactions": 20,
    }
    restore(target, export)
    assert _next_id(target) == 21


def test_a_counter_that_is_further_on_stays(
    export: bytes, target: sqlite3.Connection
) -> None:
    target.execute(
        "INSERT INTO sqlite_sequence (name, seq) VALUES ('transactions', 50)"
    )
    target.commit()
    restore(target, export)
    assert _next_id(target) == 51


def test_a_file_without_counters_is_still_read(
    export: bytes, target: sqlite3.Connection
) -> None:
    restore(target, files.changed(export, lambda found: found.pop("sequences")))
    assert _next_id(target) == 13


@pytest.mark.parametrize(
    "sequences",
    [
        {"transactions": -1},
        {"transactions": "20"},
        {"transactions": True},
        {"transactions": None},
        {"transactions": 2**62},
        {"prices": 1},
        {"sqlite_master": 1},
        [],
    ],
)
def test_a_counter_that_cannot_be_is_refused(export: bytes, sequences: object) -> None:
    def spoil(found: files.Document) -> None:
        found["sequences"] = sequences

    with pytest.raises(Refused, match="Nothing was changed"):
        service.prepare(read(files.changed(export, spoil)))


# --- the daily job, and a process that ends ------------------------------------


def _cash(path: Path, amount: str) -> None:
    filled.empty(path)
    with closing(connect(path)) as conn:
        filled.put(
            conn,
            "cash_entries",
            id=1,
            date="2027-01-01",
            flow="Inflow",
            sub_flow="Money Injection",
            amount=amount,
        )
        conn.commit()


def test_a_snapshot_waits_for_a_restore_and_reads_what_it_left(
    tmp_path: Path,
) -> None:
    _cash(tmp_path / "old.db", "111.00")
    _cash(tmp_path / "new.db", "222.00")
    data = files.export_of(tmp_path / "new.db")

    def snapshot() -> None:
        with closing(connect(tmp_path / "old.db")) as other:
            take_snapshot(other, DAY)

    thread = threading.Thread(target=snapshot)
    with (
        closing(connect(tmp_path / "old.db")) as conn,
        closing(service.prepare(read(data))) as prepared,
    ):
        conn.execute("BEGIN IMMEDIATE")
        service.restore(conn, prepared, commit=False)
        thread.start()
        thread.join(0.5)
        assert thread.is_alive()
        conn.commit()
        thread.join(30)
        row = conn.execute("SELECT cash FROM snapshots").fetchone()
    assert row["cash"] == "222.00"


_KILLED = """
import os, signal, sys
from contextlib import closing
from pathlib import Path
from restore import service
from restore.reader import read
from setup.db import connect

conn = connect(Path(sys.argv[1]))
prepared = service.prepare(read(Path(sys.argv[2]).read_bytes()))
conn.execute("BEGIN IMMEDIATE")
service.restore(conn, prepared, commit=False)
os.kill(os.getpid(), signal.SIGKILL)
"""


def test_a_process_killed_before_the_commit_changes_nothing(
    tmp_path: Path, export: bytes
) -> None:
    _cash(tmp_path / "old.db", "111.00")
    (tmp_path / "export.zip").write_bytes(export)
    with closing(connect(tmp_path / "old.db")) as conn:
        before = list(conn.iterdump())
    source = Path(__file__).parents[2] / "src"
    done = subprocess.run(  # noqa: S603 - this Python, and a script of the test's
        [
            sys.executable,
            "-c",
            _KILLED,
            str(tmp_path / "old.db"),
            str(tmp_path / "export.zip"),
        ],
        env={"PYTHONPATH": str(source)},
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == -9, done.stderr
    with closing(connect(tmp_path / "old.db")) as conn:
        assert list(conn.iterdump()) == before


def _listed(conn: sqlite3.Connection) -> None:
    filled.put(
        conn,
        "instruments",
        id=1,
        name="Orchid Bank",
        market_code="SGD",
        category="Growth",
        ticker="ORCB.DEMO",
    )
    conn.commit()


def test_the_daily_fetch_waits_for_a_restore(tmp_path: Path) -> None:
    filled.empty(tmp_path / "app.db")
    with closing(connect(tmp_path / "app.db")) as conn:
        _listed(conn)
    finished: list[refresh.RefreshResult] = []

    def daily() -> None:
        with closing(connect(tmp_path / "app.db")) as other:
            finished.append(refresh.refresh_prices(other, FakeFeed({}), DAY, "daily"))

    thread = threading.Thread(target=daily)
    with refresh.paused():
        thread.start()
        thread.join(0.3)
        assert thread.is_alive()
    thread.join(30)
    assert len(finished) == 1


@pytest.mark.parametrize("kind", ["manual", "daily"])
def test_a_refresh_does_not_wait_for_ever(
    target: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch, kind: Any
) -> None:
    monkeypatch.setattr(refresh, "DAILY_WAIT_S", 0.05)
    with refresh.paused(), pytest.raises(refresh.RefreshRunning):
        refresh.refresh_prices(target, FakeFeed({}), DAY, kind)


def test_all_that_a_run_does_is_held_off_by_a_pause(
    target: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    running: list[bool] = []
    monkeypatch.setattr(
        refresh, "_run", lambda *_args: running.append(refresh.is_running())
    )
    refresh.refresh_prices(target, FakeFeed({}), DAY, "daily")
    assert running == [True]
