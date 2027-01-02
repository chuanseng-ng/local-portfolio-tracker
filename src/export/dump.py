"""restore.json: the tables exactly as stored, which a restore reads back.

The CSV files and the workbook are for people: they label values, join tables
and cannot tell an empty text from a missing one. This file does none of that.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from export.model import Value

FILE_NAME = "restore.json"
FORMAT = "local-portfolio-tracker"
# Of the JSON's shape only: the list of migrations covers changes to the tables.
FORMAT_VERSION = 1

# Each after what it refers to.
RESTORE_TABLES = (
    "instruments",
    "transactions",
    "cash_entries",
    "manual_holdings",
    "retirement_balances",
    "snapshots",
    "snapshot_skips",
    "prices",
    "fx_rates",
    "import_runs",
    "import_sheet_figures",
)
# Every other table, with why a restore does without it.
NOT_RESTORED = {
    "markets": "the app's own list, which its migrations write",
    "schema_migrations": "the file names the migrations instead",
    "undo_entries": "takes back the latest change, for a short while only",
    "form_submissions": "stops a form being saved twice, for a day",
    "feed_runs": "the log of price refreshes",
    # A restore empties it, so that no record of one database speaks for another.
    "fx_history_asked": "what the price feed was asked; the app asks again",
    "settings": "the app's notes about this database; the file says what is needed",
}


@dataclass(frozen=True)
class TableDump:
    columns: Sequence[str]
    rows: Sequence[Sequence[Value]]


def columns(conn: sqlite3.Connection, table: str) -> list[sqlite3.Row]:
    """What PRAGMA table_info says of each column, by the column's name.

    By name, since the order of the columns depends on the order in which a
    database got its migrations.
    """
    # The names are the fixed ones of RESTORE_TABLES.
    found = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return sorted(found, key=lambda column: str(column["name"]))


def _table(conn: sqlite3.Connection, table: str) -> TableDump | None:
    described = columns(conn, table)
    if not described:
        return None
    names = [str(column["name"]) for column in described]
    keys = sorted(
        (column["pk"], column["name"]) for column in described if column["pk"]
    )
    # Without a key, the order written in, which the import report goes by.
    order = ", ".join(name for _, name in keys) or "rowid"
    selected = ", ".join(f'"{name}"' for name in names)
    # The names are those of the database's own schema.
    rows = conn.execute(
        f"SELECT {selected} FROM {table} ORDER BY {order}"  # noqa: S608
    )
    return TableDump(names, [list(row) for row in rows])


def tables(conn: sqlite3.Connection) -> dict[str, TableDump]:
    """Every table to be restored that there is, its rows in the order of its
    key. No transaction of its own: the caller's is read."""
    found = {name: _table(conn, name) for name in RESTORE_TABLES}
    return {name: table for name, table in found.items() if table is not None}


def sequences(conn: sqlite3.Connection) -> dict[str, int]:
    """The highest id each table that never reuses one has given out, which can
    be further on than its last row."""
    rows = conn.execute("SELECT name, seq FROM sqlite_sequence ORDER BY name")
    return {name: seq for name, seq in rows if name in RESTORE_TABLES}


def to_json(
    found: Mapping[str, TableDump],
    now: datetime,
    migrations: Sequence[str],
    counters: Mapping[str, int],
    unsure_day: date | None,
) -> bytes:
    """``unsure_day`` is the day History cannot vouch for, which only the
    database exported can work out."""
    document = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "exported_at": now.isoformat(timespec="seconds"),
        "migrations": list(migrations),
        "tables": {
            name: {"columns": list(table.columns), "rows": list(table.rows)}
            for name, table in found.items()
        },
        "sequences": dict(counters),
        "unsure_day": None if unsure_day is None else unsure_day.isoformat(),
    }
    return json.dumps(document, ensure_ascii=True, separators=(",", ":")).encode(
        "ascii"
    )
