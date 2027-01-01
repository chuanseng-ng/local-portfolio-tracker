"""The summary page. All figures here are invented."""

import re
from datetime import timedelta

import pytest
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio


def visible_text(html: str) -> str:
    """The page's words, without tags, single-spaced."""
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def statement(html: str) -> str:
    """The sentence a page opens with, as it reads."""
    found = re.search(r'<p class="statement">(.*?)</p>', html, re.S)
    assert found, "no statement"
    return " ".join(re.sub(r"<[^>]+>", "", found[1]).split())


def rects(html: str) -> list[list[tuple[str, str, str]]]:
    """(class, x, width) of each rect, bar by bar."""
    bars = re.findall(r'<svg class="bar-drawing".*?</svg>', html, re.S)
    return [
        re.findall(r'<rect class="([\w-]+)" x="([^"]+)" y="[^"]+" width="([^"]+)"', bar)
        for bar in bars
    ]


def test_summary_shows_bucket_totals(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    response = auth_client.get("/")
    assert response.status_code == 200
    text = visible_text(response.text)
    assert "S$ 1,525.00" in text  # value
    assert "SGD securities" in text
    assert "S$ 1,200.00" in text
    assert "78.69% of total" in text
    assert "USD securities" in text
    assert "S$ 325.00" in text
    assert "▲ +25.00%" in text  # USD, against its cost
    assert "Dividends collected S$ 50.00" in text
    assert "Expected yearly dividends S$ 40.00" in text
    assert "Yield on cost 3.17%" in text
    assert "US$ 1 = S$ 1.30" in text
    assert 'href="/holdings/USD"' in response.text
    assert "TWD securities" not in text


def test_the_summary_opens_with_a_sentence_about_a_gain(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    html = auth_client.get("/").text
    # Against a cost of S$ 1,260.00.
    assert statement(html) == (
        "You hold S$ 1,525.00. That is S$ 265.00 more than it cost you, up 21.03%."
    )
    assert html.count('<strong class="gain">') == 2


def test_the_statement_says_less_for_a_loss(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank", price="0.5")
    portfolio.txn(held, "Buy", "100", "1")
    html = auth_client.get("/").text
    assert statement(html) == (
        "You hold S$ 50.00. That is S$ 50.00 less than it cost you, down 50.00%."
    )
    assert '<strong class="loss">' in html
    assert "▼ −50.00%" in visible_text(html)


def test_the_statement_when_value_equals_cost(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank", price="1")
    portfolio.txn(held, "Buy", "10", "1")
    assert statement(auth_client.get("/").text) == (
        "You hold S$ 10.00. That is what it cost you."
    )


def test_the_statement_with_nothing_priced_or_nothing_held(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank")
    portfolio.txn(held, "Buy", "10", "1")
    assert statement(auth_client.get("/").text) == (
        "None of your holdings has a price yet, so there is no total to show."
    )
    portfolio.txn(held, "Sell", "10", "2", day="2024-02-01")
    assert statement(auth_client.get("/").text) == "You hold nothing at the moment."


def test_each_market_has_a_bar_on_one_scale_with_a_text_equivalent(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    html = auth_client.get("/").text
    # The longest figure, S$ 1,200.00, is the full width.
    assert rects(html) == [
        [("bar-ink", "0", "83.33%"), ("bar-gain", "83.33%", "16.67%")],
        [("bar-ink", "0", "21.67%"), ("bar-gain", "21.67%", "5.41%")],
    ]
    text = visible_text(html)
    assert "cost S$ 1,000.00 , worth S$ 1,200.00" in text
    assert "cost S$ 260.00 , worth S$ 325.00" in text
    assert "What you put in" in text
    assert "What is lost" not in text
    assert "chart" not in html.lower()
    assert "<canvas" not in html
    assert "style=" not in html


def test_a_losing_bar_is_hatched_and_named_in_the_key(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank", price="0.6")
    portfolio.txn(held, "Buy", "100", "1")
    html = auth_client.get("/").text
    assert rects(html) == [
        [("bar-ink", "0", "60.00%"), ("bar-loss", "60.00%", "40.00%")]
    ]
    assert "What is lost" in visible_text(html)
    assert 'id="hatch"' in html


def test_summary_flags_unpriced_holdings(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    quay = two_markets.instrument("Old Quay", dividend="1")
    two_markets.txn(quay, "Buy", "500", "2")
    text = visible_text(auth_client.get("/").text)
    assert "1 holding has no price and is left out." in text
    assert "S$ 1,525.00" in text
    assert "Yield on cost 3.17%" in text


def test_summary_stale_banner(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    for name, age in (("Older", 12), ("Old", 5), ("Recent", 4)):
        held = portfolio.instrument(name, price="2", age_days=age)
        portfolio.txn(held, "Buy", "1", "1")
    oldest = today() - timedelta(days=12)
    text = visible_text(auth_client.get("/").text)
    day = f"{oldest.day} {oldest:%b %Y}"
    assert f"2 prices are out of date. The oldest is from {day}." in text
    assert "no price" not in text


def test_one_stale_price_is_one_sentence(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Old", price="2", age_days=10)
    portfolio.txn(held, "Buy", "1", "1")
    day = today() - timedelta(days=10)
    text = visible_text(auth_client.get("/").text)
    assert f"1 price is from {day.day} {day:%b %Y}." in text


def test_closed_and_manual_holdings_are_never_stale(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    sold = portfolio.instrument("Sold", price="2", age_days=30)
    portfolio.txn(sold, "Buy", "1", "1")
    portfolio.txn(sold, "Sell", "1", "2", day="2024-02-02")
    typed = portfolio.instrument("Typed", price="2", age_days=30, manual="3")
    portfolio.txn(typed, "Buy", "1", "1")
    text = visible_text(auth_client.get("/").text)
    assert "price is from" not in text
    assert "out of date" not in text


def test_missing_exchange_rate_leaves_the_market_out_and_says_so(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank", price="12")
    portfolio.txn(orchid, "Buy", "100", "10")
    cobalt = portfolio.instrument("Cobalt Cloud", "USD", price="25")
    portfolio.txn(cobalt, "Buy", "10", "20")
    html = auth_client.get("/").text
    text = visible_text(html)
    assert (
        "There is no exchange rate for US$, "
        "so USD securities are left out of the total."
    ) in text
    assert "S$ 1,200.00" in text
    assert len(rects(html)) == 1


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
    assert "Nothing recorded" in response.text
    assert 'href="/transactions/new"' in response.text


def test_the_empty_summary_says_what_to_do(auth_client: FlaskClient) -> None:
    assert statement(auth_client.get("/").text) == (
        "Nothing recorded yet. Add your first buy to start the ledger."
    )
