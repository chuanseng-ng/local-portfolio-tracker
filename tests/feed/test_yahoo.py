"""The Yahoo client against canned answers shaped like the chart endpoint's."""

import datetime as dt
import io
import json
from decimal import Decimal
from email.message import Message
from http.client import IncompleteRead
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest

from feed import yahoo
from feed.base import FeedUnavailable, UnknownSymbol, fx_symbol
from feed.yahoo import YahooFeed

# 2027-01-01 09:00:00 UTC.
NOON_ISH = 1798794000

SGX = """{"chart":{"result":[{"meta":{
  "currency":"SGD","symbol":"D05.SI","exchangeName":"SES",
  "exchangeTimezoneName":"Asia/Singapore","regularMarketPrice":41.2,
  "regularMarketTime":1798794000,"longName":"DBS Group Holdings Ltd",
  "shortName":"DBS"},
  "timestamp":[1798794000],"indicators":{"quote":[{"close":[41.2]}]}}],
  "error":null}}"""


def answer(**meta: Any) -> bytes:
    fields: dict[str, Any] = {
        "currency": "USD",
        "symbol": "AAPL",
        "exchangeTimezoneName": "America/New_York",
        "regularMarketPrice": 200.5,
        "regularMarketTime": NOON_ISH,
        "longName": "Apple Inc.",
        "shortName": "Apple",
    }
    fields.update(meta)
    fields = {key: value for key, value in fields.items() if value is not ...}
    return json.dumps({"chart": {"result": [{"meta": fields}], "error": None}}).encode()


class Opener:
    """Stands in for urlopen: gives the canned bytes, or raises."""

    def __init__(self, body: bytes | str | BaseException) -> None:
        self.body = body
        self.requests: list[Request] = []
        self.timeouts: list[float] = []

    def __call__(self, request: Request, timeout: float) -> io.BytesIO:
        self.requests.append(request)
        self.timeouts.append(timeout)
        if isinstance(self.body, BaseException):
            raise self.body
        body = self.body.encode() if isinstance(self.body, str) else self.body
        return io.BytesIO(body)


def http_error(code: int) -> HTTPError:
    return HTTPError("https://example.invalid", code, "no", Message(), io.BytesIO())


@pytest.fixture(autouse=True)
def on_the_day(monkeypatch: pytest.MonkeyPatch) -> None:
    """The day the canned answers are read on: a quote must not be from long ago."""
    monkeypatch.setattr(yahoo, "_utc_today", lambda: dt.date(2027, 1, 1))


def test_an_sgx_quote() -> None:
    quote = YahooFeed(opener=Opener(SGX)).quote("D05.SI")
    assert quote.symbol == "D05.SI"
    assert quote.name == "DBS Group Holdings Ltd"
    assert quote.currency == "SGD"
    assert quote.price == Decimal("41.2")
    assert str(quote.price) == "41.2"
    assert quote.date == dt.date(2027, 1, 1)


def test_a_us_quote_is_dated_in_the_exchange_zone() -> None:
    # 02:00 UTC on 1 January is still 31 December in New York.
    body = answer(regularMarketTime=NOON_ISH - 7 * 3600)
    quote = YahooFeed(opener=Opener(body)).quote("AAPL")
    assert quote.date == dt.date(2026, 12, 31)
    assert quote.price == Decimal("200.5")


def test_an_fx_quote() -> None:
    body = answer(
        currency="SGD",
        symbol="USDSGD=X",
        regularMarketPrice=1.3456,
        exchangeTimezoneName="Europe/London",
        longName=...,
        shortName="USD/SGD",
    )
    quote = YahooFeed(opener=Opener(body)).quote(fx_symbol("USD-SGD"))
    assert (quote.name, quote.currency) == ("USD/SGD", "SGD")
    assert quote.price == Decimal("1.3456")


def test_fx_symbol() -> None:
    assert fx_symbol("USD-SGD") == "USDSGD=X"


@pytest.mark.parametrize("pence", ["GBp", "GBX"])
def test_pence_are_reported_as_pounds(pence: str) -> None:
    body = answer(currency=pence, regularMarketPrice=8145)
    quote = YahooFeed(opener=Opener(body)).quote("VOD.L")
    assert quote.currency == "GBP"
    assert quote.price == Decimal("81.45")


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        ({"longName": ...}, "Apple"),
        ({"longName": ..., "shortName": ...}, "AAPL"),
        ({"longName": "", "shortName": 7}, "AAPL"),
    ],
)
def test_the_name_falls_back(names: dict[str, Any], expected: str) -> None:
    assert YahooFeed(opener=Opener(answer(**names))).quote("AAPL").name == expected


def test_a_large_price_keeps_every_digit() -> None:
    body = answer().replace(b"200.5", b"1234.567890123456789")
    quote = YahooFeed(opener=Opener(body)).quote("AAPL")
    assert quote.price == Decimal("1234.567890123456789")


@pytest.mark.parametrize(
    "body",
    [
        '{"chart":{"result":null,"error":{"code":"Not Found",'
        '"description":"No data found, symbol may be delisted"}}}',
    ],
    ids=["error"],
)
def test_a_symbol_the_feed_does_not_know(body: str) -> None:
    with pytest.raises(UnknownSymbol):
        YahooFeed(opener=Opener(body)).quote("NOPE")


def test_http_404_is_an_unknown_symbol() -> None:
    with pytest.raises(UnknownSymbol):
        YahooFeed(opener=Opener(http_error(404))).quote("NOPE")


@pytest.mark.parametrize(
    "failure",
    [
        http_error(401),
        http_error(429),
        http_error(500),
        URLError("no route"),
        TimeoutError("timed out"),
        ConnectionResetError("reset"),
        IncompleteRead(b"{"),
    ],
    ids=["401", "429", "500", "url", "timeout", "reset", "cut off"],
)
def test_a_feed_that_cannot_be_reached(failure: BaseException) -> None:
    with pytest.raises(FeedUnavailable) as raised:
        YahooFeed(opener=Opener(failure)).quote("AAPL")
    assert str(raised.value)


@pytest.mark.parametrize(
    "body",
    [
        b"<html>Too Many Requests</html>",
        b"",
        b"\xff\xfe\x00",
        b"[" * 100_000,
        b"null",
        b"[]",
        b"{}",
        b'{"chart":null}',
        b'{"chart":{}}',
        b'{"chart":{"result":{},"error":null}}',
        b'{"chart":{"result":[null],"error":null}}',
        b'{"chart":{"result":[{}],"error":null}}',
        b'{"chart":{"result":null,"error":"odd"}}',
        # No result and no "Not Found": not a verdict on the symbol.
        b'{"chart":{"result":null,"error":null}}',
        b'{"chart":{"result":[],"error":null}}',
        answer(currency=...),
        answer(currency="dollars"),
        answer(currency="ZAc"),
        answer(regularMarketTime=...),
        answer(regularMarketTime="today"),
        answer(regularMarketTime=10**30),
        answer(exchangeTimezoneName=...),
        answer(exchangeTimezoneName="Mars/Olympus"),
        answer(exchangeTimezoneName="../../etc/passwd"),
    ],
)
def test_an_answer_that_makes_no_sense(body: bytes) -> None:
    with pytest.raises(FeedUnavailable):
        YahooFeed(opener=Opener(body)).quote("AAPL")


@pytest.mark.parametrize(
    "price",
    [
        b"null",
        b"0",
        b"0.0",
        b"-1.5",
        b"true",
        b'"41.2"',
        b"NaN",
        b"Infinity",
        b"1e999999",
        b"1e-999999",
    ],
)
def test_a_price_that_is_not_a_price(price: bytes) -> None:
    body = answer().replace(b"200.5", price)
    with pytest.raises(FeedUnavailable):
        YahooFeed(opener=Opener(body)).quote("AAPL")


def test_a_missing_price() -> None:
    with pytest.raises(FeedUnavailable):
        YahooFeed(opener=Opener(answer(regularMarketPrice=...))).quote("AAPL")


def test_the_request_names_the_symbol_and_nothing_else() -> None:
    opener = Opener(answer())
    YahooFeed(opener=opener).quote("^STI=X")
    [request] = opener.requests
    assert request.full_url == (
        "https://query1.finance.yahoo.com/v8/finance/chart/%5ESTI%3DX"
        "?range=2y&interval=1d&events=div"
    )
    assert request.header_items() == [("User-agent", "Mozilla/5.0")]
    assert opener.timeouts == [10]


@pytest.mark.parametrize(
    "symbol",
    ["", "A B", "../x", "A?b=1", "A/B", "A\n", "Ａ", "X" * 21],
)
def test_an_impossible_symbol_is_never_asked_about(symbol: str) -> None:
    opener = Opener(answer())
    with pytest.raises(UnknownSymbol):
        YahooFeed(opener=opener).quote(symbol)
    assert opener.requests == []
