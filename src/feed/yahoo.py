"""Yahoo Finance's chart endpoint. It is unofficial and may change or stop.

Nothing is sent but the symbol and a generic user agent. Whatever comes back
is distrusted: anything unexpected is ``FeedUnavailable``.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Callable
from decimal import Decimal
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote as url_quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from feed.base import FeedUnavailable, Quote, UnknownSymbol

_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range=5d&interval=1d"
_USER_AGENT = "Mozilla/5.0"
_SYMBOL = re.compile(r"[A-Za-z0-9.=^-]{1,20}")
_CURRENCY = re.compile(r"[A-Z]{3}")
# London quotes many shares in pence, a hundredth of a pound.
_PENCE = ("GBp", "GBX")
# Five days of one symbol is a few kilobytes.
_MAX_BYTES = 1_000_000
# A price outside these powers of ten is a fault, not a price.
_EXPONENTS = range(-12, 13)


class YahooFeed:
    def __init__(
        self, opener: Callable[..., Any] = urlopen, timeout: float = 10
    ) -> None:
        self._opener = opener
        self._timeout = timeout

    def quote(self, symbol: str) -> Quote:
        if not _SYMBOL.fullmatch(symbol):
            raise UnknownSymbol(symbol)
        return _parse(symbol, self._fetch(symbol))

    def _fetch(self, symbol: str) -> bytes:
        url = _URL.format(url_quote(symbol, safe=""))
        request = Request(url, headers={"User-Agent": _USER_AGENT})  # noqa: S310
        try:
            with self._opener(request, timeout=self._timeout) as response:
                body: bytes = response.read(_MAX_BYTES)
        except HTTPError as error:
            error.close()
            if error.code == 404:
                raise UnknownSymbol(symbol) from error
            raise FeedUnavailable(f"HTTP {error.code}") from error
        # URLError and TimeoutError are kinds of OSError.
        except (OSError, HTTPException) as error:
            raise FeedUnavailable(type(error).__name__) from error
        return body


def _parse(symbol: str, body: bytes) -> Quote:
    try:
        # parse_constant: "NaN" and "Infinity" must not arrive as floats.
        answer = json.loads(body, parse_float=Decimal, parse_constant=Decimal)
        chart = answer["chart"]
        error = chart.get("error")
        if error is not None:
            if not isinstance(error, dict):
                raise FeedUnavailable("unexpected answer")
            raise UnknownSymbol(symbol)
        result = chart["result"]
        if result is None or result == []:
            raise UnknownSymbol(symbol)
        return _quote(symbol, result[0]["meta"])
    # Not JSON, not this shape, or a number or time zone beyond reason.
    except (
        ArithmeticError,
        AttributeError,
        LookupError,
        OSError,
        RecursionError,
        TypeError,
        ValueError,
    ) as error:
        raise FeedUnavailable("unexpected answer") from error


def _quote(symbol: str, meta: dict[str, Any]) -> Quote:
    price = _price(meta.get("regularMarketPrice"))
    currency = meta.get("currency")
    if currency in _PENCE:
        currency, price = "GBP", price / 100
    if not isinstance(currency, str) or not _CURRENCY.fullmatch(currency):
        raise FeedUnavailable("unknown currency")
    at = meta.get("regularMarketTime")
    if not isinstance(at, int) or isinstance(at, bool):
        raise FeedUnavailable("no time")
    zone = ZoneInfo(meta["exchangeTimezoneName"])
    date = dt.datetime.fromtimestamp(at, zone).date()
    names = (meta.get("longName"), meta.get("shortName"))
    name = next((n.strip() for n in names if isinstance(n, str) and n.strip()), symbol)
    return Quote(symbol, name, currency, price, date)


def _price(found: object) -> Decimal:
    if isinstance(found, bool) or not isinstance(found, int | Decimal):
        raise FeedUnavailable("no price")
    price = Decimal(found)
    if not price.is_finite() or price <= 0 or price.adjusted() not in _EXPONENTS:
        raise FeedUnavailable("no price")
    return price
