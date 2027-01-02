"""Turning a price in one currency into another, by way of the Singapore dollar."""

from __future__ import annotations

import datetime as dt
import sqlite3
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

from repository import prices

BASE_CURRENCY = "SGD"
# A stored rate older than this converts nothing.
RATE_MAX_AGE = dt.timedelta(days=7)
_PLACES = Decimal("0.00000001")


def rate_pair(currency: str) -> str:
    return f"{currency}-{BASE_CURRENCY}"


@dataclass(frozen=True)
class DayRate:
    """The rate something of one day is converted at."""

    rate: Decimal
    day: dt.date | None  # the day the rate is from; None for the base currency
    of_the_day: bool  # False: there was none, and the latest rate stood in


class RateBook:
    """The rates on file, to convert what happened on a day."""

    def __init__(self, rates: Mapping[str, Sequence[tuple[dt.date, Decimal]]]) -> None:
        """``rates`` are by currency, each oldest first."""
        self._rates = {
            currency: ([day for day, _ in found], [rate for _, rate in found])
            for currency, found in rates.items()
            if found
        }

    def on(self, currency: str, day: dt.date) -> DayRate | None:
        """The rate dated ``day``, or the newest in the week before it; else the
        latest on file, marked so. None for a currency with no rate at all."""
        if currency == BASE_CURRENCY:
            return DayRate(Decimal(1), None, True)
        if currency not in self._rates:
            return None
        days, rates = self._rates[currency]
        at = bisect_right(days, day) - 1
        if at >= 0 and day - days[at] <= RATE_MAX_AGE:
            return DayRate(rates[at], days[at], True)
        return DayRate(rates[-1], days[-1], False)


def rate_book(conn: sqlite3.Connection, currencies: Iterable[str]) -> RateBook:
    return RateBook(
        {
            currency: prices.rates(conn, rate_pair(currency))
            for currency in set(currencies) - {BASE_CURRENCY}
        }
    )


def rate_to_sgd(
    conn: sqlite3.Connection, currency: str, today: dt.date
) -> Decimal | None:
    """The latest rate, if there is one recent enough to convert with."""
    if currency == BASE_CURRENCY:
        return Decimal(1)
    found = prices.latest_rate(conn, rate_pair(currency))
    if found is None or today - found[1] > RATE_MAX_AGE:
        return None
    return found[0]


def convert(
    conn: sqlite3.Connection,
    price: Decimal,
    source: str,
    target: str,
    today: dt.date,
) -> Decimal | None:
    """``price`` in ``target``, to eight places; None when it cannot be said."""
    from_rate = rate_to_sgd(conn, source, today)
    to_rate = rate_to_sgd(conn, target, today)
    if from_rate is None or to_rate is None:
        return None
    with localcontext(prec=60):
        found = (price * from_rate / to_rate).quantize(_PLACES, ROUND_HALF_UP)
    # Nought is not a price.
    return found or None


def missing_rate(
    conn: sqlite3.Connection, source: str, target: str, today: dt.date
) -> str | None:
    """The first of the two currencies that has no rate to convert with."""
    return next(
        (c for c in (source, target) if rate_to_sgd(conn, c, today) is None), None
    )
