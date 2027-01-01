"""The holdings pages. All figures here are invented."""

import re

import pytest
from flask.testing import FlaskClient
from tests.routes.conftest import Portfolio
from tests.routes.test_summary_routes import visible_text


def test_holdings_shows_each_position(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    text = visible_text(auth_client.get("/holdings/SGD").text)
    assert "All amounts in S$" in text
    assert "Orchid Bank" in text
    assert "100 units" in text
    assert "S$ 10.00" in text  # average cost
    assert "S$ 12.00" in text  # last price
    assert "▲ +S$ 200.00 +20.00%" in text
    assert "Cobalt Cloud" not in text


def test_holdings_hides_closed_by_default(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    sold = two_markets.instrument("Tembusu Logistics", price="2")
    two_markets.txn(sold, "Buy", "5", "1")
    two_markets.txn(sold, "Sell", "5", "3", day="2024-02-02")
    page = auth_client.get("/holdings/SGD").text
    assert "Tembusu Logistics" not in page
    assert "Show closed (1)" in page
    shown = auth_client.get("/holdings/SGD?closed=1").text
    assert "Tembusu Logistics" in shown
    assert "▲ +S$ 10.00" in visible_text(shown)  # realised
    assert "Hide closed" in shown


def test_holdings_with_only_closed_positions_says_so(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    sold = portfolio.instrument("Tembusu Logistics")
    portfolio.txn(sold, "Buy", "5", "1")
    portfolio.txn(sold, "Sell", "5", "3", day="2024-02-02")
    text = visible_text(auth_client.get("/holdings/SGD").text)
    assert "Every position here is closed" in text
    assert "no price" not in text


def test_holdings_tags(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    for name, options in (
        ("Typed", {"manual": "3"}),
        ("Old", {"price": "2", "age_days": 9}),
        ("Bare", {}),
    ):
        held = portfolio.instrument(name, **options)
        portfolio.txn(held, "Buy", "1", "1")
    html = auth_client.get("/holdings/SGD").text
    for tag in ("manual", "stale", "no price"):
        assert re.search(rf'class="tag[^"]*">{tag}<', html), tag


def test_holdings_labels_currency(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    html = auth_client.get("/holdings/USD").text
    text = visible_text(html)
    assert "All amounts in US$" in text
    assert "US$ 250.00" in text
    assert "S$ 325.00" not in text
    # Every "$" is part of a labelled currency.
    assert not re.search(r"(?<!US)(?<!S)(?<!NT)\$", text)


@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        ("", ["alpha", "Bravo", "Charlie"]),
        ("name", ["alpha", "Bravo", "Charlie"]),
        ("value", ["Bravo", "alpha", "Charlie"]),  # unpriced goes last
        ("gain", ["Bravo", "alpha", "Charlie"]),  # Bravo gains 7, alpha 4
        ("nonsense", ["alpha", "Bravo", "Charlie"]),
    ],
)
def test_holdings_sorting(
    auth_client: FlaskClient, portfolio: Portfolio, sort: str, expected: list[str]
) -> None:
    for name, price, cost in (
        ("Charlie", None, "1"),
        ("Bravo", "9", "2"),
        ("alpha", "5", "1"),
    ):
        held = portfolio.instrument(name, price=price)
        portfolio.txn(held, "Buy", "1", cost)
    html = auth_client.get(f"/holdings/SGD?sort={sort}").text
    table = html[html.index("<tbody") : html.index("</tbody>")]
    assert re.findall("alpha|Bravo|Charlie", table) == expected


def test_unknown_market_is_404(auth_client: FlaskClient) -> None:
    assert auth_client.get("/holdings/XXX").status_code == 404


def test_holdings_needs_login(client: FlaskClient) -> None:
    assert client.get("/holdings/SGD").headers["Location"].startswith("/login")
