"""An expired instrument and the price feed's dividends. All figures are invented."""

from dataclasses import replace
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_dividend_routes import ago, answered, held, line, sentence
from tests.routes.test_instrument_form import confirmed, use_feed

from feed.base import Payment, Quote
from repository import instruments
from repository.instruments import Instrument

TICKER = "HRNW.SI"
LABEL = "Expected yearly dividends"


def _quote(symbol: str) -> Quote:
    paid = (Payment(ago(50), Decimal("0.5")),)
    return Quote(symbol, "Heron Wharf", "SGD", Decimal("12"), today(), paid)


def _instrument(portfolio: Portfolio, instrument_id: int) -> Instrument:
    found = instruments.get(portfolio.conn, instrument_id)
    assert found
    return found


def _post(client: FlaskClient, instrument_id: int, action: str, **data: str) -> None:
    path = f"/instruments/{instrument_id}/{action}"
    version = client.get(path).text.split('name="version" value="')[1].split('"')[0]
    response = client.post(path, data={"version": version} | data | sent())
    assert response.status_code == 302


def _expire(client: FlaskClient, instrument_id: int) -> None:
    _post(client, instrument_id, "expire", date=today().isoformat())


def _with_ticker(portfolio: Portfolio) -> int:
    new_id = held(portfolio)
    portfolio.conn.execute(
        "UPDATE instruments SET ticker = ?, ticker_checked = 1 WHERE id = ?",
        (TICKER, new_id),
    )
    portfolio.conn.commit()
    return new_id


def test_refresh_leaves_its_dividends_alone_until_undone(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = _with_ticker(portfolio)
    use_feed(app, _quote(TICKER))
    _expire(auth_client, new_id)

    auth_client.post("/prices/refresh", data=sent())
    assert _instrument(portfolio, new_id).feed_dividend_checked is None

    _post(auth_client, new_id, "unexpire")
    portfolio.conn.execute("DELETE FROM feed_runs")  # or it is too soon to ask
    portfolio.conn.commit()
    auth_client.post("/prices/refresh", data=sent())
    assert line(auth_client, new_id, LABEL) == "S$ 50.00"


@pytest.mark.parametrize("unit_unknown", [False, True])
def test_confirming_a_new_ticker_keeps_no_dividends(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    unit_unknown: bool,
) -> None:
    new_id = held(portfolio)
    quote = _quote(TICKER)
    if unit_unknown:
        quote = replace(quote, dividends=None, dividends_unit_unknown=True)
    use_feed(app, quote)
    _expire(auth_client, new_id)

    data = {"category": "Growth", "ticker": TICKER} | confirmed(TICKER)
    response = auth_client.post(f"/instruments/{new_id}", data=data | sent())

    assert response.status_code == 302
    found = _instrument(portfolio, new_id)
    assert found.ticker == TICKER
    assert found.feed_dividend_checked is None
    assert not found.dividend_unit_unknown


def test_nothing_is_expected_or_said_until_the_expiry_is_undone(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio)
    answered(portfolio, new_id, "1.24", 4, 50)
    said = sentence(auth_client, new_id)
    assert said
    assert line(auth_client, new_id, LABEL) == "S$ 124.00"

    _expire(auth_client, new_id)
    assert "dividend-in-use" not in auth_client.get(f"/instruments/{new_id}").text
    assert line(auth_client, new_id, LABEL) == "S$ 0.00"

    _post(auth_client, new_id, "unexpire")
    assert sentence(auth_client, new_id) == said
    assert line(auth_client, new_id, LABEL) == "S$ 124.00"


def test_an_unknown_unit_is_not_mentioned_once_expired(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio)
    portfolio.conn.execute(
        "UPDATE instruments SET feed_dividend_unit_unknown = 1 WHERE id = ?",
        (new_id,),
    )
    portfolio.conn.commit()
    _expire(auth_client, new_id)
    assert "dividend-in-use" not in auth_client.get(f"/instruments/{new_id}").text
