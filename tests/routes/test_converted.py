"""What the owner sees of a ticker whose prices are converted."""

import re
from decimal import Decimal

from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_instrument_form import (
    DIFFERS,
    NEW,
    add,
    confirmed,
    only,
    quoted,
    stored_prices,
    text_of,
    use_feed,
)
from tests.routes.test_refresh_routes import flashes, press

from feed.base import Quote

COPY = "Prices will be converted at the latest exchange rate."
NOTE = "Prices for this ticker arrive in USD and are converted at the latest rate."
NO_RATE = "No USD exchange rate is stored yet; the first refresh will fetch one."
USD_SGD = Quote("USDSGD=X", "USD/SGD", "SGD", Decimal("1.3"), today())
TAG = r'class="tag">converted from USD<'


def test_the_panel_shows_the_converted_price_and_the_original(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.rate("USD-SGD", "1.3")
    use_feed(app, quoted(currency="USD"))
    text = text_of(add(auth_client))
    assert f"{DIFFERS} {COPY}" in text
    # The amounts are in spans of their own, which leaves spaces by the brackets.
    assert "ORC.SI: Orchid Bank, USD, last S$ 53.56 ( US$ 41.20 )." in text
    assert "exchange rate is stored" not in text


def test_the_panel_says_when_there_is_no_rate_yet(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    use_feed(app, quoted(currency="USD"))
    text = text_of(add(auth_client))
    assert "ORC.SI: Orchid Bank, USD, last US$ 41.20." in text
    assert NO_RATE in text


def test_saving_with_a_rate_stores_the_converted_price(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.rate("USD-SGD", "1.3")
    use_feed(app, quoted(currency="USD"))
    add(auth_client, **confirmed(currency="USD"), use_anyway="1")
    saved = only(portfolio)
    assert (saved.ticker_checked, saved.ticker_currency) == (True, "USD")
    assert stored_prices(portfolio, saved.id) == [(today().isoformat(), "53.56000000")]


def test_the_first_refresh_converts_and_the_value_follows(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    use_feed(app, quoted(currency="USD", price="41.23"), USD_SGD)
    add(auth_client, **confirmed(currency="USD"), use_anyway="1")
    saved = only(portfolio)
    assert stored_prices(portfolio, saved.id) == []
    portfolio.txn(saved.id, "Buy", "7", "40")
    assert flashes(press(auth_client)) == ["1 price updated."]
    # 41.23 * 1.3 = 53.599; seven of them are 375.193.
    for path in ("/holdings/SGD", f"/instruments/{saved.id}"):
        page = auth_client.get(path).text
        assert "S$ 375.19" in page, path
        assert re.search(TAG, page), path
        assert "currency differs" not in page
    assert NOTE in text_of(auth_client.get(f"/instruments/{saved.id}").text)


def test_a_manual_price_is_not_called_converted(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.rate("USD-SGD", "1.3")
    use_feed(app, quoted(currency="USD"))
    add(auth_client, **confirmed(currency="USD"), use_anyway="1")
    saved = only(portfolio)
    portfolio.txn(saved.id, "Buy", "10", "40")
    data = NEW | sent() | {"manual_price": "13"}
    assert auth_client.post(f"/instruments/{saved.id}", data=data).status_code == 302
    page = auth_client.get("/holdings/SGD").text
    assert "S$ 130.00" in page
    assert not re.search(TAG, page)


def test_an_ordinary_ticker_says_nothing_of_converting(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    use_feed(app, quoted())
    add(auth_client, **confirmed())
    saved = only(portfolio)
    page = auth_client.get(f"/instruments/{saved.id}").text
    assert "converted" not in page
