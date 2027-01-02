"""Fetching the exchange rates of past days that a sale or a dividend needs.

A year of one currency is asked for at a time, while it has a sale or a dividend
whose own day has no rate, until the feed has answered about that day: so a
figure moves when its year's rates arrive and not again. A day still without a
rate in the week before it is asked about again after a while. A rate already on
file is never changed.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from collections.abc import Iterable
from typing import Protocol

from domain.conversion import BASE_CURRENCY, rate_book, rate_pair
from feed.base import DayClose, fx_symbol
from repository import prices, transactions

# How long before the feed is asked again about days it had no rate for.
_ASK_AGAIN_AFTER = dt.timedelta(days=7)


class Asker(Protocol):
    def asks_past(self) -> bool:
        """Whether any more past rates will be asked for in this run."""
        ...

    def closes(
        self, symbol: str, currency: str, start: dt.date, end: dt.date
    ) -> tuple[DayClose, ...] | None:
        """None when there was no answer."""
        ...


def _due(conn: sqlite3.Connection, today: dt.date) -> dict[tuple[str, int], bool]:
    """The (currency, year) to ask about; True where that is for a day that no
    rate on file serves."""
    dated = transactions.foreign_income_dates(conn, BASE_CURRENCY)
    book = rate_book(conn, dated)
    asked = prices.years_asked(conn)
    found: dict[tuple[str, int], bool] = {}
    for currency, days in dated.items():
        for day in days:
            rate = book.on(currency, day)
            if day > today or (rate is not None and rate.day == day):
                continue
            missing = rate is None or not rate.of_the_day
            record = asked.get((rate_pair(currency), day.year))
            answered = record.asked_on if record else None
            stale = answered is not None and not (
                dt.timedelta() <= today - answered < _ASK_AGAIN_AFTER
            )
            # Never answered, or the answer did not reach this day, or it had
            # nothing for it a while ago.
            if answered is None or answered <= day < today or (missing and stale):
                key = (currency, day.year)
                found[key] = found.get(key, False) or missing
    return found


def wanted(conn: sqlite3.Connection, today: dt.date) -> list[tuple[str, int]]:
    """The (currency, year) to ask about, in order: newest first, then those
    that went unanswered, the one left longest first."""
    asked = prices.years_asked(conn)

    def turn(key: tuple[str, int]) -> tuple[int, int, str]:
        currency, year = key
        record = asked.get((rate_pair(currency), year))
        return (record.failed if record else 0, -year, currency)

    return sorted(_due(conn, today), key=turn)


def looking(
    conn: sqlite3.Connection, today: dt.date, currencies: Iterable[str]
) -> bool:
    """Whether a refresh would ask for a missing rate of one of ``currencies``."""
    among = set(currencies)
    return any(
        missing and currency in among
        for (currency, _), missing in _due(conn, today).items()
    )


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
        if not asker.asks_past():
            break
        closes = asker.closes(fx_symbol(pair), BASE_CURRENCY, start, end)
        if closes is None:
            prices.set_year_failed(conn, pair, year)
        else:
            for close in closes:
                stored += prices.add_rate_if_missing(
                    conn, pair, close.date, close.price
                )
            prices.set_year_asked(conn, pair, year, today)
        conn.commit()
    return stored
