"""Instruments. Writes are left for the caller to commit."""

from __future__ import annotations

import datetime as dt
import sqlite3
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Instrument:
    id: int
    name: str
    market_code: str
    category: str
    sector: str | None
    ticker: str | None
    manual_price: Decimal | None
    manual_price_date: dt.date | None
    annual_dividend_per_unit: Decimal | None
    archived: bool


def _decimal(text: str | None) -> Decimal | None:
    return None if text is None else Decimal(text)


def _text(number: Decimal | None) -> str | None:
    return None if number is None else str(number)


def _instrument(row: sqlite3.Row) -> Instrument:
    return Instrument(
        id=row["id"],
        name=row["name"],
        market_code=row["market_code"],
        category=row["category"],
        sector=row["sector"],
        ticker=row["ticker"],
        manual_price=_decimal(row["manual_price"]),
        manual_price_date=(
            dt.date.fromisoformat(row["manual_price_date"])
            if row["manual_price_date"]
            else None
        ),
        annual_dividend_per_unit=_decimal(row["annual_dividend_per_unit"]),
        archived=bool(row["archived"]),
    )


def list_by_market(
    conn: sqlite3.Connection, market_code: str, include_archived: bool = False
) -> list[Instrument]:
    rows = conn.execute(
        "SELECT * FROM instruments "
        "WHERE market_code = ? AND (archived = 0 OR ?) "
        "ORDER BY name COLLATE NOCASE, id",
        (market_code, include_archived),
    )
    return [_instrument(row) for row in rows]


def get(conn: sqlite3.Connection, id: int) -> Instrument | None:
    row = conn.execute("SELECT * FROM instruments WHERE id = ?", (id,)).fetchone()
    return _instrument(row) if row else None


def find_by_name(
    conn: sqlite3.Connection, market_code: str, name: str
) -> Instrument | None:
    """The instrument of this name, ignoring case; an exact match comes first."""
    row = conn.execute(
        "SELECT * FROM instruments "
        "WHERE market_code = ? AND name = ? COLLATE NOCASE "
        "ORDER BY name = ? DESC, id LIMIT 1",
        (market_code, name, name),
    ).fetchone()
    return _instrument(row) if row else None


def create(
    conn: sqlite3.Connection,
    *,
    name: str,
    market_code: str,
    category: str,
    sector: str | None = None,
    ticker: str | None = None,
) -> int:
    cursor = conn.execute(
        "INSERT INTO instruments (name, market_code, category, sector, ticker) "
        "VALUES (?, ?, ?, ?, ?)",
        (name, market_code, category, sector, ticker),
    )
    assert cursor.lastrowid is not None  # noqa: S101 - always set by an INSERT
    return cursor.lastrowid


def delete_if_unused(conn: sqlite3.Connection, id: int) -> None:
    """Remove an instrument that has no transactions and no prices."""
    conn.execute(
        "DELETE FROM instruments WHERE id = ? "
        "AND NOT EXISTS (SELECT 1 FROM transactions WHERE instrument_id = ?) "
        "AND NOT EXISTS (SELECT 1 FROM prices WHERE instrument_id = ?)",
        (id, id, id),
    )


def update_details(
    conn: sqlite3.Connection,
    id: int,
    *,
    category: str,
    sector: str | None,
    ticker: str | None,
    manual_price: Decimal | None,
    annual_dividend_per_unit: Decimal | None,
    today: dt.date | None = None,
) -> None:
    """Save the edit form.

    A manual price is dated ``today`` (default: the current date) when it is
    new. Saving the same figure again keeps its date, so that changing some
    other detail does not pass an old price off as a current one.
    """
    old = get(conn, id)
    if old is None:
        raise LookupError(f"No instrument {id}")
    price_date = old.manual_price_date
    if manual_price != old.manual_price:
        price_date = None if manual_price is None else today or dt.date.today()
    conn.execute(
        "UPDATE instruments SET category = ?, sector = ?, ticker = ?, "
        "manual_price = ?, manual_price_date = ?, annual_dividend_per_unit = ? "
        "WHERE id = ?",
        (
            category,
            sector,
            ticker,
            _text(manual_price),
            None if price_date is None else price_date.isoformat(),
            _text(annual_dividend_per_unit),
            id,
        ),
    )


def search(
    conn: sqlite3.Connection,
    query: str,
    market_code: str | None = None,
    limit: int = 10,
) -> list[Instrument]:
    """Names containing ``query``, ignoring case. Archived ones are included."""
    rows = conn.execute(
        # instr(), so that "%" and "_" in the query are ordinary characters.
        "SELECT * FROM instruments "
        "WHERE (? = '' OR instr(lower(name), lower(?)) > 0) "
        "AND (? IS NULL OR market_code = ?) "
        "ORDER BY name COLLATE NOCASE, id LIMIT ?",
        (query, query, market_code, market_code, limit),
    )
    return [_instrument(row) for row in rows]
