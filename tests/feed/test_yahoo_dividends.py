"""The dividend events of the chart answer. Tickers and names are invented."""

import datetime as dt
from decimal import Decimal

import pytest
from tests.feed.test_yahoo import Opener

from feed import yahoo
from feed.base import Payment, Quote
from feed.fake import FakeFeed
from feed.yahoo import YahooFeed

# 01:00 UTC on 15 August 2026 and on 12 November 2026.
AUGUST = 1786755600
NOVEMBER = 1794445200


@pytest.fixture(autouse=True)
def on_the_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(yahoo, "_utc_today", lambda: dt.date(2027, 1, 1))


def body(events: str = "", currency: str = "SGD", price: str = "4.1") -> str:
    """The shape of a chart answer; ``events`` is the text of that member."""
    member = f',"events":{events}' if events else ""
    return (
        '{"chart":{"result":[{"meta":{'
        f'"currency":"{currency}","symbol":"HERON.SI",'
        '"exchangeTimezoneName":"Asia/Singapore",'
        f'"regularMarketPrice":{price},"regularMarketTime":1798794000,'
        '"longName":"Heron Wharf Trust"},'
        '"timestamp":[1798794000]'
        f'{member},"indicators":{{}}}}],"error":null}}}}'
    )


def paid(*entries: tuple[int, str]) -> str:
    found = ",".join(
        f'"{at}":{{"amount":{amount},"date":{at}}}' for at, amount in entries
    )
    return f'{{"dividends":{{{found}}}}}'


def quote(text: str) -> Quote:
    return YahooFeed(opener=Opener(text)).quote("HERON.SI")


def test_payments_are_read_oldest_first_and_exactly() -> None:
    found = quote(body(paid((NOVEMBER, "0.1"), (AUGUST, "0.123456789012345678"))))
    assert found.dividends == (
        Payment(dt.date(2026, 8, 15), Decimal("0.123456789012345678")),
        Payment(dt.date(2026, 11, 12), Decimal("0.1")),
    )
    assert str(found.dividends[1].amount) == "0.1"


def test_a_payment_is_dated_where_the_exchange_is() -> None:
    # 20:00 UTC on 14 August is already the 15th in Singapore.
    found = quote(body(paid((AUGUST - 5 * 3600, "1"))))
    assert found.dividends is not None
    assert found.dividends[0].date == dt.date(2026, 8, 15)


@pytest.mark.parametrize("events", ["", "{}", '{"splits":{}}', '{"dividends":{}}'])
def test_no_dividends_block_means_none_were_paid(events: str) -> None:
    assert quote(body(events)).dividends == ()


def test_a_payment_of_nothing_is_not_counted() -> None:
    assert quote(body(paid((AUGUST, "0")))).dividends == ()


def test_pence_payments_are_reported_in_pounds() -> None:
    events = (
        f'{{"dividends":{{"1":{{"amount":12.5,"date":{AUGUST},"currency":"GBp"}}}}}}'
    )
    found = quote(body(events, currency="GBp", price="250"))
    assert found.price == Decimal("2.5")
    assert found.dividends == (Payment(dt.date(2026, 8, 15), Decimal("0.125")),)


@pytest.mark.parametrize(
    "events",
    [
        "[]",
        '"none"',
        '{"dividends":[]}',
        '{"dividends":{"1":5}}',
        '{"dividends":{"1":{"amount":0.1}}}',
        '{"dividends":{"1":{"date":1786755600}}}',
        paid((AUGUST, '"0.1"')),
        paid((AUGUST, "-0.1")),
        paid((AUGUST, "NaN")),
        paid((AUGUST, "true")),
        paid((AUGUST, "1e999999")),
        paid((AUGUST, "0.1234567890123456789012345")),
        '{"dividends":{"1":{"amount":0.1,"date":"2026-08-15"}}}',
        '{"dividends":{"1":{"amount":0.1,"date":1786755600.5}}}',
        '{"dividends":{"1":{"amount":0.1,"date":99999999999999999}}}',
        # One bad entry spoils the block: the sum of the rest would be too low.
        paid((AUGUST, "0.1"), (NOVEMBER, "null")),
    ],
)
def test_a_malformed_block_keeps_the_price_and_says_nothing_of_dividends(
    events: str,
) -> None:
    found = quote(body(events))
    assert found.price == Decimal("4.1")
    assert found.dividends is None


def test_one_request_asks_for_two_years_and_the_dividends() -> None:
    opener = Opener(body())
    YahooFeed(opener=opener).quote("HERON.SI")
    [request] = opener.requests
    assert request.full_url.endswith("/HERON.SI?range=2y&interval=1d&events=div")


def test_the_fake_feed_gives_the_payments_it_was_given() -> None:
    payments = (Payment(dt.date(2026, 8, 15), Decimal("0.1")),)
    given = Quote("HERON.SI", "Heron", "SGD", Decimal(4), dt.date(2027, 1, 1), payments)
    assert FakeFeed({"HERON.SI": given}).quote("HERON.SI").dividends == payments


def test_a_quote_says_nothing_of_dividends_unless_told() -> None:
    given = Quote("HERON.SI", "Heron", "SGD", Decimal(4), dt.date(2027, 1, 1))
    assert given.dividends is None
