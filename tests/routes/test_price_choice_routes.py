"""What the pages say about the price in use. All figures here are invented."""

import datetime as dt
import html
import re

from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_summary_routes import visible_text

HINT = "Used until the price feed has a newer price. Leave blank to rely on the feed."


def day(days_ago: int) -> str:
    found = today() - dt.timedelta(days=days_ago)
    return f"{found.day} {found:%b %Y}"


def sentence(client: FlaskClient, instrument_id: int) -> str:
    page = client.get(f"/instruments/{instrument_id}").text
    found = re.search(r'<p class="soft mt-2 price-in-use">(.*?)</p>', page, re.S)
    return html.unescape(visible_text(found[1])) if found else ""


def held(portfolio: Portfolio, **options: object) -> int:
    market = str(options.pop("market", "SGD"))
    new_id = portfolio.instrument("Orchid Bank", market, **options)  # type: ignore[arg-type]
    portfolio.txn(new_id, "Buy", "10", "10")
    return new_id


def test_a_newer_feed_price(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    new_id = held(portfolio, market="USD", price="12.5", manual="11", manual_age=3)
    assert sentence(auth_client, new_id) == (
        f"Using the price feed's US$ 12.50 from {day(0)}. "
        f"Your manual price of US$ 11.00 from {day(3)} is older and is not used."
    )


def test_a_newer_manual_price(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    new_id = held(portfolio, price="4.1", age_days=2, manual="4.2")
    assert sentence(auth_client, new_id) == (
        f"Using your manual price of S$ 4.20 from {day(0)}. "
        f"The price feed's S$ 4.10 is from {day(2)}."
    )


def test_both_of_the_same_day(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    new_id = held(portfolio, price="4.1", manual="4.2")
    assert sentence(auth_client, new_id) == (
        f"Using your manual price of S$ 4.20 from {day(0)}. "
        f"The price feed's S$ 4.10 is from {day(0)} too; "
        "on the same day yours is used."
    )


def test_only_a_manual_price(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    new_id = held(portfolio, manual="4.2", manual_age=1)
    assert sentence(auth_client, new_id) == (
        f"Using your manual price of S$ 4.20 from {day(1)}."
    )


def test_only_a_feed_price(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    new_id = held(portfolio, price="4.1", age_days=1)
    assert sentence(auth_client, new_id) == (
        f"Using the price feed's S$ 4.10 from {day(1)}."
    )


def test_no_price_says_nothing_of_one_in_use(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio)
    assert sentence(auth_client, new_id) == ""
    assert "There is no price" in auth_client.get(f"/instruments/{new_id}").text


def test_a_manual_price_divided_for_a_split_says_so(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, price="3", manual="400", manual_age=2)
    portfolio.txn(new_id, "Split", "0", "0", day=day_iso(1), ratio="4")
    assert sentence(auth_client, new_id) == (
        f"Using the price feed's S$ 3.00 from {day(0)}. Your manual price of "
        f"S$ 100.00 (split-adjusted) from {day(2)} is older and is not used."
    )


def day_iso(days_ago: int) -> str:
    return (today() - dt.timedelta(days=days_ago)).isoformat()


def test_the_amounts_of_the_sentence_can_be_hidden(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, price="4.1", age_days=2, manual="4.2")
    page = auth_client.get(f"/instruments/{new_id}").text
    found = re.search(r'<p class="soft mt-2 price-in-use">(.*?)</p>', page, re.S)
    assert found
    assert found[1].count('class="amount-value"') == 2


def test_the_manual_price_hint(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    for path in (f"/instruments/{held(portfolio)}", "/instruments/new?market=SGD"):
        page = auth_client.get(path).text
        assert f'id="manual_price-hint">{HINT}<' in page, path
        assert "Used instead of the price feed" not in page


def test_the_manual_tag_only_when_the_manual_price_is_in_use(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, price="12", manual="11", manual_age=3)
    for path in ("/holdings/SGD", f"/instruments/{new_id}"):
        page = auth_client.get(path).text
        assert not re.search(r'class="tag[^"]*">manual price<', page), path
        assert "S$ 120.00" in visible_text(page), path


def test_a_saved_manual_figure_wins_until_the_next_feed_price(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, price="12", manual="11", manual_age=3)
    data = {"name": "Orchid Bank", "category": "Growth", "manual_price": "13"}
    response = auth_client.post(f"/instruments/{new_id}", data=data | sent())
    assert response.status_code == 302
    assert "S$ 130.00" in visible_text(auth_client.get("/holdings/SGD").text)
    assert sentence(auth_client, new_id).startswith("Using your manual price")
