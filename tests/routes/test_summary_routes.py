"""The summary page. All figures here are invented."""

import json
import re
from datetime import timedelta
from typing import Any

import pytest
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio


def visible_text(html: str) -> str:
    """The page's words, without tags, single-spaced."""
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def chart_data(html: str) -> Any:
    match = re.search(
        r'<script type="application/json"[^>]*>(.*?)</script>', html, re.S
    )
    assert match
    return json.loads(match[1])


def test_summary_shows_bucket_totals(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    response = auth_client.get("/")
    assert response.status_code == 200
    text = visible_text(response.text)
    assert "S$ 1,525.00" in text  # value
    assert "▲ +S$ 265.00 +21.03%" in text  # against a cost of S$ 1,260.00
    assert "SGD securities" in text
    assert "S$ 1,200.00" in text
    assert "78.69%" in text
    assert "USD securities" in text
    assert "S$ 325.00" in text
    assert "▲ +S$ 65.00 +25.00%" in text
    assert "Dividends collected S$ 50.00" in text
    assert "Expected yearly dividends S$ 40.00" in text
    assert "Yield on cost 3.17%" in text
    assert "US$ 1 = S$ 1.30" in text
    assert 'href="/holdings/USD"' in response.text
    assert "TWD securities" not in text


def test_summary_chart_data_is_strings(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    html = auth_client.get("/").text
    assert chart_data(html) == [
        {"label": "SGD securities", "slot": 1, "value": "1200", "share": "78.69%"},
        {"label": "USD securities", "slot": 2, "value": "325.00", "share": "21.31%"},
    ]
    assert "vendor/chartjs/chart.umd.js" in html
    assert "js/charts.js" in html


def test_summary_flags_unpriced_holdings(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    quay = two_markets.instrument("Old Quay", dividend="1")
    two_markets.txn(quay, "Buy", "500", "2")
    text = visible_text(auth_client.get("/").text)
    assert "1 holding has no price and is left out of totals" in text
    assert "S$ 1,525.00" in text
    assert "Yield on cost 3.17%" in text


def test_summary_stale_banner(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    for name, age in (("Older", 12), ("Old", 5), ("Recent", 4)):
        held = portfolio.instrument(name, price="2", age_days=age)
        portfolio.txn(held, "Buy", "1", "1")
    oldest = today() - timedelta(days=12)
    text = visible_text(auth_client.get("/").text)
    assert f"2 prices stale since {oldest.day} {oldest:%b %Y}" in text
    assert "no price" not in text


def test_closed_and_manual_holdings_are_never_stale(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    sold = portfolio.instrument("Sold", price="2", age_days=30)
    portfolio.txn(sold, "Buy", "1", "1")
    portfolio.txn(sold, "Sell", "1", "2", day="2024-02-02")
    typed = portfolio.instrument("Typed", price="2", age_days=30, manual="3")
    portfolio.txn(typed, "Buy", "1", "1")
    assert "stale" not in visible_text(auth_client.get("/").text)


def test_missing_exchange_rate_leaves_the_market_out_and_says_so(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank", price="12")
    portfolio.txn(orchid, "Buy", "100", "10")
    cobalt = portfolio.instrument("Cobalt Cloud", "USD", price="25")
    portfolio.txn(cobalt, "Buy", "10", "20")
    html = auth_client.get("/").text
    text = visible_text(html)
    assert "No exchange rate for US$: USD securities is left out of totals" in text
    assert "S$ 1,200.00" in text
    assert [row["label"] for row in chart_data(html)] == ["SGD securities"]


def test_amounts_are_marked_for_hiding(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    html = auth_client.get("/").text
    # No money figure sits outside the wrapper that the toggle masks.
    outside = re.sub(r'<span class="amount-value">[^<]*</span>', "", html)
    outside = re.sub(r"<script.*?</script>", "", outside, flags=re.S)
    assert not re.search(r"S\$\s*[0-9]", outside.replace("US$ 1 = S$ 1.30", ""))
    assert "js/hide_amounts.js" in html


@pytest.mark.parametrize("path", ["/", "/holdings/SGD", "/transactions"])
def test_pages_render_with_empty_database(auth_client: FlaskClient, path: str) -> None:
    response = auth_client.get(path)
    assert response.status_code == 200
    assert "No transactions yet" in response.text
    assert 'href="/transactions/new"' in response.text
