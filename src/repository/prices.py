"""Instrument prices and exchange rates. Writes are left for the caller to commit."""

from __future__ import annotations

import datetime as dt
import sqlite3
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


def set_rate(conn: sqlite3.Connection, pair: str, date: dt.date, rate: Decimal) -> None:
    conn.execute(
        "INSERT INTO fx_rates (pair, date, rate) VALUES (?, ?, ?) "
        "ON CONFLICT (pair, date) DO UPDATE SET rate = excluded.rate",
        (pair, date.isoformat(), str(rate)),
    )
