"""Checking an export, and putting it in place of what the app holds.

Its rows go first into a scratch database in memory, made by the app's own
migrations up to the export's level and then upgraded by the rest, so that an
older export becomes what a database of that age would. Only rows that pass the
schema, these checks and the app's own readers are copied into the app.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import partial

from domain.ledger import LedgerError, compute_position
from export import dump
from export.dump import TableDump
from export.model import Value
from export.tables import TABLES
from repository import (
    cash_entries,
    imports,
    instruments,
    other_assets,
    snapshots,
    transactions,
)
from restore.reader import Refused, RestoreFile, damaged
from setup.db import migrate


def _columns_of(kind: str) -> frozenset[tuple[str, str]]:
    return frozenset(
        (table.table, column.key)
        for table in TABLES
        for column in table.columns
        if column.kind == kind and table.table in dump.RESTORE_TABLES
    )


DATE_COLUMNS = _columns_of("date")
# The old spreadsheet's figures are in no sheet of the export.
AMOUNT_COLUMNS = _columns_of("amount") | {
    ("import_sheet_figures", name)
    for name in ("units", "cost", "realised", "dividends")
}
# Far beyond any figure the app can have worked out, and far short of what
# would take all day to print.
_MAX_FIGURE = 100
_FINEST = -100
_LARGEST = 30

# What SQLite found wrong with a row, in the owner's words.
_BROKEN = {
    "SQLITE_CONSTRAINT_PRIMARYKEY": "the same as an earlier row",
    "SQLITE_CONSTRAINT_UNIQUE": "the same as an earlier row",
    "SQLITE_CONSTRAINT_FOREIGNKEY": "it refers to a row that is not there",
    "SQLITE_CONSTRAINT_NOTNULL": "a value is missing",
}
_NOT_ALLOWED = "a value the app does not allow"


class Mismatch(Exception):
    """What was written is not what was checked; it has been rolled back."""


def _insert(
    conn: sqlite3.Connection,
    table: str,
    columns: Sequence[str],
    row: Sequence[Value],
) -> None:
    names = ", ".join(f'"{name}"' for name in columns)
    marks = ", ".join("?" * len(columns))
    # The names are those of the schema, never the file's.
    conn.execute(
        f"INSERT INTO {table} ({names}) VALUES ({marks})",  # noqa: S608
        tuple(row),
    )


def _fault(table: str, column: str, value: Value) -> str | None:
    """What is wrong with a value that SQLite would take."""
    if value is None:
        return None
    text = str(value)
    if (table, column) in DATE_COLUMNS:
        try:
            if date.fromisoformat(text).isoformat() == text:
                return None
        except ValueError:
            pass
        return f"{column} is not a date"
    if (table, column) in AMOUNT_COLUMNS:
        if len(text) <= _MAX_FIGURE:
            try:
                number = Decimal(text)
            except InvalidOperation:
                return f"{column} is not a number"
            if number.is_finite():
                exponent = int(number.as_tuple().exponent)
                if exponent >= _FINEST and number.adjusted() <= _LARGEST:
                    return None
        return f"{column} is not a number the app can hold"
    return None


def _load_table(scratch: sqlite3.Connection, name: str, table: TableDump) -> None:
    described = {column["name"]: column for column in dump.columns(scratch, name)}
    if set(table.columns) != set(described):
        raise Refused(damaged(name, what="its columns are not the app's"))
    columns = [str(described[column]["name"]) for column in table.columns]
    for number, row in enumerate(table.rows, 1):
        for column, value in zip(columns, row, strict=True):
            # Checked before SQLite turns the one into the other.
            wanted = int if described[column]["type"] == "INTEGER" else str
            if value is None:
                # SQLite lets a key be empty, or makes one up.
                if described[column]["pk"]:
                    raise Refused(damaged(name, number, f"{column} is missing"))
            elif type(value) is not wanted:
                kind = "whole number" if wanted is int else "text"
                raise Refused(damaged(name, number, f"{column} is not {kind}"))
            elif fault := _fault(name, column, value):
                raise Refused(damaged(name, number, fault))
        try:
            _insert(scratch, name, columns, row)
        except sqlite3.IntegrityError as error:
            what = _BROKEN.get(error.sqlite_errorname, _NOT_ALLOWED)
            raise Refused(damaged(name, number, what)) from error
        # A whole number beyond 64 bits, or half of a character.
        except (sqlite3.Error, OverflowError, UnicodeError) as error:
            raise Refused(damaged(name, number, _NOT_ALLOWED)) from error


def _load(scratch: sqlite3.Connection, tables: dict[str, TableDump]) -> None:
    # Those the app had at the export's level.
    expected = [name for name in dump.RESTORE_TABLES if dump.columns(scratch, name)]
    for name in expected:
        if name not in tables:
            raise Refused(damaged(what=f"the table {name} is missing"))
    if len(tables) > len(expected):
        raise Refused(damaged(what="it holds a table that its version did not have"))
    for name in expected:
        _load_table(scratch, name, tables[name])


def _try(table: str, row: int, read: Callable[[], object]) -> None:
    try:
        read()
    except Exception as error:
        raise Refused(damaged(table, row, "the app cannot read it")) from error


def _numbered(table: TableDump, column: str) -> dict[Value, int]:
    """The place of each row in the file, by what it holds in ``column``."""
    at = list(table.columns).index(column)
    return {row[at]: number for number, row in enumerate(table.rows, 1)}


def _read_import(scratch: sqlite3.Connection, run_id: int) -> None:
    run = imports.get_run(scratch, run_id)
    if run is None or not isinstance(run.counts, dict):
        raise ValueError("not a record of an import")
    imports.figures_for_run(scratch, run_id)


def _check_ledgers(scratch: sqlite3.Connection, table: TableDump) -> None:
    """Every instrument's entries, in turn, as the app adds them up."""
    numbers = _numbered(table, "id")
    rows = scratch.execute("SELECT DISTINCT instrument_id FROM transactions")
    for instrument_id in [row["instrument_id"] for row in rows]:
        ids = scratch.execute(
            "SELECT id FROM transactions WHERE instrument_id = ? ORDER BY date, id",
            (instrument_id,),
        ).fetchall()
        for row in ids:
            read = partial(transactions.get, scratch, row["id"])
            _try("transactions", numbers[row["id"]], read)
        history = transactions.list_for_instrument(scratch, instrument_id)
        try:
            compute_position(history)
        except LedgerError as error:
            number = numbers[history[error.txn_index].id]
            raise Refused(damaged("transactions", number, error.message)) from error
        except Exception as error:
            number = numbers[ids[0]["id"]]
            raise Refused(
                damaged("transactions", number, "the app cannot read it")
            ) from error


def _check_with_the_app(scratch: sqlite3.Connection, file: RestoreFile) -> None:
    """Read everything once, as the pages would."""
    readers: Sequence[tuple[str, Callable[[sqlite3.Connection, int], object]]] = (
        ("instruments", instruments.get),
        ("cash_entries", cash_entries.get),
        ("manual_holdings", other_assets.get_fund),
        ("import_runs", _read_import),
    )
    for table, read in readers:
        if table not in file.tables:
            continue
        for row_id, number in _numbered(file.tables[table], "id").items():
            assert isinstance(row_id, int)  # noqa: S101 - checked on loading
            _try(table, number, partial(read, scratch, row_id))
    _check_ledgers(scratch, file.tables["transactions"])
    _try("retirement_balances", 1, partial(other_assets.balances, scratch))
    _try("snapshots", 1, partial(snapshots.days, scratch))
    _try("snapshot_skips", 1, partial(snapshots.skips, scratch))


def prepare(file: RestoreFile) -> sqlite3.Connection:
    """A scratch database holding the export, upgraded and checked; the caller
    closes it. Raises Refused."""
    scratch = sqlite3.connect(":memory:")
    try:
        scratch.row_factory = sqlite3.Row
        scratch.execute("PRAGMA foreign_keys = ON")
        migrate(scratch, only=file.migrations)
        _load(scratch, file.tables)
        scratch.commit()
        try:
            migrate(scratch)
        except sqlite3.Error as error:
            raise Refused(
                damaged(what="its rows could not be brought up to date")
            ) from error
        _check_with_the_app(scratch, file)
    except BaseException:
        scratch.close()
        raise
    return scratch


def restore(
    conn: sqlite3.Connection, prepared: sqlite3.Connection, *, commit: bool = True
) -> dict[str, int]:
    """Put what ``prepare`` made in place of everything the app holds, and
    return the rows of each table.

    All of it in one transaction, the caller's if one is open. Every row is then
    compared with the prepared one; on any difference, or any failure, the
    transaction is rolled back. With ``commit`` False a success is left for the
    caller to commit. Take a backup first.
    """
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        wanted = dump.tables(prepared)
        imports.delete_all(conn)
        for name, table in wanted.items():
            for row in table.rows:
                _insert(conn, name, table.columns, row)
        if dump.tables(conn) != wanted:
            raise Mismatch
        if commit:
            conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {name: len(table.rows) for name, table in wanted.items()}
