"""The yearly dividend on the pages and the form. All figures here are invented."""

import datetime as dt
import html
import re
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_instrument_form import confirmed, use_feed
from tests.routes.test_summary_routes import visible_text

from feed.base import Payment, Quote
from repository import instruments

HINT = (
    "Leave blank to use the price feed's payments over the last 12 months. "
    "A figure you type is used until the feed shows a newer payment."
)


def ago(days: int) -> dt.date:
    return today() - dt.timedelta(days=days)


def day(days: int) -> str:
    found = ago(days)
    return f"{found.day} {found:%b %Y}"


def held(
    portfolio: Portfolio, *, manual: str | None = None, entered: int | None = None
) -> int:
    """100 units of one instrument, bought at S$ 10; ``entered`` days ago."""
    new_id = portfolio.instrument("Heron Wharf", price="12", dividend=manual)
    portfolio.txn(new_id, "Buy", "100", "10")
    portfolio.conn.execute(
        "UPDATE instruments SET dividend_date = ? WHERE id = ?",
        (None if entered is None else ago(entered).isoformat(), new_id),
    )
    portfolio.conn.commit()
    return new_id


def answered(
    portfolio: Portfolio,
    instrument_id: int,
    amount: str | None,
    count: int,
    latest: int | None,
) -> None:
    portfolio.conn.execute(
        "UPDATE instruments SET feed_dividend = ?, feed_dividend_date = ?, "
        "feed_dividend_count = ?, feed_dividend_checked = ? WHERE id = ?",
        (
            amount,
            None if latest is None else ago(latest).isoformat(),
            count,
            today().isoformat(),
            instrument_id,
        ),
    )
    portfolio.conn.commit()


def page(client: FlaskClient, instrument_id: int) -> str:
    return client.get(f"/instruments/{instrument_id}").text


def sentence(client: FlaskClient, instrument_id: int) -> str:
    found = re.search(
        r'<p class="soft mt-2 dividend-in-use">(.*?)</p>',
        page(client, instrument_id),
        re.S,
    )
    if not found:
        return ""
    return html.unescape(visible_text(found[1])).replace(" .", ".")


def line(client: FlaskClient, instrument_id: int, label: str) -> str:
    found = re.search(
        rf"<dt>{label}</dt><dd>(.*?)</dd>", page(client, instrument_id), re.S
    )
    assert found, label
    return visible_text(found[1])


def test_the_feed_figure_alone(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    new_id = held(portfolio)
    answered(portfolio, new_id, "1.24", 4, 50)
    assert sentence(auth_client, new_id) == (
        "Yearly dividend of S$ 1.24 per unit: 4 payments in the last 12 months, "
        f"from the price feed. The latest was on {day(50)}."
    )
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 124.00"
    # 124 / 1000
    assert line(auth_client, new_id, "Yield on cost") == "12.40%"


def test_one_payment_is_singular(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio)
    answered(portfolio, new_id, "0.5", 1, 50)
    assert "1 payment in the last 12 months" in sentence(auth_client, new_id)


def test_a_newer_manual_figure(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    new_id = held(portfolio, manual="0.36", entered=3)
    answered(portfolio, new_id, "0.30", 2, 140)
    assert sentence(auth_client, new_id) == (
        f"Using your figure of S$ 0.36 per unit, entered on {day(3)}. "
        f"The price feed shows S$ 0.30 from 2 payments, the latest on {day(140)}."
    )
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 36.00"
    assert line(auth_client, new_id, "Yield on cost") == "3.60%"


@pytest.mark.parametrize("entered", [None, 200])
def test_an_older_manual_figure(
    auth_client: FlaskClient, portfolio: Portfolio, entered: int | None
) -> None:
    new_id = held(portfolio, manual="0.36", entered=entered)
    answered(portfolio, new_id, "0.30", 2, 140)
    assert sentence(auth_client, new_id) == (
        "Using the price feed's S$ 0.30 per unit from 2 payments. "
        "Your figure of S$ 0.36 is older and is not used."
    )
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 30.00"


def test_no_payments_and_a_manual_figure(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="0.36")
    answered(portfolio, new_id, None, 0, None)
    assert sentence(auth_client, new_id) == (
        "The price feed shows no payments in the last 12 months. "
        "Using your figure of S$ 0.36 per unit."
    )
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 36.00"


def test_no_payments_and_no_manual_figure(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio)
    answered(portfolio, new_id, None, 0, None)
    assert sentence(auth_client, new_id) == (
        "The price feed shows no payments in the last 12 months."
    )
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 0.00"


def test_no_answer_yet_says_nothing(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="0.36")
    assert sentence(auth_client, new_id) == ""
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 36.00"


def test_hide_masks_both_figures(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="0.36", entered=3)
    answered(portfolio, new_id, "0.30", 2, 140)
    found = re.search(r'dividend-in-use">(.*?)</p>', page(auth_client, new_id), re.S)
    assert found
    assert found[1].count('class="amount-value"') == 2
    assert "S$" not in re.sub(
        r'<span class="amount-value">.*?</span>', "", found[1], flags=re.S
    )


def test_the_summary_follows_the_figure_in_use(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="0.36")
    answered(portfolio, new_id, "0.50", 2, 50)
    text = visible_text(auth_client.get("/").text)
    # 100 units × 0.50, on a cost of 1000
    assert "Expected yearly dividends S$ 50.00" in text
    assert "Yield on cost 5.00%" in text


def test_the_form_hint(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    new_id = held(portfolio)
    assert HINT in html.unescape(page(auth_client, new_id))
    assert HINT in html.unescape(auth_client.get("/instruments/new").text)


def save(client: FlaskClient, instrument_id: int, dividend: str) -> None:
    response = client.post(
        f"/instruments/{instrument_id}",
        data=sent()
        | {
            "category": "Dividend",
            "sector": "",
            "ticker": "",
            "manual_price": "",
            "annual_dividend_per_unit": dividend,
        },
    )
    assert response.status_code == 302


def entered_on(portfolio: Portfolio, instrument_id: int) -> dt.date | None:
    found = instruments.get(portfolio.conn, instrument_id)
    assert found
    return found.dividend_date


def test_a_changed_figure_is_dated_today_and_an_unchanged_one_is_not(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="0.36", entered=30)
    save(auth_client, new_id, "0.360")
    assert entered_on(portfolio, new_id) == ago(30)
    save(auth_client, new_id, "0.4")
    assert entered_on(portfolio, new_id) == today()
    save(auth_client, new_id, "")
    assert entered_on(portfolio, new_id) is None


def test_an_undated_figure_saved_unchanged_stays_undated(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="0.36")
    save(auth_client, new_id, "0.36")
    assert entered_on(portfolio, new_id) is None


def test_confirming_a_ticker_keeps_its_dividends(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    payments = (Payment(ago(20), Decimal("0.2")),)
    use_feed(
        app,
        Quote("HERON.SI", "Heron Wharf", "SGD", Decimal(4), today(), payments),
    )
    form = {
        "name": "Heron Wharf",
        "market": "SGD",
        "category": "Dividend",
        "ticker": "HERON.SI",
    }
    response = auth_client.post(
        "/instruments/new", data=form | confirmed("HERON.SI") | sent()
    )
    assert response.status_code == 302
    found = instruments.find_by_name(portfolio.conn, "SGD", "Heron Wharf")
    assert found
    assert found.feed_dividend
    assert found.feed_dividend.per_unit == Decimal("0.2")


@pytest.mark.parametrize("answers", [True, False])
def test_the_button_fetches_the_rate_a_dividend_needs(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio, answers: bool
) -> None:
    new_id = held(portfolio, manual="0.9")
    portfolio.conn.execute("UPDATE instruments SET ticker = 'HERON.SI'")
    portfolio.conn.commit()
    paid = (Payment(ago(20), Decimal("0.2"), "EUR"),)
    found = [Quote("HERON.SI", "Heron Wharf", "SGD", Decimal(12), today(), paid)]
    if answers:
        rate = Quote("EURSGD=X", "EUR/SGD", "SGD", Decimal("1.50"), today())
        found.append(rate)
    use_feed(app, *found)
    said = auth_client.post(
        "/prices/refresh", data=sent() | {"next": "/"}, follow_redirects=True
    ).text
    expected = line(auth_client, new_id, "Expected yearly dividends")
    failure = "1 exchange rate could not be fetched: EUR-SGD."
    if answers:
        assert failure not in said
        # 0.2 × 1.50 × 100
        assert expected == "S$ 30.00"
    else:
        assert failure in said
        assert expected == "S$ 90.00"  # the typed figure
