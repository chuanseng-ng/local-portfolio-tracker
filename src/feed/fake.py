"""A feed that answers from a dictionary, for tests and demo mode."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from decimal import Decimal

from feed.base import DayClose, FeedUnavailable, Quote, UnknownSymbol


class FakeFeed:
    def __init__(
        self,
        quotes: Mapping[str, Quote],
        unavailable: bool = False,
        closes: Mapping[str, Mapping[dt.date, Decimal]] | None = None,
    ) -> None:
        self.quotes = dict(quotes)
        self.unavailable = unavailable
        self.past = {s: dict(days) for s, days in (closes or {}).items()}
        self.calls: list[str] = []  # the symbols asked about, in order
        # Past prices asked for: (symbol, start, end).
        self.closes_calls: list[tuple[str, dt.date, dt.date]] = []

    def quote(self, symbol: str) -> Quote:
        self.calls.append(symbol)
        if self.unavailable:
            raise FeedUnavailable("switched off for the test")
        if symbol not in self.quotes:
            raise UnknownSymbol(symbol)
        return self.quotes[symbol]

    def closes(
        self, symbol: str, currency: str, start: dt.date, end: dt.date
    ) -> tuple[DayClose, ...]:
        self.closes_calls.append((symbol, start, end))
        if self.unavailable:
            raise FeedUnavailable("switched off for the test")
        if symbol not in self.past:
            raise UnknownSymbol(symbol)
        return tuple(
            DayClose(day, price)
            for day, price in sorted(self.past[symbol].items())
            if start <= day <= end
        )
