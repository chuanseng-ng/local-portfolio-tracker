"""A changed ticker, the two steps of its check, and what is said about both.

Every name, ticker and figure here is invented.
"""

import datetime as dt
import re
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_instrument_form import (
    NEW,
    add,
    every,
    only,
    quoted,
    stored_prices,
    text_of,
    use_feed,
)
from tests.routes.test_refresh_routes import press

from feed.base import BadQuote, Quote
from repository import prices

NOT_CHECKED = "This ticker has not been checked yet. Save details to check it."
NO_RATE = "No USD exchange rate is stored yet; the first refresh will fetch one."
OLD_RATE = (
    "The stored USD exchange rate is more than 7 days old; "
    "the next refresh will fetch a new one."
)


def held_with_ticker(portfolio: Portfolio, ticker: str, price: str = "77") -> int:
    """An SGD holding whose ticker has been checked and priced today."""
    held = portfolio.instrument("Orchid Bank", price=price)
    portfolio.txn(held, "Buy", "10", "10")
    portfolio.conn.execute(
        "UPDATE instruments SET ticker = ?, ticker_checked = 1, "
        "ticker_currency = 'SGD' WHERE id = ?",
        (ticker, held),
    )
    portfolio.conn.commit()
    return held


def save(client: FlaskClient, held: int, **changes: str) -> str:
    response = client.post(
        f"/instruments/{held}",
        data=NEW | sent() | changes,
        follow_redirects=True,
    )
    assert response.status_code == 200
    return response.text


def shown(currency: str, market: str = "SGD") -> dict[str, str]:
    """What the confirmation step sends back of what its panel showed."""
    return {"shown_currency": currency, "shown_market": market}


# --- a changed ticker --------------------------------------------------------


def test_the_old_tickers_price_is_not_shown_as_the_new_ones(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = held_with_ticker(portfolio, "AAA")
    use_feed(app, quoted("BBB", currency="USD", price="7"))
    save(
        auth_client,
        held,
        ticker="BBB",
        confirmed_ticker="BBB",
        use_anyway="1",
        **shown("USD"),
    )
    assert only(portfolio).ticker == "BBB"
    assert stored_prices(portfolio, held) == []
    page = auth_client.get(f"/instruments/{held}").text
    assert "S$ 77.00" not in page
    assert "S$ 770.00" not in page
    assert "There is no price for this holding." in page
    assert ">no price<" in auth_client.get("/holdings/SGD").text


def test_an_older_quote_of_a_new_ticker_is_taken(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = held_with_ticker(portfolio, "AAA")
    use_feed(app, unavailable=True)
    save(auth_client, held, ticker="BBB", unchecked_ticker="BBB")
    assert stored_prices(portfolio, held) == []
    yesterday = today() - dt.timedelta(days=1)
    use_feed(app, quoted("BBB", price="7", day=yesterday))
    press(auth_client)
    assert stored_prices(portfolio, held) == [(yesterday.isoformat(), "7")]


@pytest.mark.parametrize("ticker", ["BBB", ""], ids=["changed", "removed"])
def test_a_manual_price_survives_a_change_of_ticker(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio, ticker: str
) -> None:
    held = held_with_ticker(portfolio, "AAA")
    earlier = today() - dt.timedelta(days=3)
    prices.set_price(portfolio.conn, held, earlier, Decimal("55"), "manual")
    portfolio.conn.commit()
    use_feed(app, unavailable=True)
    save(auth_client, held, ticker=ticker, unchecked_ticker=ticker, manual_price="9")
    assert stored_prices(portfolio, held) == [(earlier.isoformat(), "55")]
    assert only(portfolio).manual_price == Decimal(9)


def test_an_unchanged_ticker_keeps_its_prices(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = held_with_ticker(portfolio, "AAA")
    save(auth_client, held, ticker="aaa")
    assert stored_prices(portfolio, held) == [(today().isoformat(), "77")]


# --- "Use it anyway" is of a currency ----------------------------------------


@pytest.mark.parametrize(
    ("was_shown", "arrives"),
    [
        (shown("USD"), "GBP"),
        (shown("SGD"), "USD"),
        (shown("USD", "USD"), "USD"),  # another market was chosen in between
        ({}, "USD"),  # a panel that was never shown
    ],
    ids=["another currency", "now foreign", "another market", "never shown"],
)
def test_what_was_not_shown_is_not_saved(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    was_shown: dict[str, str],
    arrives: str,
) -> None:
    use_feed(app, quoted(currency=arrives))
    page = add(auth_client, confirmed_ticker="ORC.SI", use_anyway="1", **was_shown)
    assert every(portfolio) == []
    assert f"ORC.SI: Orchid Bank, {arrives}, last" in text_of(page)
    assert f'name="shown_currency" value="{arrives}"' in page
    assert 'name="shown_market" value="SGD"' in page


def test_the_panels_own_facts_confirm_it(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    use_feed(app, quoted(currency="GBP"))
    page = add(auth_client)
    sent_back = r'type="hidden" name="(shown_\w+|confirmed_ticker)" value="(.*?)"'
    fields = dict(re.findall(sent_back, page))
    add(auth_client, use_anyway="1", **fields)
    assert only(portfolio).ticker_currency == "GBP"


# --- a ticker saved without checking -----------------------------------------


def unchecked(app: Flask, portfolio: Portfolio, ticker: str = "ORC.SI") -> int:
    held = portfolio.instrument("Orchid Bank")
    portfolio.txn(held, "Buy", "10", "10")
    portfolio.conn.execute(
        "UPDATE instruments SET ticker = ? WHERE id = ?", (ticker, held)
    )
    portfolio.conn.commit()
    return held


@pytest.mark.parametrize("stored", ["ORC.SI", "orc.si"])
def test_saving_an_unchecked_ticker_again_looks_it_up(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio, stored: str
) -> None:
    held = unchecked(app, portfolio, stored)
    portfolio.rate("USD-SGD", "1.3")
    feed = use_feed(app, quoted(currency="USD"))
    page = save(auth_client, held)
    assert "ORC.SI: Orchid Bank, USD, last" in text_of(page)
    assert feed.calls == ["ORC.SI"]
    assert not only(portfolio).ticker_checked
    save(auth_client, held, confirmed_ticker="ORC.SI", use_anyway="1", **shown("USD"))
    saved = only(portfolio)
    assert (saved.ticker, saved.ticker_checked, saved.ticker_currency) == (
        stored,
        True,
        "USD",
    )
    assert stored_prices(portfolio, held) == [(today().isoformat(), "53.56000000")]


def test_the_instrument_page_says_a_ticker_is_not_checked(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = unchecked(app, portfolio)
    page = auth_client.get(f"/instruments/{held}").text
    assert f'<p class="warning">{NOT_CHECKED}</p>' in page
    portfolio.conn.execute("UPDATE instruments SET ticker_checked = 1")
    portfolio.conn.commit()
    assert NOT_CHECKED not in auth_client.get(f"/instruments/{held}").text


def test_an_instrument_without_a_ticker_says_nothing_of_checking(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank")
    assert NOT_CHECKED not in auth_client.get(f"/instruments/{held}").text


# --- messages that are true --------------------------------------------------


def test_an_old_rate_is_not_called_missing(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.rate("USD-SGD", "1.3", age_days=8)
    use_feed(app, quoted(currency="USD"))
    text = text_of(add(auth_client))
    assert OLD_RATE in text
    assert NO_RATE not in text


def test_a_quote_that_cannot_be_used_is_not_called_an_outage(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    class Unusable:
        def quote(self, symbol: str) -> Quote:
            raise BadQuote("no price")

    app.extensions["feed"] = Unusable()
    page = add(auth_client)
    text = text_of(page)
    assert (
        "The price feed returned no usable price for ORC.SI, "
        "so this ticker could not be checked." in text
    )
    assert "could not be reached" not in text
    assert "Save without checking" in page


# --- a ticker written with a colon -------------------------------------------

NO_COLON = (
    "No instrument was found for LSE:ABCD. The price feed takes no colon. Type the "
    "symbol first, then a dot and its exchange's suffix, such as ABCD.L for London "
    "or ABCD.SI for Singapore. A US symbol has no suffix. A crypto or currency pair "
    "takes a hyphen instead, such as BTC-USD."
)


def test_saving_a_prefixed_ticker_says_how_to_correct_it(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = held_with_ticker(portfolio, "LSE:ABCD")
    portfolio.conn.execute("UPDATE instruments SET ticker_checked = 0")
    portfolio.conn.commit()
    use_feed(app, quoted("ABCD.L"))
    assert NOT_CHECKED in auth_client.get(f"/instruments/{held}").text

    page = save(auth_client, held, ticker="LSE:ABCD")

    assert NO_COLON in text_of(page)
    assert only(portfolio).ticker == "LSE:ABCD"

    save(auth_client, held, ticker="ABCD.L", confirmed_ticker="ABCD.L", **shown("SGD"))
    assert (only(portfolio).ticker, only(portfolio).ticker_checked) == ("ABCD.L", True)
