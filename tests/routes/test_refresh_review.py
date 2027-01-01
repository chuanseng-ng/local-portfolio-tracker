"""Review findings about what the button says, and about the ticker field."""

import datetime as dt
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_instrument_form import NEW, UNREACHABLE, every, text_of
from tests.routes.test_refresh_routes import flashes, held, press, use_feed
from tests.routes.test_summary_routes import visible_text

from feed.base import Quote
from feed.fake import FakeFeed
from feed.yahoo import YahooFeed
from setup import clock


def test_rates_that_fail_are_named_after_the_prices(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held(portfolio, "Alpha", "ALP")
    portfolio.instrument("Private Fund", "USD", manual="1")
    use_feed(app, "ALP")
    assert flashes(press(auth_client)) == [
        "1 price updated. 1 exchange rate could not be fetched: USD-SGD."
    ]


def test_two_rates_that_fail(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held(portfolio, "Alpha", "ALP")
    portfolio.instrument("Private Fund", "USD", manual="1")
    portfolio.instrument("Island Fund", "TWD", manual="1")
    use_feed(app, "ALP")
    assert flashes(press(auth_client)) == [
        "1 price updated. 2 exchange rates could not be fetched: TWD-SGD, USD-SGD."
    ]


def test_rates_alone_are_reported(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.instrument("Private Fund", "USD", manual="1")
    rate = Quote("USDSGD=X", "USD/SGD", "SGD", Decimal("1.3"), today())
    app.extensions["feed"] = FakeFeed({rate.symbol: rate})
    assert flashes(press(auth_client)) == ["1 exchange rate updated."]


def test_a_form_sent_again_after_the_minute_says_so(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [clock.utc_now()]
    monkeypatch.setattr(clock, "utc_now", lambda: now[0])
    held(portfolio, "Alpha", "ALP")
    feed = use_feed(app, "ALP")
    press(auth_client, "the-same-submission")
    now[0] += dt.timedelta(minutes=5)
    assert flashes(press(auth_client, "the-same-submission")) == [
        "This page was already submitted. Press Refresh prices again."
    ]
    assert feed.calls == ["ALP"]


def test_a_refresh_that_blows_up_says_so(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held(portfolio, "Alpha", "ALP")

    class Broken:
        def quote(self, symbol: str) -> Quote:
            raise RuntimeError("boom")

    app.extensions["feed"] = Broken()
    html = press(auth_client)
    assert flashes(html) == ["The refresh failed. Your prices are unchanged."]
    assert 'role="alert"' in html


def test_the_stale_warning_names_the_oldest(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held(portfolio, "Alpha", "ALP", age_days=4, checked=True, failed=True)
    held(portfolio, "Bravo", "BRV", age_days=9, checked=True, failed=True)
    day = today() - dt.timedelta(days=9)
    text = visible_text(auth_client.get("/").text)
    assert f"2 prices are stale. The oldest is from {day.day} {day:%b %Y}." in text


@pytest.mark.parametrize("ticker", [".", "..", "-", "^="])
def test_a_ticker_needs_a_letter_or_number(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio, ticker: str
) -> None:
    app.extensions["feed"] = None
    data = NEW | sent() | {"ticker": ticker, "unchecked_ticker": ticker}
    page = auth_client.post("/instruments/new", data=data).text
    assert "A ticker needs at least one letter or number" in page
    assert every(portfolio) == []


def test_a_feed_that_is_limiting_never_calls_a_ticker_unknown(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    import io

    body = b'{"chart":{"result":null,"error":{"code":"Too Many Requests"}}}'
    app.extensions["feed"] = YahooFeed(opener=lambda *_a, **_k: io.BytesIO(body))
    page = auth_client.post("/instruments/new", data=NEW | sent()).text
    assert UNREACHABLE in text_of(page)
    assert "No instrument was found" not in page
    assert every(portfolio) == []
