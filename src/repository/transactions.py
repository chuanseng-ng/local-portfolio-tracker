"""Transactions. Writes are left for the caller to commit.

That lets a caller check the whole history after a change and roll back.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from domain.history import Dividend
from domain.ledger import Txn


@dataclass(frozen=True, kw_only=True)
class TxnRow(Txn):
    instrument_id: int
    instrument_name: str
    market_code: str
    remarks: str | None
    created_at: str
    closing: str | None = None  # "expiry" for the entry that wrote a position off


_SELECT = (
    "SELECT t.*, i.name AS instrument_name, i.market_code "
    "FROM transactions t JOIN instruments i ON i.id = t.instrument_id "
)


def _decimal(text: str | None) -> Decimal | None:
    return None if text is None else Decimal(text)


def _text(number: Decimal | None) -> str | None:
    return None if number is None else str(number)


def _txn(row: sqlite3.Row) -> Txn:
    return Txn(
        id=row["id"],
        date=date.fromisoformat(row["date"]),
        type=row["type"],
        units=Decimal(row["units"]),
        price=Decimal(row["price"]),
        fees=Decimal(row["fees"]),
        split_ratio=_decimal(row["split_ratio"]),
        split_new=_decimal(row["split_new"]),
        split_old=_decimal(row["split_old"]),
    )


def _txn_row(row: sqlite3.Row) -> TxnRow:
    return TxnRow(
        **vars(_txn(row)),
        instrument_id=row["instrument_id"],
        instrument_name=row["instrument_name"],
        market_code=row["market_code"],
        remarks=row["remarks"],
        created_at=row["created_at"],
        closing=row["closing"],
    )


def _values(txn: Txn, remarks: str | None) -> tuple[str | None, ...]:
    """The columns a transaction is written to, in the order of the SQL below."""
    new, old = txn.split_new, txn.split_old
    if txn.type == "Split" and (new is None or old is None):
        new, old = txn.split_ratio, Decimal(1)  # a ratio alone is "ratio for 1"
    return (
        txn.date.isoformat(),
        txn.type,
        str(txn.units),
        str(txn.price),
        str(txn.fees),
        _text(txn.split_ratio),
        _text(new),
        _text(old),
        remarks,
    )


def dividends(conn: sqlite3.Connection) -> list[Dividend]:
    """Every dividend entry, whatever became of its instrument."""
    rows = conn.execute(
        "SELECT t.date, t.units, t.price, m.currency FROM transactions t "
        "JOIN instruments i ON i.id = t.instrument_id "
        "JOIN markets m ON m.code = i.market_code "
        "WHERE t.type = 'Div' ORDER BY t.date, t.id"
    )
    return [
        Dividend(
            date.fromisoformat(r["date"]),
            r["currency"],
            # As the ledger adds a dividend to a position.
            Decimal(r["units"]) * Decimal(r["price"]),
        )
        for r in rows
    ]


def foreign_income_dates(
    conn: sqlite3.Connection, base_currency: str
) -> dict[str, list[date]]:
    """The days with a sale or a dividend, by foreign currency."""
    rows = conn.execute(
        "SELECT DISTINCT m.currency, t.date FROM transactions t "
        "JOIN instruments i ON i.id = t.instrument_id "
        "JOIN markets m ON m.code = i.market_code "
        "WHERE t.type IN ('Sell', 'Div') AND m.currency != ? ORDER BY t.date",
        (base_currency,),
    )
    found: dict[str, list[date]] = {}
    for row in rows:
        found.setdefault(row["currency"], []).append(date.fromisoformat(row["date"]))
    return found


def list_for_instrument(conn: sqlite3.Connection, instrument_id: int) -> list[Txn]:
    rows = conn.execute(
        "SELECT * FROM transactions WHERE instrument_id = ? ORDER BY date, id",
        (instrument_id,),
    )
    return [_txn(row) for row in rows]


def list_filtered(
    conn: sqlite3.Connection,
    *,
    market_code: str | None = None,
    instrument_id: int | None = None,
    type: str | None = None,
    year: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[TxnRow]:
    """Newest first; a filter left as None does not restrict."""
    clauses: list[str] = []
    params: list[str | int] = []
    if market_code is not None:
        clauses.append("i.market_code = ?")
        params.append(market_code)
    if instrument_id is not None:
        clauses.append("t.instrument_id = ?")
        params.append(instrument_id)
    if type is not None:
        clauses.append("t.type = ?")
        params.append(type)
    if year is not None:
        clauses.append("t.date BETWEEN ? AND ?")
        params += [f"{year:04d}-01-01", f"{year:04d}-12-31"]
    # Only the fixed fragments above are joined; values are all parameters.
    where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
    rows = conn.execute(
        _SELECT + where + "ORDER BY t.date DESC, t.id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    return [_txn_row(row) for row in rows]


def get(conn: sqlite3.Connection, id: int) -> TxnRow | None:
    row = conn.execute(_SELECT + "WHERE t.id = ?", (id,)).fetchone()
    return _txn_row(row) if row else None


def closing_of(conn: sqlite3.Connection, instrument_id: int) -> TxnRow | None:
    """The entry that wrote this instrument's position off, if one has."""
    row = conn.execute(
        _SELECT + "WHERE t.instrument_id = ? AND t.closing IS NOT NULL",
        (instrument_id,),
    ).fetchone()
    return _txn_row(row) if row else None


def insert(
    conn: sqlite3.Connection,
    instrument_id: int,
    txn: Txn,
    remarks: str | None,
    created_at: str | None = None,
    closing: str | None = None,
) -> int:
    """Add a transaction and return its id.

    A ``txn`` that already has an id is a deleted row being put back: it gets
    that id again, and so its place among that day's rows. A new one gets an id
    that no row has had. ``created_at`` defaults to now.
    """
    cursor = conn.execute(
        "INSERT INTO transactions (id, date, type, units, price, fees, split_ratio, "
        "split_new, split_old, remarks, instrument_id, created_at, closing) "
        # A NULL id makes SQLite choose the next one.
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP), ?)",
        (txn.id, *_values(txn, remarks), instrument_id, created_at, closing),
    )
    assert cursor.lastrowid is not None  # noqa: S101 - always set by an INSERT
    return cursor.lastrowid


def update(conn: sqlite3.Connection, id: int, txn: Txn, remarks: str | None) -> None:
    """Change a transaction in place; it stays with its instrument."""
    cursor = conn.execute(
        "UPDATE transactions SET date = ?, type = ?, units = ?, price = ?, "
        "fees = ?, split_ratio = ?, split_new = ?, split_old = ?, remarks = ? "
        "WHERE id = ?",
        (*_values(txn, remarks), id),
    )
    if not cursor.rowcount:
        raise LookupError(f"No transaction {id}")


def delete(conn: sqlite3.Connection, id: int) -> TxnRow:
    """Remove a transaction and return what it was, for undo."""
    row = get(conn, id)
    if row is None:
        raise LookupError(f"No transaction {id}")
    conn.execute("DELETE FROM transactions WHERE id = ?", (id,))
    return row


def years(conn: sqlite3.Connection) -> list[int]:
    """Years that have transactions, newest first."""
    rows = conn.execute(
        "SELECT DISTINCT substr(date, 1, 4) FROM transactions ORDER BY 1 DESC"
    )
    return [int(row[0]) for row in rows]
