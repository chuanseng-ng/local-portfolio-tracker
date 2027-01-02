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

from domain import market_rules
from domain.ledger import LedgerError, compute_position
from domain.snapshot_scope import latest_import_day
from export import dump
from export.dump import TableDump
from export.model import Value
from export.tables import TABLES
from repository import (
    cash_entries,
    imports,
    instruments,
    markets,
    other_assets,
    settings,
    snapshots,
    transactions,
)
from restore.reader import Refused, RestoreFile, damaged
from setup.db import migrate

# The migration from which an export carries the markets.
_OWN_MARKETS = "0016_manage_markets.sql"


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
# A form and the importer refuse these below nothing, or at nothing. What they
# take as it comes (a cash entry's conversion ratio, other holdings, CPF and SRS
# balances, history, the sheet's own figures) is not judged here, so that
# whatever the app has stored can be restored.
NOT_NEGATIVE = frozenset(
    {
        ("instruments", "manual_price"),
        ("instruments", "annual_dividend_per_unit"),
        ("instruments", "feed_dividend"),
        ("transactions", "units"),
        ("transactions", "price"),
        ("transactions", "fees"),
        ("cash_entries", "amount"),
        ("prices", "price"),
    }
)
ABOVE_ZERO = frozenset(
    {
        ("transactions", "split_ratio"),
        ("transactions", "split_new"),
        ("transactions", "split_old"),
        ("fx_rates", "rate"),
    }
)
# Far beyond any figure the app can have worked out, and far short of what
# would take all day to print. Counted without the zeros at the end, which a
# form keeps however many are typed.
_MOST_DIGITS = 1000
_FINEST = -1000
_LARGEST = 60
# A form's request is at most 1 MiB and the importer takes no longer a figure
# than a cell of a spreadsheet holds, so the app stores none longer than this.
# Checked before a figure is read, which takes many bytes a digit.
_LONGEST = 1024 * 1024 + 64
_MOST_PLACES = _LONGEST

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
        if len(text) > _LONGEST:
            return f"{column} is not a number the app can hold"
        try:
            number = Decimal(text)
        except InvalidOperation:
            return f"{column} is not a number"
        if not _holdable(number):
            return f"{column} is not a number the app can hold"
        if (table, column) in NOT_NEGATIVE and number < 0:
            return f"{column} is negative"
        if (table, column) in ABOVE_ZERO and number <= 0:
            return f"{column} is not more than 0"
    return None


def _holdable(number: Decimal) -> bool:
    if not number.is_finite():
        return False
    _, digits, exponent = number.as_tuple()
    assert isinstance(exponent, int)  # noqa: S101 - it is finite
    if not -_MOST_PLACES <= exponent <= _LARGEST:
        return False
    # Not normalize(), which rounds.
    significant = "".join(map(str, digits)).rstrip("0")
    if not significant or not number:
        return True
    return (
        len(significant) <= _MOST_DIGITS
        and exponent + len(digits) - len(significant) >= _FINEST
        and number.adjusted() <= _LARGEST
    )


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


def _load(
    scratch: sqlite3.Connection,
    tables: dict[str, TableDump],
    migrations: Sequence[str],
) -> None:
    # Those the app had at the export's level.
    expected = [name for name in dump.RESTORE_TABLES if dump.columns(scratch, name)]
    # Before the markets were the owner's, an export had none: they are the four
    # the migrations write. From then on the file's are all there are.
    if _OWN_MARKETS in migrations:
        scratch.execute("DELETE FROM markets")
    else:
        expected.remove("markets")
    for name in expected:
        if name not in tables:
            raise Refused(damaged(what=f"the table {name} is missing"))
    if len(tables) > len(expected):
        raise Refused(damaged(what="it holds a table that its version did not have"))
    for name in expected:
        _load_table(scratch, name, tables[name])


def _raise_counter(conn: sqlite3.Connection, table: str, seq: int) -> None:
    """The next id of ``table`` is past ``seq``. A counter is never put back."""
    changed = conn.execute(
        "UPDATE sqlite_sequence SET seq = max(seq, ?) WHERE name = ?", (seq, table)
    ).rowcount
    if not changed:
        conn.execute(
            "INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, seq)
        )


def _load_counters(scratch: sqlite3.Connection, counters: dict[str, int]) -> None:
    rows = scratch.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' "
        "AND sql LIKE '%AUTOINCREMENT%'"
    )
    counted = {row["name"] for row in rows} & set(dump.RESTORE_TABLES)
    if not set(counters) <= counted:
        raise Refused(damaged(what="its id counters are not the app's"))
    for name, seq in counters.items():
        _raise_counter(scratch, name, seq)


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


def _check_fund_currencies(scratch: sqlite3.Connection, table: TableDump) -> None:
    offered = markets.symbols_by_currency(scratch)
    numbers = _numbered(table, "id")
    for fund in other_assets.funds(scratch):
        if fund.currency not in offered:
            assert fund.id is not None  # noqa: S101 - it was read from a row
            what = "no market has its currency"
            raise Refused(damaged("manual_holdings", numbers[fund.id], what))


def _check_markets(scratch: sqlite3.Connection, table: TableDump | None) -> None:
    listed = markets.list_markets(scratch)
    if not any(market.code == market_rules.BASE_MARKET for market in listed):
        raise Refused(damaged(what="the SGD market is missing"))
    if table is None:
        return
    numbers = _numbered(table, "code")
    for market in listed:
        if fault := market_rules.unlike_the_apps(market):
            raise Refused(damaged("markets", numbers[market.code], fault))
    # The app numbers them 1 up; a number near the largest the database holds
    # would leave no room for the next.
    for row in scratch.execute("SELECT code, sort_order FROM markets"):
        if not 0 <= row["sort_order"] <= market_rules.MAX_SORT_ORDER:
            raise Refused(damaged("markets", numbers[row["code"]], "its order"))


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
    _check_markets(scratch, file.tables.get("markets"))
    if funds := file.tables.get("manual_holdings"):
        _check_fund_currencies(scratch, funds)
    _check_ledgers(scratch, file.tables["transactions"])
    _try("retirement_balances", 1, partial(other_assets.balances, scratch))
    _try("snapshots", 1, partial(snapshots.days, scratch))
    _try("snapshot_skips", 1, partial(snapshots.skips, scratch))


def _note_unsure_day(scratch: sqlite3.Connection, said: str | None) -> None:
    """Keep the day History cannot vouch for, which this app's own upgrade
    times would get wrong. A file that does not say leaves the day of the import
    in doubt, as nothing in it can clear it."""
    if said is None:
        day = latest_import_day(scratch)
        said = day.isoformat() if day else ""
    settings.put(scratch, settings.UNSURE_DAY, said)


def prepare(file: RestoreFile) -> sqlite3.Connection:
    """A scratch database holding the export, upgraded and checked; the caller
    closes it. Raises Refused."""
    scratch = sqlite3.connect(":memory:")
    try:
        scratch.row_factory = sqlite3.Row
        scratch.execute("PRAGMA foreign_keys = ON")
        migrate(scratch, only=file.migrations)
        _load(scratch, file.tables, file.migrations)
        _load_counters(scratch, file.sequences)
        scratch.commit()
        try:
            migrate(scratch)
            # A row an export holds without a scope is from before rows said
            # one, and counted everything. Left unsaid, the next start would
            # judge it by when this database was upgraded.
            scratch.execute("UPDATE snapshots SET scope = 'all' WHERE scope IS NULL")
            _note_unsure_day(scratch, file.unsure_day)
            scratch.commit()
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
        # Deleting everything leaves the markets; a restore replaces them too.
        conn.execute("DELETE FROM markets")
        for name, table in wanted.items():
            for row in table.rows:
                _insert(conn, name, table.columns, row)
        unsure = settings.get(prepared, settings.UNSURE_DAY)
        assert unsure is not None  # noqa: S101 - prepare() noted it
        settings.put(conn, settings.UNSURE_DAY, unsure)
        counters = dump.sequences(prepared)
        for name, seq in counters.items():
            _raise_counter(conn, name, seq)
        found = dump.sequences(conn)
        if dump.tables(conn) != wanted or any(
            found.get(name, -1) < seq for name, seq in counters.items()
        ):
            raise Mismatch
        if commit:
            conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {name: len(table.rows) for name, table in wanted.items()}
