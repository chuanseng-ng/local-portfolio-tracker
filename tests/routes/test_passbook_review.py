"""Faults found in review of the passbook pages. All figures here are invented."""

import re

import pytest
from flask.testing import FlaskClient
from tests.routes.conftest import Portfolio
from tests.routes.test_summary_routes import rects, statement, visible_text


def market_row(html: str, code: str) -> str:
    found = re.search(
        rf'<a class="market-row" href="/holdings/{code}">(.*?)</a>', html, re.S
    )
    assert found, code
    return found[1]


def bar_key(html: str) -> list[str]:
    """The words of each key on the page."""
    keys = re.findall(r'<p class="bar-key[^"]*">(.*?)</p>', html, re.S)
    return [visible_text(key) for key in keys]


# --- a market with nothing priced -------------------------------------------


def test_a_market_with_no_price_at_all_draws_its_real_cost(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    for name in ("Orchid Bank", "Old Quay"):
        portfolio.txn(portfolio.instrument(name), "Buy", "10", "1")
    html = auth_client.get("/").text
    assert rects(html) == [[("bar-ink", "0", "100.00%")]]
    row = visible_text(market_row(html, "SGD"))
    assert "cost S$ 20.00 , no price" in row
    assert "of total" not in row
    assert "–" not in row
    # The statement and the income lines still leave them out.
    assert statement(html).startswith("None of your holdings has a price yet")
    assert "Yield on cost –" in visible_text(html)


def test_an_unpriced_market_beside_a_priced_one_is_on_the_same_scale(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    held = two_markets.instrument("Harbour Units", "GBP")
    two_markets.txn(held, "Buy", "100", "24")
    html = auth_client.get("/").text
    row = visible_text(market_row(html, "GBP"))
    # UK holdings are held in US$: cost US$ 2,400 is S$ 3,120.00 at the fixture's
    # rate, the longest bar on the page.
    assert "cost S$ 3,120.00 , no price" in row
    assert "of total" not in row
    assert "S$ 1,525.00" in statement(html)
    assert [("bar-ink", "0", "100.00%")] in rects(html)


def test_a_part_priced_market_keeps_its_priced_bar(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    quay = two_markets.instrument("Old Quay")
    two_markets.txn(quay, "Buy", "500", "2")
    row = visible_text(market_row(auth_client.get("/").text, "SGD"))
    assert "cost S$ 1,000.00 , worth S$ 1,200.00" in row
    assert "of total, 1 without a price" in row


# --- shares that cost nothing -----------------------------------------------


@pytest.fixture
def gifted(portfolio: Portfolio) -> Portfolio:
    held = portfolio.instrument("Orchid Bank", price="3")
    portfolio.txn(held, "Buy", "10", "0")
    return portfolio


def test_shares_that_cost_nothing_are_still_held(
    auth_client: FlaskClient, gifted: Portfolio
) -> None:
    assert statement(auth_client.get("/").text) == (
        "You hold S$ 30.00. That is S$ 30.00 more than it cost you."
    )
    assert statement(auth_client.get("/holdings/SGD").text) == (
        "Your SGD holdings are worth S$ 30.00. "
        "That is S$ 30.00 more than they cost you."
    )


def test_shares_that_cost_nothing_beside_unpriced_ones_have_a_value(
    auth_client: FlaskClient, gifted: Portfolio
) -> None:
    gifted.txn(gifted.instrument("Old Quay"), "Buy", "10", "1")
    html = auth_client.get("/").text
    assert statement(html).startswith("You hold S$ 30.00.")
    row = visible_text(market_row(html, "SGD"))
    assert "worth S$ 30.00" in row
    assert "1 without a price" in row


# --- the key ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("prices", "words"),
    [
        (("2",), "What you put in Gain"),
        (("0.5",), "What you put in Loss"),
        (("2", "0.5"), "What you put in Gain Loss"),
        (("1",), "What you put in"),
    ],
)
def test_the_key_names_only_what_the_bars_show(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    prices: tuple[str, ...],
    words: str,
) -> None:
    for number, price in enumerate(prices):
        # Markets apart, so that each has its own bar on the summary.
        code = ("SGD", "USD")[number]
        held = portfolio.instrument(f"Held {number}", code, price=price)
        portfolio.txn(held, "Buy", "10", "1")
    portfolio.rate("USD-SGD", "1.30")
    assert bar_key(auth_client.get("/").text) == [words]
    one = "What you put in" + {"2": " Gain", "0.5": " Loss", "1": ""}[prices[0]]
    assert bar_key(auth_client.get("/holdings/SGD").text) == [one]


def test_a_page_of_closed_positions_has_no_key(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank", price="2")
    portfolio.txn(held, "Buy", "10", "1")
    portfolio.txn(held, "Sell", "10", "2", day="2024-02-01")
    assert bar_key(auth_client.get("/holdings/SGD?closed=1").text) == []


# --- amount and percentage on one line --------------------------------------


def test_a_percentage_beside_its_amount_is_in_parentheses(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank", price="0.5")
    portfolio.txn(held, "Buy", "100", "1")
    html = auth_client.get("/holdings/SGD").text
    rows = html[html.index('class="holding-list') : html.index("<table")]
    assert "▼ −S$ 50.00 (−50.00%)" in visible_text(rows)
    # The table stacks the two, so needs no parentheses.
    table = visible_text(html[html.index("<tbody") : html.index("</tbody>")])
    assert "▼ −S$ 50.00 −50.00%" in table
    instrument = visible_text(auth_client.get(f"/instruments/{held}").text)
    assert "▼ −S$ 50.00 (−50.00%)" in instrument


# --- transaction sentences --------------------------------------------------


def test_the_first_line_is_short_and_the_price_is_on_the_second(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank")
    portfolio.txn(held, "Buy", "100", "2", day="2024-01-02")
    portfolio.txn(held, "Sell", "10", "3", day="2024-02-02")
    portfolio.txn(held, "Div", "90", "1.6", day="2024-03-02")
    portfolio.txn(held, "Split", "0", "0", day="2024-04-02", ratio="2")
    html = auth_client.get("/transactions").text
    entries = [
        visible_text(found)
        for found in re.findall(r'<span class="entry">(.*?)</span>\s*<span', html, re.S)
    ]
    assert entries == [
        "Split Orchid Bank",
        "Div 90 Orchid Bank",
        "Sell 10 Orchid Bank",
        "Buy 100 Orchid Bank",
    ]
    details = [
        visible_text(found)
        for found in re.findall(r'<span class="row-detail">(.*?)</a>', html, re.S)
    ]
    assert [d.split(" Fees")[0] for d in details] == [
        "2 for 1",
        "at S$ 1.60 each",
        "at S$ 3.00",
        "at S$ 2.00",
    ]


# --- where you are ----------------------------------------------------------


def current(html: str, nav_class: str) -> list[str]:
    nav = html.split(f'class="{nav_class}', 1)[1].split("</nav>")[0]
    return re.findall(r'aria-current="page">([^<]+)<', nav)


def test_instrument_and_edit_pages_say_where_you_are(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    instrument = auth_client.get("/instruments/1").text
    assert current(instrument, "bottom-nav") == ["Holdings"]
    assert current(instrument, "top-nav") == ["Holdings"]
    for path in ("/transactions/new", "/transactions/1/edit"):
        html = auth_client.get(path).text
        assert current(html, "bottom-nav") == ["Add"], path
        assert current(html, "top-nav") == [], path


# --- an error is said once, by its field ------------------------------------


def test_an_oversale_is_refused_once_by_the_units_field(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank")
    portfolio.txn(held, "Buy", "10", "1")
    sale = {
        "submission_id": "a-fresh-form-id-0001",
        "type": "Sell",
        "instrument_id": str(held),
        "date": "2024-03-01",
        "units": "11",
        "price": "2",
        "fees": "",
        "remarks": "",
    }
    html = auth_client.post("/transactions/new", data=sale).text
    assert html.count("You hold 10 on this date. You cannot sell 11.") == 1
    error = re.search(r'<div[^>]*id="units-error"[^>]*>', html)
    assert error
    assert 'role="alert"' in error[0]
    field = re.search(r'<input[^>]*id="units"[^>]*>', html, re.S)
    assert field
    assert 'aria-describedby="units-error"' in field[0]
    assert "autofocus" in field[0]
    assert html.count("autofocus") == 1


def test_only_the_first_invalid_field_takes_focus(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank")
    form = {
        "submission_id": "a-fresh-form-id-0002",
        "type": "Buy",
        "instrument_id": str(held),
        "date": "2024-03-01",
        "units": "1",
        "price": "x",
        "fees": "y",
        "remarks": "",
    }
    html = auth_client.post("/transactions/new", data=form).text
    focused = re.findall(r"<(?:input|select)[^>]*\sautofocus[^>]*>", html, re.S)
    assert len(focused) == 1
    assert 'id="price"' in focused[0]
