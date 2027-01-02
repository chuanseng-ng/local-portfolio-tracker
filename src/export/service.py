"""Reading the database into sheets."""

from __future__ import annotations

import io
import sqlite3
import threading
import zipfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, time
from zoneinfo import ZoneInfo

from domain.snapshot_scope import unsure_day
from export import dump
from export.model import Sheet, Value
from export.tables import EXCLUDED_TABLES, TABLES, Table
from setup.config import DEFAULT_JOB_TIME

__all__ = ["EXCLUDED_TABLES", "TABLES", "Busy", "build", "collect", "counts"]

# How long an export waits for the one before it. Short, because the wait holds
# one of the server's few threads.
WAIT_SECONDS: float = 3
# An export holds everything in memory, so there is one at a time.
_ONE_AT_A_TIME = threading.Lock()

_NOTES = (
    (
        "Amounts",
        "In the workbook every amount, quantity, price and rate is a number. A "
        "spreadsheet keeps 15 significant digits, so a longer figure is rounded "
        "to 15, half up (away from zero). The CSV files hold every figure as "
        "stored.",
    ),
    ("Dates", "Year, month, day."),
    (
        "Your yearly dividend",
        "The figure marked as typed is the one you entered, per unit as it was "
        "then. A split dated after it is not applied to it here; the app divides "
        "it by the split ratio when it works out the dividends to expect.",
    ),
    (
        "Text in CSV files",
        "Text that a spreadsheet could read as a formula has an apostrophe put in "
        "front of it. In the workbook such text is stored as text, unchanged. A "
        "spreadsheet program set to split CSV files at each semicolon can still "
        "read what follows a semicolon inside a text as a formula, and opening a "
        "CSV file in a spreadsheet can change values, such as a ticker's leading "
        "zeros. To open the data in a spreadsheet, use the workbook.",
    ),
    (
        "Line breaks",
        "In the workbook a carriage return in a note or other text becomes a line "
        "feed.",
    ),
    ("Empty values", "In a CSV file an empty text looks the same as a missing one."),
    ("Figures", "Real figures, whether or not amounts are hidden on screen."),
    (
        "Left out",
        "The records that undo a change and the list of sent forms (short-lived "
        "workings of the app); the logs of the price feed; of each import, its "
        "counts, formulas and the old spreadsheet's own figures (the import report "
        "shows them, and restore.json in the .zip holds them); settings, which are "
        "the app's notes about this database; and the login name and password, "
        "which are not in the database.",
    ),
    (
        "Restoring",
        "The app can read back the .zip of CSV files, using restore.json in it, "
        "which holds the same records exactly as stored. It cannot read this "
        "workbook.",
    ),
)


class Busy(Exception):
    """Another export or restore is still running."""


def _value(row: sqlite3.Row, key: str, labels: object) -> Value:
    found: Value = row[key]
    if isinstance(labels, dict):
        return str(labels.get(found, found)) if found is not None else None
    return found


def _sheet(conn: sqlite3.Connection, table: Table) -> Sheet:
    return Sheet(
        table.name,
        table.file_name,
        [column.heading for column in table.columns],
        [column.kind for column in table.columns],
        [
            [_value(row, column.key, column.labels) for column in table.columns]
            for row in conn.execute(table.query)
        ],
    )


def _about(sheets: Sequence[Sheet], now: datetime, migrations: Sequence[str]) -> Sheet:
    lines = [
        ("Exported at", f"{now:%Y-%m-%d %H:%M:%S %:z}"),
        ("Time zone", str(now.tzinfo)),
        ("Database version", migrations[-1]),
        ("Migrations applied", ", ".join(migrations)),
        *((f"Rows in {sheet.name}", str(len(sheet.rows))) for sheet in sheets),
        *_NOTES,
    ]
    return Sheet(
        "About",
        "about.csv",
        ("About this export", ""),
        ("text", "text"),
        lines,
    )


@contextmanager
def _reading(conn: sqlite3.Connection) -> Iterator[None]:
    """One transaction, so that a change saved meanwhile is in all that is read
    or in none; the caller's, if it has one."""
    if conn.in_transaction:
        yield
        return
    conn.execute("BEGIN")
    try:
        yield
    finally:
        conn.rollback()


def _migrations(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT name FROM schema_migrations ORDER BY name")
    return [row["name"] for row in rows]


def collect(conn: sqlite3.Connection, now: datetime) -> list[Sheet]:
    """Every sheet, "About" first, all read as of one moment.

    ``now`` is the time in the owner's zone.
    """
    with _reading(conn):
        sheets = [_sheet(conn, table) for table in TABLES]
        migrations = _migrations(conn)
    return [_about(sheets, now, migrations), *sheets]


@contextmanager
def exclusive() -> Iterator[None]:
    """One export or restore at a time: each holds everything in memory.

    Raises Busy if the one before it has not ended within WAIT_SECONDS.
    """
    if not _ONE_AT_A_TIME.acquire(timeout=WAIT_SECONDS):
        raise Busy
    try:
        yield
    finally:
        _ONE_AT_A_TIME.release()


def _add_restore_file(archive: bytes, restore_file: bytes) -> bytes:
    out = io.BytesIO(archive)
    with zipfile.ZipFile(out, "a", zipfile.ZIP_DEFLATED) as opened:
        opened.writestr(dump.FILE_NAME, restore_file)
    return out.getvalue()


def _stored(conn: sqlite3.Connection, now: datetime, job_time: time) -> bytes:
    zone = now.tzinfo
    assert isinstance(zone, ZoneInfo)  # noqa: S101 - the owner's zone
    return dump.to_json(
        dump.tables(conn),
        now,
        _migrations(conn),
        dump.sequences(conn),
        unsure_day(conn, zone, job_time),
    )


def build(
    conn: sqlite3.Connection,
    now: datetime,
    write: Callable[[Sequence[Sheet]], bytes],
    *,
    restorable: bool = False,
    job_time: time = DEFAULT_JOB_TIME,
) -> bytes:
    """The file that ``write`` makes of the sheets, one export at a time.

    With ``restorable``, ``write`` makes a .zip, and restore.json is put in it,
    read as of the same moment as the sheets. ``now`` is in the owner's zone and
    ``job_time`` is the daily job's there. Raises Busy as ``exclusive`` does.
    """
    with exclusive():
        with _reading(conn):
            sheets = collect(conn, now)
            stored = _stored(conn, now, job_time) if restorable else None
        data = write(sheets)
        return data if stored is None else _add_restore_file(data, stored)


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """How many rows each exported table holds."""
    return {
        table.table: conn.execute(
            # The names are the fixed ones of TABLES.
            f"SELECT COUNT(*) FROM {table.table}"  # noqa: S608
        ).fetchone()[0]
        for table in TABLES
    }
