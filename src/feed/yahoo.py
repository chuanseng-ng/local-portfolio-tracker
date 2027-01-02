"""Yahoo Finance's chart endpoint. It is unofficial and may change or stop.

Nothing is sent but the symbol and a generic user agent, and no redirect is
followed, so this is the only host ever asked. Whatever comes back is
distrusted: anything unexpected is ``FeedUnavailable``.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import queue
import re
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal
from http.client import HTTPException
from statistics import median
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote as url_quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from feed.base import (
    BadQuote,
    DayClose,
    FeedUnavailable,
    Payment,
    Quote,
    UnknownSymbol,
)

log = logging.getLogger(__name__)

_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
# Two years, so that the dividends of the last twelve months are all there.
_URL = _CHART + "?range=2y&interval=1d&events=div"
# The price alone, for when the request above is refused.
_PRICE_URL = _CHART + "?range=5d&interval=1d"
# Each day between two moments, given as Unix seconds.
_PAST_URL = _CHART + "?period1={}&period2={}&interval=1d"
# The feed's past closes carry float noise beyond this.
_CLOSE_PLACES = Decimal("0.000001")
# Statuses that a second request would only meet again.
_NOT_FOUND = 404
_TIMED_OUT = 408
_TOO_MANY = 429
_SERVER_FAULT = 500  # this and above
# A past close this many times the median, or that fraction of it, is a fault.
_FAR = 3
# No number of a real answer is as long as this.
_MAX_NUMBER = 100
_USER_AGENT = "Mozilla/5.0"
_SYMBOL = re.compile(r"[A-Za-z0-9.=^-]{1,20}")
_CURRENCY = re.compile(r"[A-Z]{3}")
# London quotes many shares in pence, a hundredth of a pound.
_PENCE = ("GBp", "GBX")
_PENCE_PER_POUND = 100
# Two years of days of one symbol is some tens of kilobytes.
_MAX_BYTES = 1_000_000
_CHUNK_BYTES = 65_536
# A price outside these powers of ten, or with more digits, is a fault.
_EXPONENTS = range(-10, 13)
_MAX_DIGITS = 20
# As long as an instrument's name may be.
_MAX_NAME = 200
# How far from today a quote may be dated. A day ahead allows for exchanges east
# of the owner; a month back is longer than any market stays shut.
_AHEAD = dt.timedelta(days=1)
_BEHIND = dt.timedelta(days=30)


class _Refused(FeedUnavailable):
    """An answer came, and a plainer request might get a better one."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status  # of the HTTP answer, when that is what refused


class _UnitUnknown(Exception):
    """A pence quote's payment that names no currency."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None  # the redirect is then raised as an HTTPError


def _utc_today() -> dt.date:
    return dt.datetime.now(dt.UTC).date()


def usable_symbol(symbol: str) -> bool:
    """Whether the symbol could be one at all; "." and ".." never are."""
    return bool(_SYMBOL.fullmatch(symbol)) and any(c.isalnum() for c in symbol)


class YahooFeed:
    def __init__(
        self,
        opener: Callable[..., Any] | None = None,
        timeout: float = 10,
        today: Callable[[], dt.date] | None = None,
    ) -> None:
        self._opener = opener or build_opener(_NoRedirect()).open
        self._timeout = timeout  # for the whole of one request
        self._today = today

    def quote(self, symbol: str) -> Quote:
        if not usable_symbol(symbol):
            raise UnknownSymbol(symbol)
        quote = self._ask(symbol)
        today = self._today() if self._today else _utc_today()
        if not -_BEHIND <= quote.date - today <= _AHEAD:
            raise BadQuote(f"dated {quote.date.isoformat()}")
        return quote

    def closes(
        self, symbol: str, currency: str, start: dt.date, end: dt.date
    ) -> tuple[DayClose, ...]:
        """A day to spare at each end, as the feed dates a day where the rate is
        kept, not in UTC."""
        if not usable_symbol(symbol):
            raise UnknownSymbol(symbol)
        day = dt.timedelta(days=1)
        address = _PAST_URL.format(
            "{}", _seconds_at(start - day), _seconds_at(end + 2 * day)
        )
        try:
            body = self._fetch(symbol, address)
        except _Refused as error:
            # "Not for this request" is all there is to hear; a fault of the
            # feed's own, or a request it timed out, may pass.
            status = error.status
            if status and status < _SERVER_FAULT and status != _TIMED_OUT:
                raise BadQuote(str(error)) from error
            raise
        found = _without_outliers(symbol, _parse_closes(symbol, currency, body))
        return tuple(
            DayClose(date, found[date])
            for date in sorted(found)
            if start <= date <= end
        )

    def _ask(self, symbol: str) -> Quote:
        """The quote with its dividends, or without them if only that is had.

        A refused or unreadable answer is asked for once more as the price
        alone. Not one that never came, nor one that limits or does not know the
        symbol: asking again would not help.
        """
        try:
            return _parse(symbol, self._fetch(symbol, _URL))
        except _Refused:
            quote = _parse(symbol, self._fetch(symbol, _PRICE_URL))
            # Its silence about dividends does not say that none were paid.
            return replace(quote, dividends=None, dividends_unit_unknown=False)

    def _fetch(self, symbol: str, address: str) -> bytes:
        url = address.format(url_quote(symbol, safe=""))
        request = Request(url, headers={"User-Agent": _USER_AGENT})  # noqa: S310
        try:
            return self._within_time(request)
        except HTTPError as error:
            error.close()
            if error.code == _NOT_FOUND:
                raise UnknownSymbol(symbol) from error
            message = f"HTTP {error.code}"
            if error.code >= 400 and error.code != _TOO_MANY:
                raise _Refused(message, error.code) from error
            raise FeedUnavailable(message) from error
        # URLError and TimeoutError are kinds of OSError.
        except (OSError, HTTPException) as error:
            raise FeedUnavailable(type(error).__name__) from error

    def _within_time(self, request: Request) -> bytes:
        """The answer, or ``TimeoutError`` if all of it is not here in time.

        A socket's timeout bounds each read only, and one that trickles would
        pass it for ever; so the request is made on a thread of its own.
        """
        end = time.monotonic() + self._timeout
        outcome: queue.Queue[bytes | BaseException] = queue.Queue(1)

        def work() -> None:
            try:
                outcome.put(self._read(request, end))
            except BaseException as error:  # handed to the caller, below
                outcome.put(error)

        threading.Thread(target=work, daemon=True).start()
        try:
            found = outcome.get(timeout=self._timeout)
        except queue.Empty:
            raise TimeoutError("no answer in time") from None
        if isinstance(found, BaseException):
            raise found
        return found

    def _read(self, request: Request, end: float) -> bytes:
        body = bytearray()
        with self._opener(request, timeout=self._timeout) as response:
            while len(body) < _MAX_BYTES:
                if time.monotonic() > end:
                    raise TimeoutError("no answer in time")
                # read1 returns what has arrived, without waiting for the rest.
                chunk = response.read1(min(_CHUNK_BYTES, _MAX_BYTES - len(body)))
                if not chunk:
                    break
                body += chunk
        return bytes(body)


def _integer(text: str) -> int | None:
    return int(text) if len(text) <= _MAX_NUMBER else None


def _decimal(text: str) -> Decimal | None:
    try:
        return Decimal(text) if len(text) <= _MAX_NUMBER else None
    except ArithmeticError:  # an exponent beyond what can be held
        return None


def _seconds_at(day: dt.date) -> int:
    """The Unix time at which ``day`` begins in UTC."""
    return int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.UTC).timestamp())


# Not JSON, not this shape, or a number or time zone beyond reason.
_UNREADABLE = (
    ArithmeticError,
    AttributeError,
    LookupError,
    OSError,
    RecursionError,
    TypeError,
    ValueError,
)


def _result(symbol: str, body: bytes) -> Any:
    """The answer's one result; an error the feed reports is raised."""
    # A number beyond reason becomes None, so that it spoils only what it is
    # part of. parse_constant: "NaN" and "Infinity" must not be floats.
    answer = json.loads(
        body, parse_int=_integer, parse_float=_decimal, parse_constant=Decimal
    )
    chart = answer["chart"]
    error = chart.get("error")
    if error is not None:
        # Only "Not Found" says anything about the symbol: being limited or
        # refused comes back this way too.
        code = str(error.get("code")).lower()
        if code == "not found":
            raise UnknownSymbol(symbol)
        kind = FeedUnavailable if code == "too many requests" else _Refused
        raise kind("the feed reported an error")
    return chart["result"][0]


def _parse(symbol: str, body: bytes) -> Quote:
    try:
        result = _result(symbol, body)
        return _quote(symbol, result["meta"], result.get("events"))
    except _UNREADABLE as error:
        raise _Refused("unexpected answer") from error


def _parse_closes(symbol: str, currency: str, body: bytes) -> dict[dt.date, Decimal]:
    """Each day's last close. An answer that cannot be read is still an answer,
    so ``BadQuote``: the same would only come again."""
    try:
        result = _result(symbol, body)
        meta = result["meta"]
        if meta["currency"] != currency:
            raise BadQuote("another currency")
        zone = ZoneInfo(meta["exchangeTimezoneName"])
        # A range with no day in it has neither list.
        times = result.get("timestamp")
        if times is None:
            return {}
        closes = result["indicators"]["quote"][0]["close"]
        found = {}
        for at, close in sorted(zip(times, closes, strict=True), key=lambda p: p[0]):
            if isinstance(at, bool) or not isinstance(at, int):
                raise BadQuote("unexpected answer")
            date = dt.datetime.fromtimestamp(at, zone).date()
            if price := _close(close):
                found[date] = price
        return found
    except _Refused as error:
        raise BadQuote(str(error)) from error
    except _UNREADABLE as error:
        raise BadQuote("unexpected answer") from error


def _without_outliers(
    symbol: str, closes: dict[dt.date, Decimal]
) -> dict[dt.date, Decimal]:
    """Those within a factor of the answer's median. A rate kept is never
    replaced, so one that cannot be right must not get in."""
    if not closes:
        return closes
    middle = median(closes.values())
    kept = {
        day: price
        for day, price in closes.items()
        if middle <= price * _FAR and price <= middle * _FAR
    }
    if len(kept) < len(closes):
        log.warning(
            "%s: left out %d past close(s) far from the rest",
            symbol,
            len(closes) - len(kept),
        )
    return kept


def _close(found: object) -> Decimal | None:
    """The close to six places; None where it is no price."""
    if isinstance(found, bool) or not isinstance(found, int | Decimal):
        return None
    price = Decimal(found)
    if not price.is_finite() or price <= 0 or price.adjusted() not in _EXPONENTS:
        return None
    return price.quantize(_CLOSE_PLACES, ROUND_HALF_UP) or None


def _quote(symbol: str, meta: dict[str, Any], events: object) -> Quote:
    price = _price(meta.get("regularMarketPrice"))
    currency = meta.get("currency")
    pence = currency in _PENCE
    if pence:
        currency = "GBP"
        price = price / _PENCE_PER_POUND
    if not isinstance(currency, str) or not _CURRENCY.fullmatch(currency):
        raise FeedUnavailable("unknown currency")
    at = meta.get("regularMarketTime")
    if not isinstance(at, int) or isinstance(at, bool):
        raise FeedUnavailable("no time")
    zone = ZoneInfo(meta["exchangeTimezoneName"])
    date = dt.datetime.fromtimestamp(at, zone).date()
    names = (meta.get("longName"), meta.get("shortName"))
    cleaned = (_clean_name(n) for n in names if isinstance(n, str))
    name = next((n for n in cleaned if n), symbol)
    try:
        dividends = _dividends(events, zone, currency, pence)
    except _UnitUnknown:
        return Quote(symbol, name, currency, price, date, None, True)
    return Quote(symbol, name, currency, price, date, dividends)


def _dividends(
    events: object, zone: ZoneInfo, quoted: str, pence: bool
) -> tuple[Payment, ...] | None:
    """The payments listed, oldest first; none where the answer lists none.

    None when what is there cannot be read: the price is still good, and a sum
    of the entries that can be read would be too low. ``_UnitUnknown`` when the
    quote is in ``pence`` and a payment does not say what it is in.
    """
    if events is None:
        return ()
    try:
        if not isinstance(events, dict):
            return None
        found = []
        for entry in events.get("dividends", {}).values():
            amount, at = entry["amount"], entry["date"]
            if isinstance(amount, bool) or not isinstance(amount, int | Decimal):
                return None
            amount = Decimal(amount)
            if not amount.is_finite() or amount < 0 or not _within_reason(amount):
                return None
            if isinstance(at, bool) or not isinstance(at, int):
                return None
            if not amount:
                continue
            currency = entry.get("currency")
            if currency is None:
                if pence:
                    raise _UnitUnknown
                currency = quoted
            elif currency in _PENCE:
                currency, amount = "GBP", amount / _PENCE_PER_POUND
            elif not isinstance(currency, str) or not _CURRENCY.fullmatch(currency):
                return None
            date = dt.datetime.fromtimestamp(at, zone).date()
            other = None if currency == quoted else currency
            found.append(Payment(date, amount, other))
    # Not this shape, or a time beyond reason.
    except (
        ArithmeticError,
        AttributeError,
        LookupError,
        OSError,
        TypeError,
        ValueError,
    ):
        return None
    return tuple(sorted(found, key=lambda payment: payment.date))


def _within_reason(number: Decimal) -> bool:
    return (
        number.adjusted() in _EXPONENTS and len(number.as_tuple().digits) <= _MAX_DIGITS
    )


def _clean_name(name: str) -> str:
    """One line without control characters, and no longer than a name may be."""
    spaced = "".join(" " if unicodedata.category(c) == "Cc" else c for c in name)
    return " ".join(spaced.split())[:_MAX_NAME].rstrip()


def _price(found: object) -> Decimal:
    if isinstance(found, bool) or not isinstance(found, int | Decimal):
        raise BadQuote("no price")
    price = Decimal(found)
    if not price.is_finite() or price <= 0:
        raise BadQuote("no price")
    if not _within_reason(price):
        raise BadQuote("price beyond reason")
    return price
