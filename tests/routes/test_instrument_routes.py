"""The instrument page. All figures here are invented."""

import re
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_instrument_form import confirmed
from tests.routes.test_summary_routes import visible_text

from feed.base import Quote
from repository import instruments

DETAILS = {
    "category": "Dividend",
    "sector": " Financials ",
    "ticker": "ORCB.DEMO",
    "manual_price": "13.5",
    "annual_dividend_per_unit": "0.6",
}


@pytest.fixture
def orchid(portfolio: Portfolio) -> int:
    new_id = portfolio.instrument("Orchid Bank", price="12", dividend="0.4")
    portfolio.txn(new_id, "Buy", "100", "10")
    portfolio.txn(new_id, "Div", "100", "0.5", day="2024-06-01")
    portfolio.txn(new_id, "Sell", "20", "11", day="2024-07-01")
    return new_id


def test_instrument_page_shows_position_and_transactions(
    auth_client: FlaskClient, orchid: int
) -> None:
    text = visible_text(auth_client.get(f"/instruments/{orchid}").text)
    assert "Orchid Bank" in text
    assert "Units 80" in text
    assert "Average cost S$ 10.00" in text
    assert "Cost S$ 800.00" in text
    assert "S$ 960.00" in text  # market value
    assert "▲ +S$ 160.00 (+20.00%)" in text
    assert "Realised gain ▲ +S$ 20.00" in text
    assert "Dividends collected S$ 50.00" in text
    assert "Yield on cost 4.00%" in text
    # Newest first, each with its money total.
    assert re.search(r"1 Jul 2024.*1 Jun 2024.*2 Jan 2024", text)
    assert "S$ 220.00" in text
    assert "S$ 1,000.00" in text


def test_split_is_listed_with_its_ratio(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    portfolio.txn(orchid, "Split", "0", "0", day="2024-08-01", ratio="4")
    text = visible_text(auth_client.get(f"/instruments/{orchid}").text)
    assert "Units 320" in text
    assert "Ratio 4" in text


def test_edit_instrument_details_saves_manual_price(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    # The new ticker is looked up, and saved once it has been confirmed.
    app.extensions["feed"].quotes["ORCB.DEMO"] = Quote(
        "ORCB.DEMO", "Orchid Bank", "SGD", Decimal(13), today()
    )
    data = DETAILS | sent() | confirmed("ORCB.DEMO")
    response = auth_client.post(f"/instruments/{orchid}", data=data)
    assert response.status_code == 302
    assert response.headers["Location"] == f"/instruments/{orchid}"
    saved = instruments.get(portfolio.conn, orchid)
    assert saved
    assert saved.manual_price == Decimal("13.5")
    assert saved.annual_dividend_per_unit == Decimal("0.6")
    assert (saved.category, saved.sector) == ("Dividend", "Financials")
    page = auth_client.get(f"/instruments/{orchid}").text
    assert "Details saved" in page
    assert "S$ 13.50" in page
    assert re.search(r'class="tag[^"]*">manual price<', page)


def test_blank_fields_clear_the_details(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    blank = {key: "" for key in DETAILS} | {"category": "Growth"}
    response = auth_client.post(f"/instruments/{orchid}", data=blank | sent())
    assert response.status_code == 302
    saved = instruments.get(portfolio.conn, orchid)
    assert saved
    assert (saved.manual_price, saved.annual_dividend_per_unit) == (None, None)
    assert (saved.sector, saved.ticker) == (None, None)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("manual_price", "0", "Must be more than 0"),
        ("manual_price", "abc", "Enter a number"),
        ("manual_price", "1.1234567", "At most 6 decimal places"),
        ("annual_dividend_per_unit", "-1", "Must be 0 or more"),
        ("category", "Gold", "Choose a category"),
    ],
)
def test_bad_details_are_refused_and_kept(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    orchid: int,
    field: str,
    value: str,
    message: str,
) -> None:
    before = instruments.get(portfolio.conn, orchid)
    data = DETAILS | sent() | {field: value}
    response = auth_client.post(f"/instruments/{orchid}", data=data)
    assert response.status_code == 200
    assert message in response.text
    assert "ORCB.DEMO" in response.text
    if field != "category":
        assert f'value="{value}"' in response.text
    assert instruments.get(portfolio.conn, orchid) == before


def test_unknown_instrument_is_404(auth_client: FlaskClient) -> None:
    assert auth_client.get("/instruments/99").status_code == 404
    assert auth_client.post("/instruments/99", data=DETAILS).status_code == 404


def test_editing_needs_a_csrf_token(csrf_app: Flask) -> None:
    response = csrf_app.test_client().post("/instruments/1", data=DETAILS)
    assert response.status_code == 400


def test_gain_markup_has_arrow_and_sign(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    for name, price, markup, text in (
        ("Up", "2", "gain", "▲ +S$ 10.00 (+100.00%)"),
        ("Down", "0.5", "loss", "▼ −S$ 5.00 (−50.00%)"),
        ("Level", "1", "flat", "S$ 0.00 (0.00%)"),
    ):
        held = portfolio.instrument(name, price=price)
        portfolio.txn(held, "Buy", "10", "1")
        html = auth_client.get(f"/instruments/{held}").text
        assert re.search(rf'class="figure-change {markup}[ "]', html), name
        assert text in visible_text(html)
