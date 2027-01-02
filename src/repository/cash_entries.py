"""Cash ledger entries. Writes are left for the caller to commit.

Their order, here and everywhere, is by date and then by id.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal

from domain import cash
from domain.cash import CashEntry

_COLUMNS = (
    "date, flow, sub_flow, amount, related_asset, conversion_ratio, remarks, "
    "transaction_id, link_role"
)


def _decimal(text: str | None) -> Decimal | None:
    return None if text is None else Decimal(text)


def _entry(row: sqlite3.Row) -> CashEntry:
    return CashEntry(
        id=row["id"],
        date=date.fromisoformat(row["date"]),
        flow=row["flow"],
        sub_flow=row["sub_flow"],
        amount=Decimal(row["amount"]),
        related_asset=row["related_asset"],
        conversion_ratio=_decimal(row["conversion_ratio"]),
        remarks=row["remarks"],
        transaction_id=row["transaction_id"],
        link_role=row["link_role"],
    )


def _values(entry: CashEntry) -> tuple[str | int | None, ...]:
    ratio = entry.conversion_ratio
    return (
        entry.date.isoformat(),
        entry.flow,
        entry.sub_flow,
        str(entry.amount),
        entry.related_asset,
        None if ratio is None else str(ratio),
        entry.remarks,
        entry.transaction_id,
        entry.link_role,
    )


def add(conn: sqlite3.Connection, entry: CashEntry) -> int:
    """Add an entry and return its id.

    One that already has an id is being put back, and gets that id again; it
    must be free.
    """
    cursor = conn.execute(
        # A NULL id makes SQLite choose one. The columns are the fixed ones.
        f"INSERT INTO cash_entries (id, {_COLUMNS}) "  # noqa: S608
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (entry.id, *_values(entry)),
    )
    assert cursor.lastrowid is not None  # noqa: S101 - always set by an INSERT
    return cursor.lastrowid


def get(conn: sqlite3.Connection, id: int) -> CashEntry | None:
    row = conn.execute("SELECT * FROM cash_entries WHERE id = ?", (id,)).fetchone()
    return _entry(row) if row else None


def update(conn: sqlite3.Connection, entry: CashEntry) -> None:
    cursor = conn.execute(
        "UPDATE cash_entries SET date = ?, flow = ?, sub_flow = ?, amount = ?, "
        "related_asset = ?, conversion_ratio = ?, remarks = ?, transaction_id = ?, "
        "link_role = ? WHERE id = ?",
        (*_values(entry), entry.id),
    )
    if not cursor.rowcount:
        raise LookupError(f"No cash entry {entry.id}")


def delete(conn: sqlite3.Connection, id: int) -> None:
    conn.execute("DELETE FROM cash_entries WHERE id = ?", (id,))


def rename_asset(conn: sqlite3.Connection, instrument_id: int, name: str) -> None:
    """Name the instrument anew on the entries its trades wrote, and no others."""
    conn.execute(
        "UPDATE cash_entries SET related_asset = ? WHERE transaction_id IN "
        "(SELECT id FROM transactions WHERE instrument_id = ?)",
        (name, instrument_id),
    )


def page(conn: sqlite3.Connection, limit: int, offset: int) -> list[CashEntry]:
    """Newest first; a negative limit means no limit."""
    rows = conn.execute(
        "SELECT * FROM cash_entries ORDER BY date DESC, id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    )
    return [_entry(row) for row in rows]


def count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM cash_entries").fetchone()[0])


def _sum(rows: sqlite3.Cursor) -> Decimal:
    # In Python, as Decimal: SQLite's SUM would add these as floats.
    return cash.balance(_entry(row) for row in rows)


def balance(conn: sqlite3.Connection) -> Decimal:
    return _sum(conn.execute("SELECT * FROM cash_entries"))


def balance_before(conn: sqlite3.Connection, day: date, id: int) -> Decimal:
    """The total of the entries that come before the one of this date and id."""
    return _sum(
        conn.execute(
            "SELECT * FROM cash_entries WHERE (date, id) < (?, ?)",
            (day.isoformat(), id),
        )
    )


def for_transaction(conn: sqlite3.Connection, transaction_id: int) -> list[CashEntry]:
    rows = conn.execute(
        "SELECT * FROM cash_entries WHERE transaction_id = ? ORDER BY id",
        (transaction_id,),
    )
    return [_entry(row) for row in rows]


def replace_for_transaction(
    conn: sqlite3.Connection, transaction_id: int, entries: Sequence[CashEntry]
) -> None:
    """Make these the trade's entries.

    One that replaces an entry of the same role keeps its id, and so its place
    among that date's entries. New money added to a trade takes the trade
    entry's place, and that one moves after it.
    """
    ids = {e.link_role: e.id for e in for_transaction(conn, transaction_id)}
    new_money = any(e.link_role == "injection" for e in entries)
    if new_money and "injection" not in ids and "trade" in ids:
        ids["injection"] = ids.pop("trade")
    conn.execute("DELETE FROM cash_entries WHERE transaction_id = ?", (transaction_id,))
    # Those with an id first, so that a new one cannot be given one of theirs.
    made = [
        replace(e, id=ids.get(e.link_role), transaction_id=transaction_id)
        for e in entries
    ]
    for entry in sorted(made, key=lambda e: e.id is None):
        add(conn, entry)
