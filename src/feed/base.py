"""What the app asks of a price feed, whoever provides it."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class Payment:
    """One dividend the feed knows of."""

    date: dt.date  # where the exchange is
    amount: Decimal  # per unit
    currency: str | None = None  # None for the quote's


@dataclass(frozen=True)
class Quote:
    symbol: str
    name: str
    currency: str  # ISO code, upper case; pence already converted to pounds
    price: Decimal
    date: dt.date  # of the price, where the exchange is
    # Those of the last year or more, oldest first; None when not known.
    dividends: tuple[Payment, ...] | None = None
    # Not known because the quote is in pence and a payment names no currency.
    dividends_unit_unknown: bool = False


@dataclass(frozen=True)
class DayClose:
    """The last price of one day."""

    date: dt.date
    price: Decimal


class UnknownSymbol(Exception):
    """The feed has nothing under this symbol."""


class FeedUnavailable(Exception):
    """The feed gave no usable answer; the message says briefly why."""


class BadQuote(FeedUnavailable):
    """The feed answered, but not with a price to believe for this symbol."""


class Feed(Protocol):
    def quote(self, symbol: str) -> Quote:
        """The latest price; raises ``UnknownSymbol`` or ``FeedUnavailable``."""
        ...

    def closes(
        self, symbol: str, currency: str, start: dt.date, end: dt.date
    ) -> tuple[DayClose, ...]:
        """Each day's last price from ``start`` to ``end``, both included, oldest
        first; raises as ``quote`` does, ``BadQuote`` for an answer not in
        ``currency`` or not understood."""
        ...


def fx_symbol(pair: str) -> str:
    """The symbol of an exchange rate: "USD-SGD" is "USDSGD=X"."""
    return pair.replace("-", "") + "=X"
