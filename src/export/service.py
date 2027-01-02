"""Reading the database into sheets."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Sequence
from datetime import datetime

from export.model import Sheet, Value
from export.tables import EXCLUDED_TABLES, TABLES, Table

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
        "shows them); settings (the app stores none); and the login name and "
        "password, which are not in the database.",
    ),
)


class Busy(Exception):
    """Another export is still running."""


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


def collect(conn: sqlite3.Connection, now: datetime) -> list[Sheet]:
    """Every sheet, "About" first, all read as of one moment.

    ``now`` is the time in the owner's zone.
    """
    # One transaction, so that a change saved meanwhile is in all or in none.
    conn.execute("BEGIN")
    try:
        sheets = [_sheet(conn, table) for table in TABLES]
        migrations = [
            row["name"]
            for row in conn.execute("SELECT name FROM schema_migrations ORDER BY name")
        ]
    finally:
        conn.rollback()
    return [_about(sheets, now, migrations), *sheets]


def build(
    conn: sqlite3.Connection,
    now: datetime,
    write: Callable[[Sequence[Sheet]], bytes],
) -> bytes:
    """The file that ``write`` makes of the sheets, one export at a time.

    Raises Busy if the one before it has not ended within WAIT_SECONDS.
    """
    if not _ONE_AT_A_TIME.acquire(timeout=WAIT_SECONDS):
        raise Busy
    try:
        return write(collect(conn, now))
    finally:
        _ONE_AT_A_TIME.release()


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """How many rows each exported table holds."""
    return {
        table.table: conn.execute(
            # The names are the fixed ones of TABLES.
            f"SELECT COUNT(*) FROM {table.table}"  # noqa: S608
        ).fetchone()[0]
        for table in TABLES
    }
