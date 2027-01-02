"""Dividends and realised gains at the rate of their own day, on the pages.
All figures invented."""

import datetime as dt
import re
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.routes.conftest import Portfolio
from tests.routes.test_history_routes import dividend_part, row, words
from tests.routes.test_summary_routes import visible_text

from repository import prices

D = Decimal
LATEST = dt.date(2026, 12, 30)
AMOUNT = re.compile(r'<span class="amount-value">([^<]*)</span>')
YEARLY_NOTE = (
    "Each foreign dividend and sale is converted to S$ at the exchange rate of "
    "its own day, or the last one in the week before. A realised gain is the "
    "gain in its own currency, converted: what the currency itself gained or "
    "lost is not in it."
)
HISTORY_NOTE = (
    "Foreign dividends are converted at the exchange rate of the day paid, or the "
    "last one on file in the week before."
)
LOOKS = " Refreshing prices looks for the missing rates."


def one_missing(rate: str) -> str:
    return (
        "1 entry has no exchange rate on file for its day, so it is converted at "
        f"the latest rate: {rate}."
    )


def many_missing(count: int, rate: str) -> str:
    return (
        f"{count} entries have no exchange rate on file for their day, so they "
        f"are converted at the latest rate: {rate}."
    )


US = "US$ 1 = S$ 1.30 (rate as of 30 Dec 2026)"


def rate(portfolio: Portfolio, day: str, value: str, pair: str = "USD-SGD") -> None:
    prices.set_rate(portfolio.conn, pair, dt.date.fromisoformat(day), D(value))
    portfolio.conn.commit()


def get(client: FlaskClient, url: str) -> str:
    response = client.get(url)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def part(html: str, name: str) -> str:
    found = re.search(
        rf'<section[^>]*aria-labelledby="{name}-title".*?</section>', html, re.S
    )
    assert found, name
    return found[0]


@pytest.fixture
def two_rates(portfolio: Portfolio) -> Portfolio:
    """Cost US$ 10 a unit. 2025: a dividend of US$ 100 at 1.40 and a gain of
    US$ 50 at 1.35. 2026: a dividend of US$ 10 at 1.32."""
    cobalt = portfolio.instrument("Cobalt Cloud", "USD", price="25")
    portfolio.txn(cobalt, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(cobalt, "Div", "100", "1", day="2025-03-03")
    portfolio.txn(cobalt, "Sell", "10", "15", day="2025-09-08")
    portfolio.txn(cobalt, "Div", "100", "0.1", day="2026-02-02")
    rate(portfolio, "2025-03-03", "1.40")
    rate(portfolio, "2025-09-05", "1.35")  # the Friday before the Monday sale
    rate(portfolio, "2026-02-02", "1.32")
    rate(portfolio, LATEST.isoformat(), "1.30")
    return portfolio


def add_fallback(portfolio: Portfolio, *days: str) -> None:
    """Dividends of US$ 7 on days no rate is on file for."""
    ibis = portfolio.instrument("Ibis Yard", "USD", price="5")
    portfolio.txn(ibis, "Buy", "7", "4", day="2024-01-02")
    for day in days:
        portfolio.txn(ibis, "Div", "7", "1", day=day)


def test_each_year_uses_the_rate_of_each_day(
    auth_client: FlaskClient, two_rates: Portfolio
) -> None:
    html = get(auth_client, "/yearly")
    assert AMOUNT.findall(part(html, "2025"))[:2] == ["S$ 140.00", "+S$ 67.50"]
    assert AMOUNT.findall(part(html, "2026"))[0] == "S$ 13.20"
    assert AMOUNT.findall(part(html, "all-years")) == ["S$ 153.20", "+S$ 67.50"]
    text = words(html)
    assert YEARLY_NOTE in text
    assert "no exchange rate on file" not in text
    assert "latest rate used" not in text
    assert "rate as of" not in text


def test_value_and_cost_stay_at_the_latest_rate(
    auth_client: FlaskClient, two_rates: Portfolio
) -> None:
    text = visible_text(get(auth_client, "/"))
    assert "S$ 2,925.00" in text  # 90 units at US$ 25, at 1.30
    assert "S$ 1,170.00" in text  # their cost of US$ 900, at 1.30
    assert "S$ 153.20" in text
    assert "S$ 67.50" in text
    assert (
        "Value, cost and expected dividends in foreign currencies are converted "
        "to S$ at the latest rate: US$ 1 = S$ 1.30 (rate as of 30 Dec 2026). "
        "Realised gain and dividends collected use the rate of each day."
        in words(get(auth_client, "/"))
    )


@pytest.mark.parametrize(
    ("days", "said", "year_total"),
    [
        (["2024-05-06"], one_missing(US), "S$ 9.10"),
        (["2024-05-06", "2024-08-06"], many_missing(2, US), "S$ 18.20"),
    ],
)
def test_a_fallback_is_said_with_its_count(
    auth_client: FlaskClient,
    two_rates: Portfolio,
    days: list[str],
    said: str,
    year_total: str,
) -> None:
    add_fallback(two_rates, *days)
    html = get(auth_client, "/yearly")
    assert said + LOOKS in words(html)
    assert "latest rate used" in visible_text(part(html, "2024"))
    assert "latest rate used" not in visible_text(part(html, "2025"))
    assert AMOUNT.findall(part(html, "2024"))[0] == year_total
    row(two_rates, "2027-01-02", "1", "1")
    history = words(get(auth_client, "/history?range=all"))
    assert f"{HISTORY_NOTE} {said}{LOOKS}" in history
    assert "use the rate of each day where it is on file." in words(
        get(auth_client, "/")
    )


def test_with_the_feed_off_nothing_is_said_of_refreshing(
    app: Flask, auth_client: FlaskClient, two_rates: Portfolio
) -> None:
    add_fallback(two_rates, "2024-05-06")
    row(two_rates, "2027-01-02", "1", "1")
    app.extensions["feed"] = None
    for url in ("/yearly", "/history?range=all"):
        text = words(get(auth_client, url))
        assert one_missing(US) in text
        assert "Refreshing prices looks" not in text


def test_once_the_years_are_asked_the_pages_say_the_feed_had_no_rate(
    auth_client: FlaskClient, two_rates: Portfolio
) -> None:
    add_fallback(two_rates, "2024-05-06", "2024-08-06")
    row(two_rates, "2027-01-02", "1", "1")
    prices.set_year_asked(two_rates.conn, "USD-SGD", 2024, dt.date(2027, 1, 2))
    two_rates.conn.commit()
    said = many_missing(2, US)
    none = (
        " The price feed had no rate for those days, and the app looks again "
        "after a week."
    )
    for url in ("/yearly", "/history?range=all"):
        text = words(get(auth_client, url))
        assert said + none in text
        assert "Refreshing prices looks" not in text


def test_one_entry_the_feed_had_nothing_for(
    auth_client: FlaskClient, two_rates: Portfolio
) -> None:
    add_fallback(two_rates, "2024-05-06")
    prices.set_year_asked(two_rates.conn, "USD-SGD", 2024, dt.date(2027, 1, 2))
    two_rates.conn.commit()
    assert (
        one_missing(US) + " The price feed had no rate for that day, and the app "
        "looks again after a week." in words(get(auth_client, "/yearly"))
    )


def test_summary_yearly_and_history_agree_with_mixed_rates_and_a_fallback(
    auth_client: FlaskClient, two_rates: Portfolio
) -> None:
    add_fallback(two_rates, "2024-05-06")
    fund = two_rates.instrument("Meridian Fund", "GBP", price="1.2")
    two_rates.txn(fund, "Buy", "3000", "1", day="2023-01-02")
    two_rates.txn(fund, "Div", "3000", "0.01234", day="2025-06-02")
    two_rates.txn(fund, "Sell", "1000", "1.1111", day="2026-06-01")
    rate(two_rates, "2025-06-02", "1.712345", "GBP-SGD")
    rate(two_rates, LATEST.isoformat(), "1.654321", "GBP-SGD")
    orchid = two_rates.instrument("Orchid Bank", price="5")
    two_rates.txn(orchid, "Buy", "3", "1", day="2024-01-02", fees="1")
    two_rates.txn(orchid, "Div", "3", "0.3333", day="2025-01-02")
    row(two_rates, "2027-01-02", "1", "1")

    summary = words(get(auth_client, "/"))
    realised = re.search(r"Realised gain.*?(−?S\$ [\d,.]+)", summary)
    dividends = re.search(r"Dividends collected\s*(S\$ [\d,.]+)", summary)
    assert realised
    assert dividends
    collected, made = AMOUNT.findall(part(get(auth_client, "/yearly"), "all-years"))
    assert collected == dividends[1]
    assert made.lstrip("+") == realised[1]
    history = dividend_part(get(auth_client, "/history?range=all"))
    assert f"{dividends[1]} in " in history


def test_an_old_latest_rate_is_warned_of_only_where_it_was_used(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    portfolio.txn(cobalt, "Buy", "10", "10", day="2024-01-02")
    portfolio.txn(cobalt, "Div", "10", "1", day="2025-03-03")
    rate(portfolio, "2025-03-03", "1.40")
    warning = "The exchange rate for US$ is from 3 Mar 2025."
    assert warning not in visible_text(get(auth_client, "/yearly"))
    portfolio.txn(cobalt, "Div", "10", "1", day="2024-03-04")
    assert warning in visible_text(get(auth_client, "/yearly"))


def test_the_new_copy_keeps_the_policy(
    auth_client: FlaskClient, two_rates: Portfolio
) -> None:
    add_fallback(two_rates, "2024-05-06")
    row(two_rates, "2027-01-02", "1", "1")
    for url in ("/yearly", "/history?range=all", "/"):
        html = get(auth_client, url)
        assert " style=" not in html
        assert "<script>" not in html
