"""Review findings about the yearly dividend: currency, age, the owner's choice
and splits. All names and figures here are invented."""

import html
import re
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_dividend_routes import (
    ago,
    answered,
    day,
    entered_on,
    held,
    line,
    page,
    sentence,
)
from tests.routes.test_instrument_form import confirmed, use_feed

from domain.refresh import refresh_prices
from feed.base import Payment, Quote
from feed.fake import FakeFeed
from repository import instruments, prices

D = Decimal
PENCE = (
    "The price feed does not say whether this share's dividends are in pence or "
    "pounds, so they are not read. Type the yearly figure yourself."
)
BOX = "use_my_dividend"


def with_ticker(portfolio: Portfolio, instrument_id: int) -> None:
    portfolio.conn.execute(
        "UPDATE instruments SET ticker = 'HERON.SI', ticker_checked = 1 WHERE id = ?",
        (instrument_id,),
    )
    portfolio.conn.commit()


def refresh(
    portfolio: Portfolio,
    payments: tuple[Payment, ...] | None,
    *,
    unit_unknown: bool = False,
    rate: str | None = None,
) -> None:
    found = [
        Quote(
            "HERON.SI",
            "Heron Wharf",
            "SGD",
            D(12),
            today(),
            payments,
            dividends_unit_unknown=unit_unknown,
        )
    ]
    if rate:
        found.append(Quote("USDSGD=X", "USD/SGD", "SGD", D(rate), today()))
        prices.set_rate(portfolio.conn, "USD-SGD", today(), D(rate))
    feed = FakeFeed({q.symbol: q for q in found})
    refresh_prices(portfolio.conn, feed, today(), "daily")


def stored(portfolio: Portfolio, instrument_id: int) -> Decimal | None:
    found = instruments.get(portfolio.conn, instrument_id)
    assert found
    assert found.feed_dividend
    return found.feed_dividend.per_unit


def test_a_dividend_in_another_currency_is_converted(portfolio: Portfolio) -> None:
    new_id = held(portfolio)
    with_ticker(portfolio, new_id)
    refresh(portfolio, (Payment(ago(20), D("0.5"), "USD"),), rate="1.3")
    assert stored(portfolio, new_id) == D("0.65")


def test_mixed_currencies_are_converted_and_then_summed(
    portfolio: Portfolio,
) -> None:
    new_id = held(portfolio)
    with_ticker(portfolio, new_id)
    payments = (Payment(ago(200), D("0.1")), Payment(ago(20), D("0.5"), "USD"))
    refresh(portfolio, payments, rate="1.3")
    assert stored(portfolio, new_id) == D("0.75")


def test_without_a_rate_for_the_dividend_it_is_not_known(
    portfolio: Portfolio,
) -> None:
    new_id = held(portfolio)
    with_ticker(portfolio, new_id)
    refresh(portfolio, (Payment(ago(20), D("0.4")),))
    refresh(portfolio, (Payment(ago(10), D("0.5"), "USD"),))
    assert stored(portfolio, new_id) == D("0.4")


def test_an_old_payment_needs_no_rate(portfolio: Portfolio) -> None:
    new_id = held(portfolio)
    with_ticker(portfolio, new_id)
    payments = (Payment(ago(500), D(9), "USD"), Payment(ago(20), D("0.4")))
    refresh(portfolio, payments)
    assert stored(portfolio, new_id) == D("0.4")


def test_the_pence_sentence(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    new_id = held(portfolio, manual="0.36")
    with_ticker(portfolio, new_id)
    refresh(portfolio, None, unit_unknown=True)
    assert sentence(auth_client, new_id) == PENCE
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 36.00"

    # An answer that is not known for another reason leaves the sentence.
    refresh(portfolio, None)
    assert sentence(auth_client, new_id) == PENCE

    # Once the feed names the unit, the sentence goes.
    refresh(portfolio, (Payment(ago(500), D(1)),))
    assert PENCE not in html.unescape(page(auth_client, new_id))


def test_another_ticker_forgets_the_pence_sentence(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio)
    with_ticker(portfolio, new_id)
    refresh(portfolio, None, unit_unknown=True)
    save(auth_client, new_id, "")  # which clears the ticker
    assert "pence" not in page(auth_client, new_id)


def checked(portfolio: Portfolio, instrument_id: int, days: int) -> None:
    portfolio.conn.execute(
        "UPDATE instruments SET feed_dividend_checked = ? WHERE id = ?",
        (ago(days).isoformat(), instrument_id),
    )
    portfolio.conn.commit()


@pytest.mark.parametrize(
    ("manual", "expected", "total"),
    [
        (
            "0.36",
            "The price feed shows no payments in the last 12 months. "
            "Using your figure of S$ 0.36 per unit.",
            "S$ 36.00",
        ),
        (None, "The price feed shows no payments in the last 12 months.", "S$ 0.00"),
    ],
)
def test_a_figure_gone_old_is_not_used(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    manual: str | None,
    expected: str,
    total: str,
) -> None:
    new_id = held(portfolio, manual=manual, entered=700)
    answered(portfolio, new_id, "0.50", 2, 620)
    checked(portfolio, new_id, 600)
    assert sentence(auth_client, new_id) == f"{expected} Last checked on {day(600)}."
    assert line(auth_client, new_id, "Expected yearly dividends") == total


@pytest.mark.parametrize(("days", "said"), [(7, False), (8, True)])
def test_when_the_feed_was_last_checked(
    auth_client: FlaskClient, portfolio: Portfolio, days: int, said: bool
) -> None:
    new_id = held(portfolio)
    answered(portfolio, new_id, "0.50", 2, 50)
    checked(portfolio, new_id, days)
    found = sentence(auth_client, new_id)
    assert found.endswith(f" Last checked on {day(days)}.") is said
    assert ("Last checked" in found) is said


def save(
    client: FlaskClient,
    instrument_id: int,
    dividend: str,
    **more: str,
) -> int:
    response = client.post(
        f"/instruments/{instrument_id}",
        data=sent()
        | {
            "category": "Dividend",
            "sector": "",
            "ticker": "",
            "manual_price": "",
            "annual_dividend_per_unit": dividend,
        }
        | more,
    )
    return response.status_code


def test_ticking_the_box_dates_an_unchanged_figure_today(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="0.36", entered=200)
    answered(portfolio, new_id, "0.30", 2, 140)
    with_ticker(portfolio, new_id)
    assert save(auth_client, new_id, "0.36", ticker="HERON.SI", **{BOX: "1"}) == 302
    assert entered_on(portfolio, new_id) == today()
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 36.00"


def test_unticked_keeps_the_date(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="0.36", entered=200)
    assert save(auth_client, new_id, "0.36") == 302
    assert entered_on(portfolio, new_id) == ago(200)


def test_a_ticked_box_without_a_figure_is_refused(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="0.36", entered=200)
    answered(portfolio, new_id, "0.30", 2, 140)
    response = auth_client.post(
        f"/instruments/{new_id}",
        data=sent()
        | {"category": "Dividend", "annual_dividend_per_unit": " "}
        | {BOX: "1"},
    )
    assert "Enter your yearly dividend figure." in response.text
    assert re.search(r'name="use_my_dividend"[^>]*checked', response.text)
    assert entered_on(portfolio, new_id) == ago(200)


@pytest.mark.parametrize(
    ("amount", "latest", "offered"),
    [("0.30", 140, True), (None, None, False), ("0.30", 620, False)],
    ids=["a figure", "no payments", "gone old"],
)
def test_the_box_is_offered_while_there_is_a_feed_figure(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    amount: str | None,
    latest: int | None,
    offered: bool,
) -> None:
    new_id = held(portfolio, manual="0.36")
    answered(portfolio, new_id, amount, 2 if amount else 0, latest)
    text = html.unescape(page(auth_client, new_id))
    assert ("Use my figure instead of the price feed's" in text) is offered
    assert ("Until the feed shows a newer payment." in text) is offered
    assert not re.search(r'name="use_my_dividend"[^>]*checked', text)


def test_no_box_for_a_new_instrument(auth_client: FlaskClient) -> None:
    assert BOX not in auth_client.get("/instruments/new").text


def split(portfolio: Portfolio, instrument_id: int, new: str, days: int) -> None:
    portfolio.conn.execute(
        "INSERT INTO transactions (date, type, instrument_id, units, price, "
        "split_ratio, split_new, split_old) "
        "VALUES (?, 'Split', ?, '0', '0', ?, ?, '1')",
        (ago(days).isoformat(), instrument_id, new, new),
    )
    portfolio.conn.commit()


def test_a_split_since_the_check_divides_the_feed_figure(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio)
    answered(portfolio, new_id, "6", 2, 50)
    checked(portfolio, new_id, 5)
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 600.00"
    split(portfolio, new_id, "10", 2)
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 600.00"
    assert "S$ 0.60 (split-adjusted) per unit: 2 payments" in sentence(
        auth_client, new_id
    )


@pytest.mark.parametrize("days", [5, 30])
def test_a_split_by_the_day_of_the_check_is_not_applied_again(
    auth_client: FlaskClient, portfolio: Portfolio, days: int
) -> None:
    new_id = held(portfolio)
    answered(portfolio, new_id, "6", 2, 50)
    checked(portfolio, new_id, 5)
    split(portfolio, new_id, "10", days)
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 6,000.00"
    assert "split-adjusted" not in sentence(auth_client, new_id)


def test_confirming_a_ticker_converts_its_dividends(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    prices.set_rate(portfolio.conn, "USD-SGD", today(), D("1.3"))
    portfolio.conn.commit()
    payments = (Payment(ago(20), D("0.5"), "USD"),)
    use_feed(app, Quote("HERON.SI", "Heron", "SGD", D(4), today(), payments))
    form = {
        "name": "Heron Wharf",
        "market": "SGD",
        "category": "Dividend",
        "ticker": "HERON.SI",
    }
    auth_client.post("/instruments/new", data=form | confirmed("HERON.SI") | sent())
    found = instruments.find_by_name(portfolio.conn, "SGD", "Heron Wharf")
    assert found
    assert found.feed_dividend
    assert found.feed_dividend.per_unit == D("0.65")
    assert found.feed_dividend_checked == today()
