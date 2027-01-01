"""Turning a price in one currency into another, by way of the Singapore dollar."""

from __future__ import annotations

import datetime as dt
import sqlite3
from decimal import ROUND_HALF_UP, Decimal, localcontext

from repository import prices

BASE_CURRENCY = "SGD"
# A stored rate older than this converts nothing.
RATE_MAX_AGE = dt.timedelta(days=7)
_PLACES = Decimal("0.00000001")


def rate_pair(currency: str) -> str:
    return f"{currency}-{BASE_CURRENCY}"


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
