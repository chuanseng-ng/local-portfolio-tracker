"""The Markets page: adding, changing, ordering, hiding and removing markets."""

import html as html_module
import re
import sqlite3
from datetime import timedelta
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from werkzeug.test import TestResponse

from domain.refresh import refresh_prices
from feed.base import Payment, Quote
from feed.fake import FakeFeed
from repository import markets


def words(page: str) -> str:
    """The page's text, without tags and with spaces run together."""
    text = html_module.unescape(re.sub(r"<[^>]+>", " ", page))
    return " ".join(text.split())


def generation(client: FlaskClient) -> str:
    found = re.search(r'name="generation" value="([^"]*)"', client.get("/markets").text)
    return found[1] if found else ""


def post(client: FlaskClient, url: str, **fields: str) -> TestResponse:
    form = {**sent(), "generation": generation(client), **fields}
    return client.post(url, data=form, follow_redirects=True)


def add(
    client: FlaskClient, name: str = "HKD", currency: str = "HKD", symbol: str = ""
) -> TestResponse:
    return post(client, "/markets/new", name=name, currency=currency, symbol=symbol)


def names(portfolio: Portfolio) -> list[str]:
    return [market.label for market in markets.list_markets(portfolio.conn)]


def code_of(portfolio: Portfolio, label: str) -> str:
    return next(
        m.code for m in markets.list_markets(portfolio.conn) if m.label == label
    )


def version(client: FlaskClient, code: str) -> str:
    page = client.get(f"/markets/{code}/edit").text
    found = re.search(r'name="version" value="([^"]*)"', page)
    assert found
    return found[1]


def change(client: FlaskClient, code: str, **fields: str) -> TestResponse:
    return post(
        client, f"/markets/{code}/edit", version=version(client, code), **fields
    )


def options(page: str, name: str) -> list[str]:
    select = re.search(rf'<select[^>]*name="{name}".*?</select>', page, re.S)
    assert select, name
    return re.findall(r'<option value="([^"]*)"', select[0])


def tabs(page: str) -> list[str]:
    found = re.search(r'<ul class="market-tabs">.*?</ul>', page, re.S)
    assert found
    return words(found[0]).split()


# --- the page -----------------------------------------------------------------


def test_the_page_lists_the_markets_and_what_is_in_each(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    text = words(auth_client.get("/markets").text)

    assert "Markets" in text
    for said in (
        "SGD SGD · S$ 1 instrument, 2 transactions",
        "USD USD · US$ 1 instrument, 1 transaction",
        "UK USD · US$ Nothing recorded",
        "TWD TWD · NT$ Nothing recorded",
    ):
        assert said in text, said


def test_the_page_needs_a_login(client: FlaskClient) -> None:
    assert client.get("/markets").status_code == 302


def test_the_menu_has_it(auth_client: FlaskClient) -> None:
    assert 'href="/markets"' in auth_client.get("/").text


# --- adding -------------------------------------------------------------------


def test_a_market_is_added_last_with_its_usual_symbol(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    page = add(auth_client)

    assert "HKD added." in words(page.text)
    added = markets.list_markets(portfolio.conn)[-1]
    assert (added.label, added.currency, added.symbol) == ("HKD", "HKD", "HK$")
    assert added.code.startswith("HKD-")
    assert not added.hidden


def test_a_typed_symbol_and_a_long_name_are_kept(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(auth_client, "  Hong   Kong ", " hkd ", "$HK")

    added = markets.list_markets(portfolio.conn)[-1]
    assert (added.label, added.currency, added.symbol) == ("Hong Kong", "HKD", "$HK")


def test_a_currency_with_no_usual_symbol_shows_its_code(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(auth_client, "Fiji", "FJD")

    assert markets.list_markets(portfolio.conn)[-1].symbol == "FJD"


def test_two_markets_may_share_a_currency(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(auth_client, "Nasdaq", "USD")

    assert names(portfolio)[-1] == "Nasdaq"


def test_a_code_is_not_given_out_again(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(auth_client)
    first = code_of(portfolio, "HKD")
    post(auth_client, f"/markets/{first}/remove")
    add(auth_client)

    assert code_of(portfolio, "HKD") != first
    assert auth_client.get(f"/holdings/{first}").status_code == 404


@pytest.mark.parametrize(
    ("fields", "sentence"),
    [
        ({"name": " "}, "Enter a name."),
        ({"name": "Hong Kong Main"}, "At most 12 characters."),
        ({"name": "uk"}, "There is already a market called uk."),
        ({"currency": ""}, "Enter a three-letter currency code, such as HKD."),
        ({"currency": "HKDD"}, "Enter a three-letter currency code, such as HKD."),
        (
            {"currency": "HDK"},
            "HDK is not a currency code. Check the spelling, such as HKD or JPY.",
        ),
        ({"symbol": "HKDOLLAR"}, "At most 6 characters."),
        ({"symbol": "$1"}, "Use a symbol without digits, commas or + and −."),
        ({"symbol": "-$"}, "Use a symbol without digits, commas or + and −."),
    ],
)
def test_what_cannot_be_added(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    fields: dict[str, str],
    sentence: str,
) -> None:
    form = {"name": "HKD", "currency": "HKD", "symbol": ""} | fields

    page = post(auth_client, "/markets/new", **form)

    assert sentence in words(page.text)
    assert len(names(portfolio)) == 4


def test_a_form_sent_twice_adds_once(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    form = {
        **sent(),
        "generation": generation(auth_client),
        "name": "HKD",
        "currency": "HKD",
        "symbol": "",
    }

    auth_client.post("/markets/new", data=form)
    again = auth_client.post("/markets/new", data=form, follow_redirects=True)

    assert "already saved" in words(again.text)
    assert names(portfolio).count("HKD") == 1


@pytest.mark.parametrize(
    "path",
    ["new", "SGD/edit", "TWD/remove", "TWD/hide", "TWD/unhide", "TWD/up", "SGD/down"],
)
def test_a_form_of_a_replaced_portfolio_saves_nothing(
    auth_client: FlaskClient, portfolio: Portfolio, path: str
) -> None:
    before = markets.list_markets(portfolio.conn)

    page = auth_client.post(
        f"/markets/{path}",
        data={**sent(), "generation": "another", "name": "X", "currency": "HKD"},
    )

    assert page.status_code == 409
    assert markets.list_markets(portfolio.conn) == before


# --- changing and ordering ----------------------------------------------------


def test_a_market_with_records_can_be_renamed(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    page = change(auth_client, "USD", name="America", symbol="$")

    assert "Market saved." in words(page.text)
    assert "America securities" in words(auth_client.get("/").text)
    assert "America" in tabs(auth_client.get("/holdings/USD").text)
    assert "Cobalt Cloud (America)" in words(auth_client.get("/transactions/new").text)
    assert "$ 250.00" in words(auth_client.get("/holdings/USD").text)


def test_the_currency_is_fixed_once_something_is_recorded(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    assert 'name="currency"' not in auth_client.get("/markets/USD/edit").text

    page = change(auth_client, "USD", name="USD", symbol="US$", currency="HKD")

    said = "The currency cannot be changed once something is recorded in this market."
    assert said in words(page.text)
    assert markets.list_markets(two_markets.conn)[1].currency == "USD"


def test_an_empty_markets_currency_can_be_changed(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    change(auth_client, "TWD", name="Japan", currency="JPY", symbol="")

    changed = markets.list_markets(portfolio.conn)[3]
    assert (changed.label, changed.currency, changed.symbol) == ("Japan", "JPY", "¥")


def test_the_base_currency_stays_the_base_currency(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    page = change(auth_client, "SGD", name="Home", currency="HKD", symbol="S$")

    assert "cannot be changed" in words(page.text)
    assert markets.list_markets(portfolio.conn)[0].currency == "SGD"


def test_a_change_made_elsewhere_is_not_written_over(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    old = version(auth_client, "TWD")
    change(auth_client, "TWD", name="Taipei", currency="TWD", symbol="NT$")

    page = post(
        auth_client,
        "/markets/TWD/edit",
        version=old,
        name="Taiwan",
        currency="TWD",
        symbol="NT$",
    )

    assert "was changed or removed since you opened this page" in words(page.text)
    assert "Taipei" in names(portfolio)


def test_the_order_is_that_of_the_tabs_and_the_summary(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    post(auth_client, "/markets/USD/up")
    post(auth_client, "/markets/GBP/down")

    assert names(two_markets) == ["USD", "SGD", "TWD", "UK"]
    assert tabs(auth_client.get("/holdings/SGD").text) == ["USD", "SGD", "TWD", "UK"]
    summary = words(auth_client.get("/").text)
    assert summary.index("USD securities") < summary.index("SGD securities")


def test_the_first_and_last_cannot_go_further(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    post(auth_client, "/markets/SGD/up")
    post(auth_client, "/markets/TWD/down")

    assert names(portfolio) == ["SGD", "USD", "UK", "TWD"]


# --- hiding -------------------------------------------------------------------


@pytest.fixture
def sold(two_markets: Portfolio) -> Portfolio:
    """``two_markets`` with everything American sold again, at a gain."""
    cobalt = two_markets.conn.execute(
        "SELECT id FROM instruments WHERE name = 'Cobalt Cloud'"
    ).fetchone()[0]
    two_markets.txn(cobalt, "Div", "10", "1", day="2024-03-01")
    two_markets.txn(cobalt, "Sell", "10", "30", day="2024-07-01")
    return two_markets


def figures(client: FlaskClient) -> dict[str, list[str]]:
    """Every figure of money and percentage on the pages that add up."""
    found = {}
    for path in ("/", "/yearly", "/history"):
        text = words(client.get(path).text)
        found[path] = re.findall(r"[A-Z]{0,2}\$ [\d,]+\.\d\d|[\d.]+%", text)
    return found


def test_hiding_changes_no_figure(
    app: Flask, auth_client: FlaskClient, sold: Portfolio
) -> None:
    refresh_prices(sold.conn, FakeFeed({}), today(), "daily")
    before = figures(auth_client)
    assert before["/"]
    assert before["/yearly"]

    page = post(auth_client, "/markets/USD/hide")

    assert "USD hidden." in words(page.text)
    assert figures(auth_client) == before


def test_a_hidden_market_leaves_the_tabs_and_the_forms(
    auth_client: FlaskClient, sold: Portfolio
) -> None:
    post(auth_client, "/markets/USD/hide")

    assert tabs(auth_client.get("/holdings/SGD").text) == ["SGD", "UK", "TWD"]
    new = auth_client.get("/transactions/new").text
    assert "USD" not in options(new, "new_market")
    assert "Cobalt Cloud" not in words(new)
    assert "USD" not in options(auth_client.get("/instruments/new").text, "market")
    assert auth_client.get("/api/instruments?q=Cobalt").json == []
    # Its records are still there to be looked at.
    assert "Cobalt Cloud" in words(auth_client.get("/transactions").text)
    assert "hidden" in words(auth_client.get("/").text)
    assert auth_client.get("/holdings/USD").status_code == 200


def test_nothing_new_goes_into_a_hidden_market(
    auth_client: FlaskClient, sold: Portfolio
) -> None:
    post(auth_client, "/markets/USD/hide")

    page = post(
        auth_client,
        "/instruments/new",
        market="USD",
        name="Another",
        category="Growth",
    )
    assert "Choose a market" in words(page.text)
    page = post(
        auth_client,
        "/transactions/new",
        type="Buy",
        instrument_id="new",
        new_name="Another",
        new_market="USD",
        new_category="Growth",
        date="2024-08-01",
        units="1",
        price="1",
    )
    assert "Choose a market" in words(page.text)


def test_a_market_with_something_held_cannot_be_hidden(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    page = post(auth_client, "/markets/USD/hide")

    said = (
        "You still hold something in USD, so it cannot be hidden. "
        "Record the sale first."
    )
    assert said in words(page.text)
    assert not markets.list_markets(two_markets.conn)[1].hidden


def test_something_held_again_in_a_hidden_market_is_still_counted_and_shown(
    auth_client: FlaskClient, sold: Portfolio
) -> None:
    post(auth_client, "/markets/USD/hide")
    # Such as deleting the sale would leave it.
    sold.conn.execute("DELETE FROM transactions WHERE type = 'Sell'")
    sold.conn.commit()

    text = words(auth_client.get("/").text)

    assert "USD securities" in text
    assert "hidden" in text
    # S$ 1,200.00 in Singapore and 10 x US$ 25 x 1.30.
    assert "S$ 1,525.00" in text


def test_a_hidden_market_can_be_shown_again(
    auth_client: FlaskClient, sold: Portfolio
) -> None:
    post(auth_client, "/markets/USD/hide")

    page = post(auth_client, "/markets/USD/unhide")

    assert "USD shown again." in words(page.text)
    assert "USD" in tabs(auth_client.get("/holdings/SGD").text)


def test_the_base_currency_market_is_neither_hidden_nor_removed(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    hidden = post(auth_client, "/markets/SGD/hide")
    removed = post(auth_client, "/markets/SGD/remove")

    said = "SGD is what everything is counted in, so it cannot be"
    assert f"{said} hidden." in words(hidden.text)
    assert f"{said} removed." in words(removed.text)
    assert names(portfolio)[0] == "SGD"
    page = auth_client.get("/markets").text
    assert "/markets/SGD/hide" not in page
    assert "/markets/SGD/remove" not in page


# --- removing -----------------------------------------------------------------


def test_an_empty_market_is_removed_after_asking(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    asked = auth_client.get("/markets/TWD/remove")
    assert "Remove TWD?" in words(asked.text)
    assert len(names(portfolio)) == 4

    page = post(auth_client, "/markets/TWD/remove")

    assert "TWD removed." in words(page.text)
    assert names(portfolio) == ["SGD", "USD", "UK"]
    for path in ("/", "/holdings/SGD", "/transactions/new", "/instruments/new"):
        assert auth_client.get(path).status_code == 200, path
    assert auth_client.get("/holdings/TWD").status_code == 404


def test_a_market_with_records_cannot_be_removed(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    sentence = "USD cannot be removed: 1 instrument is recorded in it. Hide it instead."
    asked = auth_client.get("/markets/USD/remove")
    assert sentence in words(asked.text)
    assert "<button" not in asked.text.split("<main")[1].split("</main>")[0]

    page = post(auth_client, "/markets/USD/remove")

    assert sentence in words(page.text)
    assert "USD" in names(two_markets)


def test_an_archived_instrument_still_blocks_removal(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    gone = portfolio.instrument("Old Option", "TWD")
    portfolio.conn.execute("UPDATE instruments SET archived = 1 WHERE id = ?", (gone,))
    portfolio.conn.commit()

    page = post(auth_client, "/markets/TWD/remove")

    assert "1 instrument is recorded in it" in words(page.text)


def add_fund(portfolio: Portfolio, currency: str) -> None:
    portfolio.conn.execute(
        "INSERT INTO manual_holdings (name, currency, cost, current_value, as_of_date) "
        "VALUES ('Maple Note', ?, '1', '1', '2024-01-02')",
        (currency,),
    )
    portfolio.conn.commit()


def test_the_last_market_of_a_currency_other_holdings_are_in_stays(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, "TWD")

    page = post(auth_client, "/markets/TWD/remove")

    assert (
        "TWD cannot be removed: other holdings are kept in TWD, and no other "
        "market has that currency." in words(page.text)
    )
    assert "TWD" in names(portfolio)


def test_one_of_two_markets_of_that_currency_can_go(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, "USD")

    post(auth_client, "/markets/GBP/remove")

    assert "UK" not in names(portfolio)
    assert "US$" in words(auth_client.get("/other-assets").text)


def test_an_other_holding_does_not_follow_a_change_of_currency(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, "TWD")

    page = change(auth_client, "TWD", name="TWD", currency="JPY", symbol="¥")

    assert "other holdings are kept in TWD" in words(page.text)
    assert markets.list_markets(portfolio.conn)[3].currency == "TWD"


# --- a new market, from end to end --------------------------------------------


def _hkd_feed() -> FakeFeed:
    paid = today() - timedelta(days=30)
    return FakeFeed(
        {
            "0005.HK": Quote(
                "0005.HK",
                "Harbour Bank",
                "HKD",
                Decimal("60"),
                today(),
                (Payment(paid, Decimal("2")),),
            ),
            "HKDSGD=X": Quote("HKDSGD=X", "HKD/SGD", "SGD", Decimal("0.17"), today()),
        },
        closes={"HKDSGD=X": {paid: Decimal("0.16")}},
    )


def test_a_new_market_from_adding_it_to_the_summary(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    feed = _hkd_feed()
    app.extensions["feed"] = None  # saved unchecked, as with the feed off
    add(auth_client)
    code = code_of(portfolio, "HKD")
    post(
        auth_client,
        "/instruments/new",
        market=code,
        name="Harbour Bank",
        category="Dividend",
        ticker="0005.HK",
        unchecked_ticker="0005.HK",
    )
    instrument = portfolio.conn.execute("SELECT id FROM instruments").fetchone()[0]
    paid = today() - timedelta(days=30)
    portfolio.txn(instrument, "Buy", "100", "50", day="2024-01-02")
    portfolio.txn(instrument, "Div", "100", "2", day=paid.isoformat())

    # With no rate yet it is left out and said so, never counted at 1.
    text = words(auth_client.get("/").text)
    assert "There is no exchange rate for HK$" in text
    assert "S$ 5,000.00" not in text

    refresh_prices(portfolio.conn, feed, today(), "daily")

    assert "HKDSGD=X" in feed.calls
    text = words(auth_client.get("/").text)
    # 100 x HK$ 60 x 0.17 now; the dividend at its own day's 0.16.
    assert "HKD securities" in text
    assert "S$ 1,020.00" in text
    assert "S$ 32.00" in text
    assert "HK$ 1 = S$ 0.17" in text
    assert "HK$ 6,000.00" in words(auth_client.get(f"/holdings/{code}").text)


def test_a_trade_in_a_new_market_with_no_rate_asks_for_one(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(auth_client)
    code = code_of(portfolio, "HKD")

    page = post(
        auth_client,
        "/transactions/new",
        type="Buy",
        instrument_id="new",
        new_name="Harbour Bank",
        new_market=code,
        new_category="Growth",
        date="2024-08-01",
        units="1",
        price="1",
        cash_record="1",
    )

    assert page.status_code == 200
    assert "rate" in words(page.text).lower()
    count = portfolio.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    assert count == 0


def test_removing_a_market_ends_the_way_back_from_an_earlier_change(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.conn.execute(
        "INSERT INTO undo_entries (token, payload) VALUES ('t', '{}')"
    )
    portfolio.conn.commit()

    post(auth_client, "/markets/TWD/remove")

    found: sqlite3.Row = portfolio.conn.execute(
        "SELECT COUNT(*) FROM undo_entries"
    ).fetchone()
    assert found[0] == 0
