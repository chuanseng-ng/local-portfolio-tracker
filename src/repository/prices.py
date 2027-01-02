"""Instrument prices and exchange rates. Writes are left for the caller to commit."""

from __future__ import annotations

import datetime as dt
import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal


def latest_feed_price(
    conn: sqlite3.Connection, instrument_id: int
) -> tuple[Decimal, dt.date] | None:
    row = conn.execute(
        "SELECT price, date FROM prices "
        "WHERE instrument_id = ? AND source = 'feed' "
        "ORDER BY date DESC LIMIT 1",
        (instrument_id,),
    ).fetchone()
    if row is None:
        return None
    return Decimal(row["price"]), dt.date.fromisoformat(row["date"])


def set_price(
    conn: sqlite3.Connection,
    instrument_id: int,
    date: dt.date,
    price: Decimal,
    source: Literal["feed", "manual"],
) -> None:
    """Record the price for a day, replacing any already there."""
    conn.execute(
        "INSERT INTO prices (instrument_id, date, price, source) "
        "VALUES (?, ?, ?, ?) ON CONFLICT (instrument_id, date) "
        "DO UPDATE SET price = excluded.price, source = excluded.source",
        (instrument_id, date.isoformat(), str(price), source),
    )


def set_feed_price(
    conn: sqlite3.Connection, instrument_id: int, date: dt.date, price: Decimal
) -> None:
    """Record what the feed says for a day; a manual price of that day stays."""
    conn.execute(
        "INSERT INTO prices (instrument_id, date, price, source) "
        "VALUES (?, ?, ?, 'feed') ON CONFLICT (instrument_id, date) "
        "DO UPDATE SET price = excluded.price WHERE prices.source = 'feed'",
        (instrument_id, date.isoformat(), str(price)),
    )


def delete_feed_prices_after(
    conn: sqlite3.Connection, instrument_id: int, date: dt.date
) -> None:
    conn.execute(
        "DELETE FROM prices WHERE instrument_id = ? AND source = 'feed' AND date > ?",
        (instrument_id, date.isoformat()),
    )


def delete_feed_prices(conn: sqlite3.Connection, instrument_id: int) -> None:
    """Remove everything the feed said of an instrument; manual prices stay."""
    conn.execute(
        "DELETE FROM prices WHERE instrument_id = ? AND source = 'feed'",
        (instrument_id,),
    )


def latest_rate(conn: sqlite3.Connection, pair: str) -> tuple[Decimal, dt.date] | None:
    """The newest rate for ``pair`` and the day it is from."""
    row = conn.execute(
        "SELECT rate, date FROM fx_rates WHERE pair = ? ORDER BY date DESC LIMIT 1",
        (pair,),
    ).fetchone()
    if row is None:
        return None
    return Decimal(row["rate"]), dt.date.fromisoformat(row["date"])


def rates(conn: sqlite3.Connection, pair: str) -> list[tuple[dt.date, Decimal]]:
    """Every rate on file for ``pair``, oldest first."""
    rows = conn.execute(
        "SELECT date, rate FROM fx_rates WHERE pair = ? ORDER BY date", (pair,)
    )
    return [(dt.date.fromisoformat(r["date"]), Decimal(r["rate"])) for r in rows]


def add_rate_if_missing(
    conn: sqlite3.Connection, pair: str, date: dt.date, rate: Decimal
) -> bool:
    """Store a rate for a day that has none; one already there is never changed."""
    cursor = conn.execute(
        "INSERT INTO fx_rates (pair, date, rate) VALUES (?, ?, ?) "
        "ON CONFLICT (pair, date) DO NOTHING",
        (pair, date.isoformat(), str(rate)),
    )
    return cursor.rowcount == 1


@dataclass(frozen=True)
class YearAsked:
    """What came of asking for the past rates of a pair and year."""

    asked_on: dt.date | None  # when last answered
    failed: int  # 0, or the turn of the unanswered request that came last


def years_asked(conn: sqlite3.Connection) -> dict[tuple[str, int], YearAsked]:
    rows = conn.execute("SELECT pair, year, asked_on, failed FROM fx_history_asked")
    return {
        (r["pair"], r["year"]): YearAsked(
            dt.date.fromisoformat(r["asked_on"]) if r["asked_on"] else None,
            r["failed"] or 0,
        )
        for r in rows
    }


def set_year_asked(
    conn: sqlite3.Connection, pair: str, year: int, date: dt.date
) -> None:
    """Record that the feed answered."""
    conn.execute(
        "INSERT INTO fx_history_asked (pair, year, asked_on) VALUES (?, ?, ?) "
        "ON CONFLICT (pair, year) DO UPDATE SET asked_on = excluded.asked_on, "
        "failed = NULL",
        (pair, year, date.isoformat()),
    )


def set_year_failed(conn: sqlite3.Connection, pair: str, year: int) -> None:
    """Record that a request went unanswered; an earlier answer is kept."""
    conn.execute(
        "INSERT INTO fx_history_asked (pair, year, failed) VALUES (?, ?, "
        "(SELECT COALESCE(MAX(failed), 0) + 1 FROM fx_history_asked)) "
        "ON CONFLICT (pair, year) DO UPDATE SET failed = excluded.failed",
        (pair, year),
    )


def set_rate(conn: sqlite3.Connection, pair: str, date: dt.date, rate: Decimal) -> None:
    conn.execute(
        "INSERT INTO fx_rates (pair, date, rate) VALUES (?, ?, ?) "
        "ON CONFLICT (pair, date) DO UPDATE SET rate = excluded.rate",
        (pair, date.isoformat(), str(rate)),
    )
