"""A ticker quoted in another currency, accepted by the owner, is converted."""

import datetime as dt
import io
import json
import sqlite3
from decimal import Decimal

import pytest
from tests.domain.test_refresh import (
    TODAY,
    USD_SGD,
    add,
    conn,
    now,
    quote,
    quotes,
    rows,
    state,
)

from domain.conversion import convert
from domain.refresh import refresh_prices
from feed.fake import FakeFeed
from feed.yahoo import YahooFeed
from repository import instruments, prices

__all__ = ["conn", "now"]  # fixtures


def accept(conn: sqlite3.Connection, instrument_id: int, currency: str) -> None:
    """What the ticker check records when the owner says "Use it anyway"."""
    conn.execute(
        "UPDATE instruments SET ticker_checked = 1, ticker_currency = ? WHERE id = ?",
        (currency, instrument_id),
    )
    conn.commit()


def set_rate(conn: sqlite3.Connection, pair: str, rate: str, age: int = 0) -> None:
    prices.set_rate(conn, pair, TODAY - dt.timedelta(days=age), Decimal(rate))
    conn.commit()


def test_a_us_dollar_quote_into_a_singapore_market(conn: sqlite3.Connection) -> None:
    one = add(conn, "Orchid Bank", "ORC.SI")
    accept(conn, one, "USD")
    # Nothing is held in US dollars: the rate is fetched for the ticker's sake.
    feed = FakeFeed(quotes(quote("ORC.SI", "41.20", "USD"), USD_SGD))
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert (result.updated, result.failed, result.rates_updated) == (1, (), 1)
    # Before the price is asked about, so that this run's rate is the one used.
    assert feed.calls == ["USDSGD=X", "ORC.SI"]
    assert rows(conn, one) == [("2027-01-01", "55.62000000", "feed")]
    assert state(conn, one) == (True, None)


def test_a_singapore_dollar_quote_into_a_us_dollar_market(
    conn: sqlite3.Connection,
) -> None:
    one = add(conn, "Fund", "FUND.SI", "GBP")  # a London market, in US dollars
    accept(conn, one, "SGD")
    feed = FakeFeed(quotes(quote("FUND.SI", "10", "SGD"), USD_SGD))
    assert refresh_prices(conn, feed, TODAY, "manual").updated == 1
    # 10 / 1.35, to eight places.
    assert rows(conn, one) == [("2027-01-01", "7.40740741", "feed")]


def test_pence_become_pounds_then_dollars(conn: sqlite3.Connection) -> None:
    one = add(conn, "Fund", "FUND.L", "GBP")
    accept(conn, one, "GBP")
    set_rate(conn, "GBP-SGD", "1.7")
    set_rate(conn, "USD-SGD", "1.35")
    meta = {
        "currency": "GBp",
        "regularMarketPrice": 8145,
        "regularMarketTime": 1798794000,
        "exchangeTimezoneName": "Europe/London",
    }
    body = json.dumps({"chart": {"result": [{"meta": meta}], "error": None}}).encode()
    feed = YahooFeed(opener=lambda *_a, **_k: io.BytesIO(body), today=lambda: TODAY)
    # The rates cannot be fetched from these canned bytes, so the stored ones do.
    assert refresh_prices(conn, feed, TODAY, "manual").updated == 1
    # 81.45 pounds * 1.7 / 1.35 = 102.566666...
    assert rows(conn, one) == [("2027-01-01", "102.56666667", "feed")]


@pytest.mark.parametrize("age", [None, 8], ids=["no rate", "rate too old"])
def test_without_a_recent_rate_no_price_is_stored(
    conn: sqlite3.Connection, age: int | None
) -> None:
    one = add(conn, "Orchid Bank", "ORC.SI")
    accept(conn, one, "USD")
    if age is not None:
        set_rate(conn, "USD-SGD", "1.35", age)
    feed = FakeFeed(quotes(quote("ORC.SI", "41.20", "USD")))
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert (result.updated, result.failed) == (0, ("Orchid Bank",))
    assert result.rates_failed == ("USD-SGD",)
    assert rows(conn, one) == []
    assert state(conn, one) == (True, TODAY)


def test_a_stored_rate_a_week_old_still_serves(conn: sqlite3.Connection) -> None:
    one = add(conn, "Orchid Bank", "ORC.SI")
    accept(conn, one, "USD")
    set_rate(conn, "USD-SGD", "1.35", 7)
    feed = FakeFeed(quotes(quote("ORC.SI", "2", "USD")))
    assert refresh_prices(conn, feed, TODAY, "manual").updated == 1
    assert rows(conn, one) == [("2027-01-01", "2.70000000", "feed")]


@pytest.mark.parametrize("currency", ["SGD", "GBP"])
def test_a_currency_changed_after_acceptance_is_refused(
    conn: sqlite3.Connection, currency: str
) -> None:
    one = add(conn, "Orchid Bank", "ORC.SI")
    accept(conn, one, "USD")
    set_rate(conn, "GBP-SGD", "1.7")
    feed = FakeFeed(quotes(quote("ORC.SI", "777", currency), USD_SGD))
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert result.failed == ("Orchid Bank",)
    assert rows(conn, one) == []
    found = instruments.get(conn, one)
    assert found
    assert found.ticker_currency == "USD"


@pytest.mark.parametrize(
    ("price", "source", "target", "expected"),
    [
        # Half a unit in the eighth place goes up.
        ("0.000000005", "USD", "SGD", "1E-8"),
        ("10000000000000", "USD", "SGD", "10000000000000.00000000"),
        # Nothing is left of it: no price rather than a price of nought.
        ("0.000000001", "USD", "SGD", None),
    ],
)
def test_rounding_and_its_limits(
    conn: sqlite3.Connection,
    price: str,
    source: str,
    target: str,
    expected: str | None,
) -> None:
    set_rate(conn, "USD-SGD", "1")
    found = convert(conn, Decimal(price), source, target, TODAY)
    assert found == (None if expected is None else Decimal(expected))
