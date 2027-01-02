"""Import runs, and the rows that only an import writes. The caller commits."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

from domain import cash
from importer.model import (
    Adjustment,
    CashEntry,
    FigureKind,
    Formula,
    Retirement,
    SheetFigure,
    Unlisted,
)
from repository import cash_entries, other_assets, settings

# Every table of the owner's data, each before the tables it points to. Not the
# markets, which stay as the owner set them up unless a restore replaces them;
# nor the settings, nor the forms already sent, so that one sent again is still
# known.
_DATA_TABLES = (
    "import_sheet_figures",
    "import_runs",
    "cash_entries",
    "transactions",
    "prices",
    "instruments",
    "fx_rates",
    "fx_history_asked",  # with the rates gone, they are to be asked for again
    "manual_holdings",
    "retirement_balances",
    "snapshots",
    "snapshot_skips",
    "undo_entries",
    "feed_runs",
)


@dataclass(frozen=True)
class ImportRun:
    id: int
    imported_at: dt.datetime
    file_name: str
    counts: Mapping[str, Any]  # of each kind, and of what was skipped
    formulas: tuple[Formula, ...]
    adjustments: tuple[Adjustment, ...]  # what was changed or left out


@dataclass(frozen=True)
class StoredFigure:
    """A figure of the sheet's, with the instrument it belongs to."""

    kind: FigureKind
    instrument_id: int
    transaction_id: int | None
    market_code: str
    name: str
    sheet: str
    row: int
    units: Decimal | None
    cost: Decimal | None
    realised: Decimal | None
    dividends: Decimal | None


def _text(number: Decimal | None) -> str | None:
    return None if number is None else str(number)


def _decimal(text: str | None) -> Decimal | None:
    return None if text is None else Decimal(text)


def holds_data(conn: sqlite3.Connection) -> bool:
    """Whether there is anything of the owner's that an import would add to."""
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM instruments) "
        "OR EXISTS (SELECT 1 FROM transactions) "
        "OR EXISTS (SELECT 1 FROM cash_entries) "
        "OR EXISTS (SELECT 1 FROM manual_holdings) "
        "OR EXISTS (SELECT 1 FROM retirement_balances)"
    ).fetchone()
    return bool(row[0])


def delete_all(conn: sqlite3.Connection) -> None:
    """Empty every table of the owner's data, ahead of what replaces it."""
    for table in _DATA_TABLES:
        # The names are the fixed ones above.
        conn.execute(f"DELETE FROM {table}")  # noqa: S608
    # Ids are used again from here, so that a page opened before names other
    # records than it shows.
    settings.new_generation(conn)
    settings.forget(conn, settings.UNSURE_DAY)


def add_cash_entry(conn: sqlite3.Connection, entry: CashEntry) -> None:
    """An imported row: it stands on its own, tied to no trade."""
    cash_entries.add(conn, cash.CashEntry(id=None, **asdict(entry)))


def add_unlisted(conn: sqlite3.Connection, item: Unlisted, as_of: dt.date) -> None:
    """The spreadsheet's unlisted funds, which are in the base currency."""
    other_assets.add_fund(
        conn,
        other_assets.UnlistedFund(
            None,
            item.name,
            "SGD",
            item.cost,
            item.current_value,
            None,
            as_of,
        ),
    )


def add_retirement(conn: sqlite3.Connection, item: Retirement, as_of: dt.date) -> None:
    """An imported row, shown as it is, even a second one of an account."""
    other_assets.add_balance(
        conn,
        other_assets.RetirementBalance(
            None, item.account, item.amount, item.remarks, as_of
        ),
        allow_duplicate=True,
    )


def create_run(
    conn: sqlite3.Connection,
    imported_at: dt.datetime,
    file_name: str,
    counts: Mapping[str, Any],
    formulas: Sequence[Formula],
    adjustments: Sequence[Adjustment],
) -> int:
    # This import, not a restored one, now says which day is in doubt.
    settings.forget(conn, settings.UNSURE_DAY)
    cursor = conn.execute(
        "INSERT INTO import_runs (imported_at, file_name, counts, formulas, "
        "adjustments) VALUES (?, ?, ?, ?, ?)",
        (
            imported_at.isoformat(timespec="seconds"),
            file_name,
            json.dumps(counts),
            json.dumps([asdict(formula) for formula in formulas]),
            json.dumps([asdict(change) for change in adjustments]),
        ),
    )
    assert cursor.lastrowid is not None  # noqa: S101 - always set by an INSERT
    return cursor.lastrowid


def add_figure(
    conn: sqlite3.Connection,
    run_id: int,
    figure: SheetFigure,
    instrument_id: int,
    transaction_id: int | None,
) -> None:
    conn.execute(
        "INSERT INTO import_sheet_figures (run_id, kind, instrument_id, "
        "transaction_id, sheet, row, units, cost, realised, dividends) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id,
            figure.kind,
            instrument_id,
            transaction_id,
            figure.sheet,
            figure.row,
            _text(figure.units),
            _text(figure.cost),
            _text(figure.realised),
            _text(figure.dividends),
        ),
    )


def _run(row: sqlite3.Row) -> ImportRun:
    return ImportRun(
        id=row["id"],
        imported_at=dt.datetime.fromisoformat(row["imported_at"]),
        file_name=row["file_name"],
        counts=json.loads(row["counts"]),
        formulas=tuple(Formula(**item) for item in json.loads(row["formulas"])),
        adjustments=tuple(
            Adjustment(**item) for item in json.loads(row["adjustments"])
        ),
    )


def get_run(conn: sqlite3.Connection, run_id: int) -> ImportRun | None:
    row = conn.execute("SELECT * FROM import_runs WHERE id = ?", (run_id,)).fetchone()
    return _run(row) if row else None


def latest_run(conn: sqlite3.Connection) -> ImportRun | None:
    row = conn.execute("SELECT * FROM import_runs ORDER BY id DESC LIMIT 1").fetchone()
    return _run(row) if row else None


def figures_for_run(conn: sqlite3.Connection, run_id: int) -> list[StoredFigure]:
    """In the order imported; those of an instrument since removed are left out."""
    rows = conn.execute(
        "SELECT f.*, i.name, i.market_code FROM import_sheet_figures f "
        "JOIN instruments i ON i.id = f.instrument_id "
        "WHERE f.run_id = ? ORDER BY f.rowid",
        (run_id,),
    )
    return [
        StoredFigure(
            kind=row["kind"],
            instrument_id=row["instrument_id"],
            transaction_id=row["transaction_id"],
            market_code=row["market_code"],
            name=row["name"],
            sheet=row["sheet"],
            row=row["row"],
            units=_decimal(row["units"]),
            cost=_decimal(row["cost"]),
            realised=_decimal(row["realised"]),
            dividends=_decimal(row["dividends"]),
        )
        for row in rows
    ]
