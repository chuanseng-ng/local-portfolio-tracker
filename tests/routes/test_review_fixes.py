"""Pricing and display rules across the pages. All figures here are invented."""

import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_instrument_form import confirmed
from tests.routes.test_summary_routes import statement, visible_text

from feed.base import Quote
from repository import instruments

YESTERDAY = (today() - timedelta(days=1)).isoformat()
DETAILS = {
    "category": "Growth",
    "sector": "",
    "ticker": "",
    "manual_price": "400",
    "annual_dividend_per_unit": "",
}


def long_date(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def split_today(portfolio: Portfolio, instrument_id: int) -> None:
    """10 units bought at 300, then a 4 for 1 split today."""
    portfolio.txn(instrument_id, "Buy", "10", "300")
    portfolio.txn(instrument_id, "Split", "0", "0", day=today().isoformat(), ratio="4")


@pytest.mark.parametrize(
    ("source", "options"),
    [
        ("feed", {"price": "400", "age_days": 1}),
        ("manual", {"manual": "400", "manual_age": 1}),
    ],
)
def test_a_price_from_before_a_split_is_adjusted(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    source: str,
    options: dict[str, str | int],
) -> None:
    held = portfolio.instrument("Northwind Tech", **options)  # type: ignore[arg-type]
    split_today(portfolio, held)
    for path in ("/holdings/SGD", f"/instruments/{held}", "/"):
        text = visible_text(auth_client.get(path).text)
        assert "S$ 4,000.00" in text, path
        assert "S$ 16,000.00" not in text, path
        assert "+33.33%" in text, path
    # A fresh feed price goes unnamed; a typed one is named first.
    named = (
        r'class="tag[^"]*">manual price</span>\s*<span ' if source == "manual" else ""
    )
    for path in ("/holdings/SGD", f"/instruments/{held}"):
        html = auth_client.get(path).text
        assert re.search(named + r'class="tag[^"]*">split-adjusted<', html), path
        assert ("manual price" in html.split('id="price"')[0]) == (
            source == "manual"
        ), path


def test_a_manual_price_without_a_date_is_current(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Northwind Tech", manual="400")
    portfolio.conn.execute("UPDATE instruments SET manual_price_date = NULL")
    portfolio.conn.commit()
    split_today(portfolio, held)
    text = visible_text(auth_client.get("/holdings/SGD").text)
    assert "S$ 16,000.00" in text
    assert "split-adjusted" not in text


def test_saving_a_new_manual_price_dates_it_today(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Northwind Tech", manual="400", manual_age=30)

    def saved_date() -> date | None:
        found = instruments.get(portfolio.conn, held)
        assert found
        return found.manual_price_date

    # Saving other details leaves the price as old as it was.
    url = f"/instruments/{held}"
    auth_client.post(url, data=DETAILS | sent() | {"sector": "Technology"})
    assert saved_date() == today() - timedelta(days=30)
    auth_client.post(url, data=DETAILS | sent() | {"manual_price": "101"})
    assert saved_date() == today()
    auth_client.post(url, data=DETAILS | sent() | {"manual_price": ""})
    assert saved_date() is None


def test_each_rate_shows_its_date(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    cobalt = portfolio.instrument("Cobalt Cloud", "USD", price="25")
    portfolio.txn(cobalt, "Buy", "10", "20")
    portfolio.rate("USD-SGD", "1.30", age_days=4)
    text = visible_text(auth_client.get("/").text)
    day = long_date(today() - timedelta(days=4))
    assert f"US$ 1 = S$ 1.30 (rate as of {day})" in text
    assert "exchange rate for" not in text.lower()


def test_an_old_rate_is_warned_about(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    cobalt = portfolio.instrument("Cobalt Cloud", "USD", price="25")
    portfolio.txn(cobalt, "Buy", "10", "20")
    portfolio.rate("USD-SGD", "1.30", age_days=5)
    text = visible_text(auth_client.get("/").text)
    day = long_date(today() - timedelta(days=5))
    assert f"The exchange rate for US$ is from {day}." in text


def test_the_uk_market_converts_at_the_dollar_rate(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    fund = portfolio.instrument("Albion Fund", "GBP", price="100")
    portfolio.txn(fund, "Buy", "1", "100")
    portfolio.rate("USD-SGD", "1.30")
    portfolio.rate("GBP-SGD", "1.70")
    text = visible_text(auth_client.get("/").text)
    assert "S$ 130.00" in text
    assert "S$ 170.00" not in text
    assert "US$ 1 = S$ 1.30" in text


@pytest.mark.parametrize("path", ["/", "/holdings/SGD"])
def test_value_cost_and_unrealised_agree_to_the_cent(
    auth_client: FlaskClient, portfolio: Portfolio, path: str
) -> None:
    held = portfolio.instrument("Orchid Bank", price="10.015")  # shown 10.02
    portfolio.txn(held, "Buy", "1", "10.004")  # shown 10.00
    html = auth_client.get(path).text
    who = "it" if path == "/" else "they"
    assert statement(html).endswith(
        f"That is S$ 0.02 more than {who} cost you, up 0.11%."
    )
    # The market's row on the summary, the holding's on its own page.
    row = "▲ +0.11%" if path == "/" else "▲ +S$ 0.02 +0.11%"
    assert row in visible_text(html)


def test_closed_rows_sort_by_the_realised_gain_they_show(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    open_one = portfolio.instrument("alpha", price="6")
    portfolio.txn(open_one, "Buy", "1", "1")  # unrealised 5
    sold = portfolio.instrument("Bravo")
    portfolio.txn(sold, "Buy", "1", "1")
    portfolio.txn(sold, "Sell", "1", "10", day="2024-02-02")  # realised 9
    html = auth_client.get("/holdings/SGD?closed=1&sort=gain").text
    table = html[html.index("<tbody") : html.index("</tbody>")]
    assert re.findall("alpha|Bravo", table) == ["Bravo", "alpha"]


def test_instrument_page_totals_include_fees(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank")
    portfolio.txn(held, "Buy", "100", "10", fees="7")
    portfolio.txn(held, "Sell", "50", "12", day="2024-02-02", fees="3")
    html = auth_client.get(f"/instruments/{held}").text
    figures = re.findall(
        r'class="row-figure">(.*?)</span>\s*<span class="row-d', html, re.S
    )
    # Money received has its "+"; money paid out is plain.
    assert [visible_text(f) for f in figures] == ["+S$ 597.00", "S$ 1,007.00"]


@pytest.mark.parametrize(("field", "limit"), [("sector", 40), ("ticker", 20)])
def test_instrument_details_are_capped(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    field: str,
    limit: int,
) -> None:
    held = portfolio.instrument("Orchid Bank")
    url = f"/instruments/{held}"
    refused = auth_client.post(url, data=DETAILS | sent() | {field: "x" * (limit + 1)})
    assert f"At most {limit} characters" in refused.text
    # A ticker that long must be one the feed knows, and is then confirmed.
    symbol = "X" * limit
    app.extensions["feed"].quotes[symbol] = Quote(
        symbol, "Orchid Bank", "SGD", Decimal(1), today()
    )
    data = DETAILS | sent() | {field: "x" * limit}
    if field == "ticker":
        data |= confirmed(symbol)
    assert auth_client.post(url, data=data).status_code == 302
    assert f'maxlength="{limit}"' in auth_client.get(url).text


@pytest.mark.parametrize(("field", "limit"), [("new_name", 80), ("remarks", 200)])
def test_transaction_text_is_capped(
    auth_client: FlaskClient, field: str, limit: int
) -> None:
    data = {
        "type": "Buy",
        "instrument_id": "new",
        "new_name": "Cobalt Cloud",
        "new_market": "USD",
        "new_category": "Growth",
        "date": YESTERDAY,
        "units": "1",
        "price": "1",
        # A refused form writes nothing, so the same id can be used again.
        "submission_id": "e" * 22,
    }
    url = "/transactions/new"
    refused = auth_client.post(url, data=data | {field: "x" * (limit + 1)})
    assert f"At most {limit} characters" in refused.text
    assert auth_client.post(url, data=data | {field: "x" * limit}).status_code == 302
    assert f'maxlength="{limit}"' in auth_client.get(url).text


def test_amount_inputs_are_marked_for_masking(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank", manual="3")
    portfolio.txn(held, "Buy", "1", "1")
    for path, names in (
        (f"/instruments/{held}", {"manual_price", "annual_dividend_per_unit"}),
        ("/transactions/new", {"price", "fees"}),
    ):
        html = auth_client.get(path).text
        marked = set()
        for tag in re.findall(r"<input\b[^>]*>", html, re.S):
            if "amount-input" in tag:
                marked.add(re.findall(r'name="([^"]+)"', tag)[0])
        assert marked == names, path


def test_manual_price_keeps_its_exact_value(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank", manual="3", manual_age=2)
    data = DETAILS | sent() | {"manual_price": "3.00"}
    auth_client.post(f"/instruments/{held}", data=data)
    found = instruments.get(portfolio.conn, held)
    assert found
    assert found.manual_price == Decimal(3)
    assert found.manual_price_date == today() - timedelta(days=2)
