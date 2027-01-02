"""Fetching the exchange rates of past days that a sale or a dividend needs.

A year of one currency is asked for at a time. A rate already on file is never
changed, and a year the feed has answered about is left alone for a while.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Protocol

from domain.conversion import BASE_CURRENCY, rate_book, rate_pair
from feed.base import DayClose, fx_symbol
from repository import prices, transactions

# A year asked about less than this long ago is not asked about again.
_ASK_AGAIN_AFTER = dt.timedelta(days=7)


class Asker(Protocol):
    def closes(
        self, symbol: str, currency: str, start: dt.date, end: dt.date
    ) -> tuple[DayClose, ...] | None:
        """None when there was no answer, or none was asked for."""
        ...


def wanted(conn: sqlite3.Connection, today: dt.date) -> list[tuple[str, int]]:
    """The (currency, year) still to ask about, newest first: those with a sale
    or a dividend that no rate on file serves."""
    dated = transactions.foreign_income_dates(conn, BASE_CURRENCY)
    book = rate_book(conn, dated)
    asked = prices.years_asked(conn)
    found = set()
    for currency, days in dated.items():
        for day in days:
            rate = book.on(currency, day)
            if day <= today and (rate is None or not rate.of_the_day):
                found.add((currency, day.year))

    def due(currency: str, year: int) -> bool:
        when = asked.get((rate_pair(currency), year))
        return when is None or not dt.timedelta() <= today - when < _ASK_AGAIN_AFTER

    return sorted((each for each in found if due(*each)), key=lambda e: (-e[1], e[0]))


def fill(conn: sqlite3.Connection, asker: Asker, today: dt.date) -> int:
    """Ask for what is wanted and store it, a year at a time, each committed.
    Returns the number of rates stored."""
    stored = 0
    yesterday = today - dt.timedelta(days=1)
    for currency, year in wanted(conn, today):
        pair = rate_pair(currency)
        # From the week before, which the first days of January are served by.
        start = dt.date(year - 1, 12, 25)
        end = min(dt.date(year, 12, 31), yesterday)
        if start > end:
            continue
        closes = asker.closes(fx_symbol(pair), BASE_CURRENCY, start, end)
        if closes is None:
            continue
        for close in closes:
            stored += prices.add_rate_if_missing(conn, pair, close.date, close.price)
        prices.set_year_asked(conn, pair, year, today)
        conn.commit()
    return stored
