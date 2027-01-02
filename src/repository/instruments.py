"""Instruments. Writes are left for the caller to commit."""

from __future__ import annotations

import datetime as dt
import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from domain.pricing import FeedDividend
from repository import prices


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
    ticker_checked: bool  # the feed has answered for it, or the owner said so
    last_fetch_failed_on: dt.date | None  # None while the last fetch worked
    ticker_currency: str | None  # accepted for this ticker, if any has been
    unlisted: bool = False  # not on an exchange: no ticker, never fetched
    dividend_date: dt.date | None = None  # when the yearly dividend was typed
    feed_dividend: FeedDividend | None = None  # None until the feed has answered
    feed_dividend_checked: dt.date | None = None  # when it last did
    dividend_unit_unknown: bool = False  # pence or pounds: the feed did not say
    expired_on: dt.date | None = None  # the day it ran out at no value


def _decimal(text: str | None) -> Decimal | None:
    return None if text is None else Decimal(text)


def _text(number: Decimal | None) -> str | None:
    return None if number is None else str(number)


def _date(text: str | None) -> dt.date | None:
    return dt.date.fromisoformat(text) if text else None


def _feed_dividend(row: sqlite3.Row) -> FeedDividend | None:
    if row["feed_dividend_checked"] is None:
        return None
    return FeedDividend(
        _decimal(row["feed_dividend"]),
        _date(row["feed_dividend_date"]),
        row["feed_dividend_count"],
    )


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
        ticker_checked=bool(row["ticker_checked"]),
        last_fetch_failed_on=(
            dt.date.fromisoformat(row["last_fetch_failed_on"])
            if row["last_fetch_failed_on"]
            else None
        ),
        ticker_currency=row["ticker_currency"],
        unlisted=bool(row["unlisted"]),
        dividend_date=_date(row["dividend_date"]),
        feed_dividend=_feed_dividend(row),
        feed_dividend_checked=_date(row["feed_dividend_checked"]),
        dividend_unit_unknown=bool(row["feed_dividend_unit_unknown"]),
        expired_on=_date(row["expired_on"]),
    )


def list_for_feed(conn: sqlite3.Connection) -> list[Instrument]:
    """Those to fetch a price for: listed, not archived or expired, with a ticker.

    The one longest without a price comes first, so that a run that is cut short
    does not leave the same ones out each time: never priced, then the oldest
    latest feed price, then by name.
    """
    rows = conn.execute(
        "SELECT * FROM instruments "
        "WHERE archived = 0 AND unlisted = 0 AND expired_on IS NULL "
        "AND trim(ifnull(ticker, '')) <> '' "
        # NULL, for none, sorts first.
        "ORDER BY (SELECT max(date) FROM prices WHERE source = 'feed' "
        "AND instrument_id = instruments.id), name COLLATE NOCASE, id"
    )
    return [_instrument(row) for row in rows]


def markets_in_use(conn: sqlite3.Connection) -> set[str]:
    """The codes of the markets that have an instrument."""
    rows = conn.execute("SELECT DISTINCT market_code FROM instruments")
    return {row["market_code"] for row in rows}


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


def rename(conn: sqlite3.Connection, id: int, name: str) -> None:
    conn.execute("UPDATE instruments SET name = ? WHERE id = ?", (name, id))


def set_expired(conn: sqlite3.Connection, id: int, day: dt.date | None) -> None:
    """Record the day it ran out, or that it has not."""
    conn.execute(
        "UPDATE instruments SET expired_on = ? WHERE id = ?",
        (None if day is None else day.isoformat(), id),
    )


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
    today: dt.date,
    unlisted: bool = False,
    dividend_typed: bool = True,
    use_own_dividend: bool = False,
) -> None:
    """Save the edit form.

    An unlisted instrument keeps no ticker, feed price or feed dividend.

    A manual price or yearly dividend is dated ``today`` when it is new. Saving
    the same figure again keeps its date, so that changing some other detail
    does not pass an old figure off as a current one; ``use_own_dividend``, the
    owner choosing it over the feed's, dates it all the same. A dividend that was
    not typed just now, as one from a spreadsheet, is given no date. A different
    ticker has not been checked, nor has it failed; and what the feed said of
    the old one, which is not true of the new one, is removed.
    """
    old = get(conn, id)
    if old is None:
        raise LookupError(f"No instrument {id}")
    price_date = old.manual_price_date
    if unlisted:
        ticker = None
        prices.delete_feed_prices(conn, id)
    if manual_price != old.manual_price:
        price_date = None if manual_price is None else today
    dividend_date = old.dividend_date
    if annual_dividend_per_unit != old.annual_dividend_per_unit:
        dated = dividend_typed and annual_dividend_per_unit is not None
        dividend_date = today if dated else None
    if use_own_dividend and annual_dividend_per_unit is not None:
        dividend_date = today
    if unlisted or ticker != old.ticker:
        conn.execute(
            "UPDATE instruments SET ticker_checked = 0, last_fetch_failed_on = NULL, "
            "ticker_currency = NULL, feed_dividend = NULL, "
            "feed_dividend_date = NULL, feed_dividend_count = NULL, "
            "feed_dividend_checked = NULL, feed_dividend_unit_unknown = 0 "
            "WHERE id = ?",
            (id,),
        )
        # Only a ticker can have brought prices that belong to another.
        if ticker != old.ticker and old.ticker:
            prices.delete_feed_prices(conn, id)
    conn.execute(
        "UPDATE instruments SET category = ?, sector = ?, ticker = ?, "
        "manual_price = ?, manual_price_date = ?, annual_dividend_per_unit = ?, "
        "unlisted = ?, dividend_date = ? WHERE id = ?",
        (
            category,
            sector,
            ticker,
            _text(manual_price),
            None if price_date is None else price_date.isoformat(),
            _text(annual_dividend_per_unit),
            unlisted,
            None if dividend_date is None else dividend_date.isoformat(),
            id,
        ),
    )


def set_feed_dividend(
    conn: sqlite3.Connection,
    id: int,
    ticker: str,
    found: FeedDividend,
    checked: dt.date,
) -> None:
    """Keep what the feed said; nothing if the instrument's ticker has changed, or
    it has expired."""
    conn.execute(
        "UPDATE instruments SET feed_dividend = ?, feed_dividend_date = ?, "
        "feed_dividend_count = ?, feed_dividend_checked = ?, "
        "feed_dividend_unit_unknown = 0 "
        "WHERE id = ? AND ticker = ? AND expired_on IS NULL",
        (
            _text(found.per_unit),
            None if found.date is None else found.date.isoformat(),
            found.count,
            checked.isoformat(),
            id,
            ticker,
        ),
    )


def set_dividend_unit_unknown(conn: sqlite3.Connection, id: int, ticker: str) -> None:
    """Note that the feed did not say pence or pounds; any figure stays."""
    conn.execute(
        "UPDATE instruments SET feed_dividend_unit_unknown = 1 "
        "WHERE id = ? AND ticker = ? AND expired_on IS NULL",
        (id, ticker),
    )


def search(
    conn: sqlite3.Connection,
    query: str,
    market_code: str | None = None,
    limit: int = 10,
    *,
    offered_only: bool = False,
) -> list[Instrument]:
    """Names containing ``query``, ignoring case. Archived ones are included,
    and those of hidden markets unless ``offered_only``."""
    rows = conn.execute(
        # instr(), so that "%" and "_" in the query are ordinary characters.
        "SELECT * FROM instruments "
        "WHERE (? = '' OR instr(lower(name), lower(?)) > 0) "
        "AND (? IS NULL OR market_code = ?) "
        "AND (NOT ? OR market_code NOT IN "
        "(SELECT code FROM markets WHERE hidden)) "
        "ORDER BY name COLLATE NOCASE, id LIMIT ?",
        (query, query, market_code, market_code, offered_only, limit),
    )
    return [_instrument(row) for row in rows]
