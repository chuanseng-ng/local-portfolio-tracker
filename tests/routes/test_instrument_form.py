"""Adding and changing instruments, and the check on a ticker.

Every name, ticker and figure here is invented.
"""

import datetime as dt
import html as htmllib
import re
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_refresh_routes import flashes, press
from tests.routes.test_summary_routes import visible_text

from feed.base import Quote
from feed.fake import FakeFeed
from repository import instruments, prices
from repository.instruments import Instrument

NEW = {
    "name": "Orchid Bank",
    "market": "SGD",
    "category": "Dividend",
    "sector": "Financials",
    "ticker": " orc.si ",
    "manual_price": "",
    "annual_dividend_per_unit": "0.6",
}
UNKNOWN = (
    "No instrument was found for XYZ. Check the symbol and its exchange suffix, "
    "such as .SI for Singapore."
)
UNREACHABLE = (
    "This ticker could not be checked because the price feed could not be reached."
)
DIFFERS = "This ticker trades in USD, but SGD holdings are in SGD."


def quoted(
    symbol: str = "ORC.SI",
    currency: str = "SGD",
    price: str = "41.2",
    day: dt.date | None = None,
) -> Quote:
    return Quote(symbol, "Orchid Bank", currency, Decimal(price), day or today())


def use_feed(app: Flask, *found: Quote, unavailable: bool = False) -> FakeFeed:
    feed = FakeFeed({q.symbol: q for q in found}, unavailable=unavailable)
    app.extensions["feed"] = feed
    return feed


def add(client: FlaskClient, **changes: str) -> str:
    response = client.post(
        "/instruments/new", data=NEW | sent() | changes, follow_redirects=True
    )
    assert response.status_code == 200
    return response.text


def text_of(page: str) -> str:
    # visible_text puts a space where the span round a price ends.
    return re.sub(r" \.(?!\S)", ".", htmllib.unescape(visible_text(page)))


def every(portfolio: Portfolio) -> list[Instrument]:
    return instruments.search(portfolio.conn, "", limit=-1)


def only(portfolio: Portfolio) -> Instrument:
    (found,) = every(portfolio)
    return found


def stored_prices(portfolio: Portfolio, instrument_id: int) -> list[tuple[str, str]]:
    rows = portfolio.conn.execute(
        "SELECT date, price FROM prices WHERE instrument_id = ? ORDER BY date",
        (instrument_id,),
    )
    return [(row["date"], row["price"]) for row in rows]


def test_the_blank_form_offers_every_field(auth_client: FlaskClient) -> None:
    page = auth_client.get("/instruments/new?market=USD").text
    for name in (
        "name",
        "market",
        "category",
        "sector",
        "ticker",
        "manual_price",
        "annual_dividend_per_unit",
        "submission_id",
        "csrf_token",
    ):
        assert f'name="{name}"' in page
    assert re.search(r'<option value="USD"[^>]*selected', page)


def test_a_new_ticker_is_shown_before_anything_is_saved(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    feed = use_feed(app, quoted())
    page = add(auth_client)
    assert "ORC.SI: Orchid Bank, SGD, last S$ 41.20." in text_of(page)
    assert "Save with this ticker" in page
    assert 'name="confirmed_ticker" value="ORC.SI"' in page
    assert every(portfolio) == []
    assert feed.calls == ["ORC.SI"]


def test_confirming_saves_and_writes_the_price(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    friday = today() - dt.timedelta(days=2)
    use_feed(app, quoted(day=friday))
    page = add(auth_client, confirmed_ticker="ORC.SI")
    assert flashes(page) == ["Instrument added."]
    saved = only(portfolio)
    assert (saved.name, saved.market_code, saved.category) == (
        "Orchid Bank",
        "SGD",
        "Dividend",
    )
    assert (saved.ticker, saved.sector) == ("ORC.SI", "Financials")
    assert saved.annual_dividend_per_unit == Decimal("0.6")
    assert saved.ticker_checked
    assert (saved.ticker_currency, saved.currency_differs) == ("SGD", False)
    # Dated as the feed dates it, so that a later close replaces it.
    assert stored_prices(portfolio, saved.id) == [(friday.isoformat(), "41.2")]


def test_an_unknown_ticker_cannot_be_saved(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    use_feed(app)
    for extra in ({}, {"confirmed_ticker": "XYZ"}, {"unchecked_ticker": "XYZ"}):
        page = add(auth_client, ticker="xyz", **extra)
        assert UNKNOWN in text_of(page)
        assert 'aria-invalid="true"' in page
    assert every(portfolio) == []


def test_a_forged_confirmation_is_still_looked_up(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    feed = use_feed(app, quoted())
    add(auth_client, confirmed_ticker="ORC.SI")
    assert feed.calls == ["ORC.SI"]


def test_changing_the_ticker_between_the_steps_checks_it_again(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    use_feed(app, quoted(), quoted("KST.SI"))
    page = add(auth_client, ticker="KST.SI", confirmed_ticker="ORC.SI")
    assert "KST.SI: Orchid Bank" in text_of(page)
    assert 'name="confirmed_ticker" value="KST.SI"' in page
    assert every(portfolio) == []


def test_another_currency_must_be_acknowledged(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    use_feed(app, quoted(currency="USD"))
    page = add(auth_client)
    assert DIFFERS in text_of(page)
    assert "ORC.SI: Orchid Bank, USD, last US$ 41.20." in text_of(page)
    assert re.search(r'<input type="checkbox"[^>]*name="use_anyway"[^>]*required', page)
    assert "Use it anyway" in page
    refused = add(auth_client, confirmed_ticker="ORC.SI")
    assert DIFFERS in text_of(refused)
    assert every(portfolio) == []


def test_use_it_anyway_saves_but_never_stores_the_foreign_price(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    feed = use_feed(app, quoted(currency="USD"))
    add(auth_client, confirmed_ticker="ORC.SI", use_anyway="1")
    saved = only(portfolio)
    assert saved.ticker_checked
    assert (saved.ticker_currency, saved.currency_differs) == ("USD", True)
    assert stored_prices(portfolio, saved.id) == []

    portfolio.txn(saved.id, "Buy", "10", "40")
    assert flashes(press(auth_client)) == ["0 prices updated."]
    assert "ORC.SI" in feed.calls
    assert stored_prices(portfolio, saved.id) == []
    after = only(portfolio)
    assert after.last_fetch_failed_on is None
    for path in ("/holdings/SGD", f"/instruments/{saved.id}"):
        page = auth_client.get(path).text
        assert re.search(r'class="tag">currency differs<', page), path
        assert re.search(r'class="tag">no price<', page), path
        assert "41.20" not in page


def test_an_old_price_stays_while_the_currency_differs(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank", price="12")
    portfolio.txn(held, "Buy", "10", "10")
    use_feed(app, quoted(currency="USD"))
    data = NEW | sent() | {"confirmed_ticker": "ORC.SI", "use_anyway": "1"}
    assert auth_client.post(f"/instruments/{held}", data=data).status_code == 302
    page = auth_client.get("/holdings/SGD").text
    assert "S$ 120.00" in page
    assert "currency differs" in page
    # A manual price still wins.
    data = NEW | sent() | {"manual_price": "13"}
    assert auth_client.post(f"/instruments/{held}", data=data).status_code == 302
    assert "S$ 130.00" in auth_client.get("/holdings/SGD").text


def test_confirming_a_new_ticker_drops_later_prices_of_the_old_one(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank", price="999")
    friday = today() - dt.timedelta(days=2)
    use_feed(app, quoted(day=friday))
    data = NEW | sent() | {"confirmed_ticker": "ORC.SI"}
    assert auth_client.post(f"/instruments/{held}", data=data).status_code == 302
    assert stored_prices(portfolio, held) == [(friday.isoformat(), "41.2")]


@pytest.mark.parametrize("off", [False, True])
def test_without_the_feed_it_can_be_saved_unchecked(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio, off: bool
) -> None:
    use_feed(app, unavailable=True)
    if off:
        app.extensions["feed"] = None
    for extra in ({}, {"confirmed_ticker": "ORC.SI"}):
        page = add(auth_client, **extra)
        assert UNREACHABLE in text_of(page)
        assert "Save without checking" in page
        assert every(portfolio) == []
    add(auth_client, unchecked_ticker="ORC.SI")
    saved = only(portfolio)
    assert saved.ticker == "ORC.SI"
    assert not saved.ticker_checked
    assert stored_prices(portfolio, saved.id) == []


def test_save_without_checking_checks_if_the_feed_is_back(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    use_feed(app, quoted())
    page = add(auth_client, unchecked_ticker="ORC.SI")
    assert "Save with this ticker" in page
    assert every(portfolio) == []


def test_no_ticker_means_no_lookup(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    feed = use_feed(app)
    add(auth_client, ticker="  ", manual_price="3")
    saved = only(portfolio)
    assert (saved.ticker, saved.manual_price, saved.manual_price_date) == (
        None,
        Decimal(3),
        today(),
    )
    assert feed.calls == []


def test_an_unchanged_ticker_is_not_looked_up(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank")
    portfolio.conn.execute(
        "UPDATE instruments SET ticker = 'orc.si' WHERE id = ?", (held,)
    )
    portfolio.conn.commit()
    feed = use_feed(app)
    data = NEW | sent() | {"name": "Orchid Banking", "ticker": "ORC.SI"}
    assert auth_client.post(f"/instruments/{held}", data=data).status_code == 302
    saved = only(portfolio)
    assert (saved.name, saved.ticker) == ("Orchid Banking", "orc.si")
    assert feed.calls == []


def test_editing_a_ticker_goes_through_the_same_steps(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank")
    use_feed(app, quoted())
    url = f"/instruments/{held}"
    shown = auth_client.post(url, data=NEW | sent())
    assert shown.status_code == 200
    assert "ORC.SI: Orchid Bank, SGD, last S$ 41.20." in text_of(shown.text)
    assert re.search(r'<details class="disclosure"\s+open', shown.text)
    assert only(portfolio).ticker is None
    saved = auth_client.post(url, data=NEW | sent() | {"confirmed_ticker": "ORC.SI"})
    assert saved.headers["Location"] == url
    assert only(portfolio).ticker_checked
    assert prices.latest_feed_price(portfolio.conn, held) == (Decimal("41.2"), today())


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"name": "  "}, "Enter a name"),
        ({"name": "N" * 201}, "At most 200 characters"),
        ({"market": "XXX"}, "Choose a market"),
        ({"category": "Gold"}, "Choose a category"),
        ({"manual_price": "-1"}, "Must be more than 0"),
        ({"annual_dividend_per_unit": "abc"}, "Enter a number"),
        ({"ticker": "T" * 21}, "At most 20 characters"),
    ],
)
def test_bad_fields_are_refused_without_a_lookup(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    changes: dict[str, str],
    message: str,
) -> None:
    feed = use_feed(app, quoted())
    assert message in add(auth_client, **changes)
    assert every(portfolio) == []
    assert feed.calls == []


def test_a_name_of_200_characters_is_allowed(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(auth_client, name="N" * 200, ticker="")
    assert only(portfolio).name == "N" * 200


def test_a_name_is_unique_within_its_market_whatever_its_case(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.instrument("Orchid Bank")
    page = add(auth_client, name="ORCHID bank", ticker="")
    assert "You already have an instrument called ORCHID bank in SGD." in page
    add(auth_client, market="USD", ticker="")
    assert len(every(portfolio)) == 2


def test_sending_the_form_twice_makes_one_instrument(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    use_feed(app, quoted())
    data = NEW | sent() | {"confirmed_ticker": "ORC.SI"}
    first = auth_client.post("/instruments/new", data=data)
    again = auth_client.post("/instruments/new", data=data, follow_redirects=True)
    assert first.status_code == 302
    assert flashes(again.text)[-1].startswith("That form was already saved")
    assert len(every(portfolio)) == 1


def test_a_form_without_an_id_saves_nothing(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    response = auth_client.post("/instruments/new", data=NEW | {"ticker": ""})
    assert response.status_code == 400
    assert "This form could not be submitted." in response.text
    assert every(portfolio) == []


def test_it_needs_a_csrf_token_and_a_login(app: Flask, csrf_app: Flask) -> None:
    assert csrf_app.test_client().post("/instruments/new", data=NEW).status_code == 400
    response = app.test_client().get("/instruments/new")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_the_transaction_form_round_trip(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    page = auth_client.get("/transactions/new").text
    link = re.search(r'href="([^"]+)">Not listed\? Add an instrument</a>', page)
    assert link
    url = htmllib.unescape(link.group(1))
    assert 'name="then" value="transaction"' in auth_client.get(url).text
    data = NEW | sent() | {"ticker": "", "then": "transaction"}
    response = auth_client.post("/instruments/new", data=data)
    new_id = only(portfolio).id
    assert response.headers["Location"] == f"/transactions/new?instrument={new_id}"
    form = auth_client.get(response.headers["Location"]).text
    assert re.search(rf'<option value="{new_id}"[^>]*selected', form)


def test_each_holdings_page_links_to_add_an_instrument(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank")
    portfolio.txn(held, "Buy", "1", "1")
    for market in ("SGD", "TWD"):  # with holdings and without
        page = auth_client.get(f"/holdings/{market}").text
        assert f'href="/instruments/new?market={market}">Add instrument</a>' in page
