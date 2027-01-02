"""Reading the database into sheets."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import datetime

from export.model import Sheet, Value
from export.tables import EXCLUDED_TABLES, TABLES, Table

__all__ = ["EXCLUDED_TABLES", "TABLES", "collect", "counts"]

_NOTES = (
    (
        "Amounts",
        "As stored. In the workbook an amount with up to 15 significant digits is "
        "a number; a longer one is text, so that no digit is lost.",
    ),
    ("Dates", "Year, month, day."),
    (
        "Text in CSV files",
        "Text that a spreadsheet could read as a formula has an apostrophe put in "
        "front of it. In the workbook such text is stored as text, unchanged.",
    ),
    ("Figures", "Real figures, whether or not amounts are hidden on screen."),
)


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


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """How many rows each exported table holds."""
    return {
        table.table: conn.execute(
            # The names are the fixed ones of TABLES.
            f"SELECT COUNT(*) FROM {table.table}"  # noqa: S608
        ).fetchone()[0]
        for table in TABLES
    }
