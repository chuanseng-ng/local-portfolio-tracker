"""A feed that answers from a dictionary, for tests and demo mode."""

from __future__ import annotations

from collections.abc import Mapping

from feed.base import FeedUnavailable, Quote, UnknownSymbol


class FakeFeed:
    def __init__(self, quotes: Mapping[str, Quote], unavailable: bool = False) -> None:
        self.quotes = dict(quotes)
        self.unavailable = unavailable
        self.calls: list[str] = []  # the symbols asked about, in order

    def quote(self, symbol: str) -> Quote:
        self.calls.append(symbol)
        if self.unavailable:
            raise FeedUnavailable("switched off for the test")
        if symbol not in self.quotes:
            raise UnknownSymbol(symbol)
        return self.quotes[symbol]
