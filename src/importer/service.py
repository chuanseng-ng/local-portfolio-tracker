"""Writing a parsed workbook to the database, in one transaction."""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
from collections.abc import Sequence

from importer.model import ParsedWorkbook, Problem
from importer.parser import ledger_problems, ledger_txn
from repository import (
    imports,
    instruments,
    markets,
    prices,
    settings,
    snapshots,
    transactions,
)
from repository.markets import Market

_MAX_FILE_NAME = 100
# The markets the spreadsheet's tabs are of, as the app first had them: the
# currency the sheet's amounts are in, its symbol, and the market's name.
_SHEET_MARKETS = {
    "SGD": ("SGD", "S$", "SGD"),
    "USD": ("USD", "US$", "USD"),
    "GBP": ("USD", "US$", "UK"),
    "TWD": ("TWD", "NT$", "TWD"),
}


class ImportRejected(Exception):
    """Nothing was written; ``problems`` says why."""

    def __init__(self, problems: Sequence[Problem]) -> None:
        super().__init__("; ".join(problem.message for problem in problems))
        self.problems = list(problems)


class DatabaseNotEmpty(ImportRejected):
    """There is data already, which an import would double."""

    def __init__(self) -> None:
        super().__init__(
            [Problem("", None, "The app already holds data, so nothing was imported.")]
        )


def database_is_empty(conn: sqlite3.Connection) -> bool:
    return not imports.holds_data(conn)


def wipe(conn: sqlite3.Connection) -> None:
    """Remove the owner's data, keeping markets and settings.

    Not committed: it belongs to the transaction of the import that follows,
    which takes it back if it fails. Take a backup first.
    """
    imports.delete_all(conn)


def _needed(
    conn: sqlite3.Connection, parsed: ParsedWorkbook
) -> list[tuple[str, Market | None]]:
    """The markets the workbook has instruments in, each as the app now has it."""
    used = {item.market_code for item in parsed.instruments}
    return [(code, markets.get(conn, code)) for code in _SHEET_MARKETS if code in used]


def market_changes(conn: sqlite3.Connection, parsed: ParsedWorkbook) -> list[str]:
    """What importing would do to the owner's markets, to be said beforehand."""
    said = []
    for code, market in _needed(conn, parsed):
        currency, _, label = _SHEET_MARKETS[code]
        if market is None:
            sentence = f"The {label} market was removed, so it is added again"
            name = _free_name(conn, label)
            if name != label:
                sentence += f" as {name}, since another market is called {label}"
            said.append(f"{sentence}.")
            continue
        if market.currency != currency:
            said.append(
                f"The {market.label} market is set to {currency}, the currency "
                "the spreadsheet has it in."
            )
        if market.hidden:
            said.append(f"The {market.label} market is hidden, so it is shown again.")
    return said


def _free_name(conn: sqlite3.Connection, label: str) -> str:
    name, number = label, 1
    while markets.label_taken(conn, name):
        number += 1
        name = f"{label} {number}"
    return name


def _ready_markets(conn: sqlite3.Connection, parsed: ParsedWorkbook) -> None:
    """Make the markets the workbook needs be there to write into. Only for a
    database that holds nothing, so no record changes its currency."""
    if market_changes(conn, parsed):
        # A page left open from before shows the markets as they were.
        settings.new_generation(conn)
    for code, market in _needed(conn, parsed):
        currency, symbol, label = _SHEET_MARKETS[code]
        if market is None:
            name = _free_name(conn, label)
            markets.create(
                conn, currency=currency, symbol=symbol, label=name, code=code
            )
            continue
        if market.currency != currency:
            markets.update(
                conn, code, currency=currency, symbol=symbol, label=market.label
            )
        if market.hidden:
            markets.set_hidden(conn, code, False)


def _write(
    conn: sqlite3.Connection,
    parsed: ParsedWorkbook,
    file_name: str,
    now: dt.datetime,
) -> int:
    _ready_markets(conn, parsed)
    ids: dict[tuple[str, str], int] = {}
    for item in parsed.instruments:
        instrument_id = instruments.create(
            conn,
            name=item.name,
            market_code=item.market_code,
            category=item.category,
            sector=item.sector,
            ticker=item.ticker,
        )
        # Which dates the manual price; the ticker stays unchecked. The sheet
        # does not say when its dividend figure was typed.
        instruments.update_details(
            conn,
            instrument_id,
            category=item.category,
            sector=item.sector,
            ticker=item.ticker,
            manual_price=item.manual_price,
            annual_dividend_per_unit=item.annual_dividend_per_unit,
            today=parsed.as_of,
            # The spreadsheet has no such column: no ticker means not listed.
            unlisted=item.ticker is None,
            dividend_typed=False,
        )
        ids[item.market_code, item.name] = instrument_id

    # In sheet order, so that ids keep that order within a date.
    transaction_ids = [
        transactions.insert(
            conn,
            ids[txn.market_code, txn.instrument_name],
            ledger_txn(txn),
            txn.remarks,
        )
        for txn in parsed.transactions
    ]
    for entry in parsed.cash_entries:
        imports.add_cash_entry(conn, entry)
    for row in parsed.history:
        snapshots.save(
            conn,
            row.date,
            cost=row.cost,
            value=row.value,
            cash=row.cash,
            unrealised=row.unrealised,
            realised=row.realised,
            dividends_collected=row.dividends_collected,
            expected_annual_dividends=row.expected_annual_dividends,
        )
    for holding in parsed.unlisted:
        imports.add_unlisted(conn, holding, parsed.as_of)
    for balance in parsed.retirement:
        imports.add_retirement(conn, balance, parsed.as_of)
    for rate in parsed.rates:
        prices.set_rate(conn, rate.pair, now.date(), rate.rate)

    # Only a workbook with crypto rows had a choice to record.
    choice = parsed.crypto_left_out
    run_id = imports.create_run(
        conn,
        now,
        re.split(r"[/\\]", file_name)[-1][:_MAX_FILE_NAME],
        {
            **parsed.counts,
            "skipped_rows": dict(parsed.skipped_rows),
            "history_duplicates": parsed.history_duplicates,
            **({} if choice is None else {"crypto_left_out": choice}),
        },
        parsed.formulas,
        parsed.adjustments,
    )
    for figure in parsed.sheet_figures:
        index = figure.transaction_index
        imports.add_figure(
            conn,
            run_id,
            figure,
            ids[figure.market_code, figure.name],
            None if index is None else transaction_ids[index],
        )
    return run_id


def run_import(
    conn: sqlite3.Connection,
    parsed: ParsedWorkbook,
    file_name: str,
    now: dt.datetime,
    *,
    commit: bool = True,
) -> int:
    """Write everything and return the run's id, or write nothing.

    A transaction already open, such as one that holds a ``wipe``, is carried
    on. Any failure rolls all of it back. With ``commit`` False a success is
    left for the caller to commit.
    """
    if not conn.in_transaction:
        # The write lock comes before the check, so that of two imports sent
        # together only one finds the database empty.
        conn.execute("BEGIN IMMEDIATE")
    try:
        if not database_is_empty(conn):
            raise DatabaseNotEmpty
        if problems := ledger_problems(parsed.transactions):
            raise ImportRejected(problems)
        run_id = _write(conn, parsed, file_name, now)
        if commit:
            conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return run_id
