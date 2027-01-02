"""The summary's "Everything together" block. All names and figures invented."""

import re
from datetime import timedelta

from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio
from tests.routes.test_cash_routes import add as add_cash
from tests.routes.test_other_assets_routes import add_balance, add_fund, long_date
from tests.routes.test_summary_routes import statement, visible_text


def block(page: str) -> list[str]:
    """The rows of the block, each as it reads."""
    found = re.search(r'<ul class="together-list">(.*?)</ul>', page, re.S)
    if not found:
        return []
    rows = re.findall(r"<li[^>]*>(.*?)</li>", found[1], re.S)
    return [visible_text(row) for row in rows]


def links(page: str) -> list[str]:
    found = re.search(r'<ul class="together-list">(.*?)</ul>', page, re.S)
    assert found
    return re.findall(r'href="([^"]+)"', found[1])


def summary(client: FlaskClient) -> str:
    response = client.get("/")
    assert response.status_code == 200
    return response.text


def test_without_other_things_there_is_no_block(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    page = summary(auth_client)
    assert "Everything together" not in page
    assert block(page) == []


def test_everything_by_hand(auth_client: FlaskClient, two_markets: Portfolio) -> None:
    add_cash(two_markets, "500.25")
    add_fund(two_markets, value="21000")
    add_fund(two_markets, "Maple Note", value="100", currency="USD")  # x 1.30
    add_balance(two_markets, amount="100000")
    add_balance(two_markets, "SRS", "80000")
    page = summary(auth_client)
    assert "Everything together" in visible_text(page)
    assert block(page) == [
        "Listed holdings S$ 1,525.00",
        "Other holdings S$ 21,130.00",
        "Cash S$ 500.25",
        "Total S$ 23,155.25",
        "CPF and SRS S$ 180,000.00",
        "Total with CPF and SRS S$ 203,155.25",
    ]
    assert links(page) == [
        "/holdings/SGD",
        "/other-assets#unlisted",
        "/cash",
        "/other-assets#cpf",
    ]
    # The statement is of the listed holdings alone.
    assert statement(page).startswith("You hold S$ 1,525.00.")
    assert "in cash" not in visible_text(page)
    # The block stands after the markets and before the income.
    assert (
        page.index('class="market-list"')
        < page.index('class="together-list"')
        < page.index("Realised gain")
    )


def test_cash_alone_with_holdings(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    add_cash(two_markets, "75")
    assert block(summary(auth_client)) == [
        "Listed holdings S$ 1,525.00",
        "Cash S$ 75.00",
        "Total S$ 1,600.00",
    ]


def test_balances_alone_have_no_first_total(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_balance(portfolio, amount="10")
    page = summary(auth_client)
    assert "You hold no listed investments yet." in page
    assert block(page) == [
        "CPF and SRS S$ 10.00",
        "Total with CPF and SRS S$ 10.00",
    ]


def test_funds_alone_with_no_holdings(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, value="10")
    assert block(summary(auth_client)) == [
        "Other holdings S$ 10.00",
        "Total S$ 10.00",
    ]


def test_overdrawn_cash_is_a_negative_row_in_red(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    add_cash(two_markets, "2000", "Outflow")
    page = summary(auth_client)
    assert block(page) == [
        "Listed holdings S$ 1,525.00",
        "Cash −S$ 2,000.00",
        "Total −S$ 475.00",
    ]
    assert re.search(r'class="row-figure loss">\s*<span class="amount">', page)
    assert page.count('class="row-figure loss"') == 2  # the cash and the total


def test_the_rows_add_up_to_the_total_as_shown(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Cobalt Cloud", "USD", price="1.005")
    portfolio.txn(held, "Buy", "1", "1")
    portfolio.rate("USD-SGD", "1")
    add_cash(portfolio, "1.00")
    assert block(summary(auth_client)) == [
        "Listed holdings S$ 1.01",
        "Cash S$ 1.00",
        "Total S$ 2.01",
    ]


def test_a_left_out_fund_is_said(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    add_fund(two_markets, value="5")
    add_fund(two_markets, "Maple Note", value="999", currency="TWD")
    page = summary(auth_client)
    assert "1 other holding has no exchange rate and is left out." in visible_text(page)
    assert block(page)[1] == "Other holdings S$ 5.00"
    add_fund(two_markets, "Lantern Income Plan", value="999", currency="TWD")
    assert "2 other holdings have no exchange rate and are left out." in visible_text(
        summary(auth_client)
    )


def test_stale_figures_are_said_with_the_oldest_date(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, age=100)
    add_fund(portfolio, "Maple Note", age=200)
    add_balance(portfolio, age=91)
    add_balance(portfolio, "SRS", age=300)
    seen = visible_text(summary(auth_client))
    fund_day = long_date(today() - timedelta(days=200))
    cpf_day = long_date(today() - timedelta(days=300))
    assert (
        "2 other holdings have not been updated lately. "
        f"The oldest figure is from {fund_day}." in seen
    )
    assert (
        "2 CPF or SRS balances have not been updated lately. "
        f"The oldest figure is from {cpf_day}." in seen
    )


def test_nothing_is_said_of_figures_up_to_date(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, age=90)
    add_balance(portfolio, age=90)
    assert "been updated" not in summary(auth_client)


def test_a_funds_rate_is_noted(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    portfolio.rate("USD-SGD", "1.35", age_days=20)
    add_fund(portfolio, currency="USD")
    seen = visible_text(summary(auth_client))
    day = long_date(today() - timedelta(days=20))
    assert f"US$ 1 = S$ 1.35 (rate as of {day})" in seen
    assert f"The exchange rate for US$ is from {day}." in seen


def test_a_funds_rate_is_noted_once_beside_the_markets(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    add_fund(two_markets, currency="USD")
    assert visible_text(summary(auth_client)).count("US$ 1 = S$ 1.30") == 1


def test_the_block_is_masked_by_hide(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_cash(portfolio, "1111")
    add_fund(portfolio, value="2222")
    add_balance(portfolio, amount="3333")
    page = summary(auth_client)
    unmasked = re.sub(r'<span class="amount-value">[^<]*</span>', "", page)
    for figure in ("1,111", "2,222", "3,333", "6,666"):
        assert figure in page
        assert figure not in unmasked, figure
