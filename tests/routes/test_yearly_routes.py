"""The yearly page. All figures invented."""

import re
from datetime import date
from decimal import Decimal

import pytest
from flask.testing import FlaskClient
from tests.routes.conftest import Portfolio
from tests.routes.test_history_routes import words
from tests.routes.test_summary_routes import statement, visible_text

from domain.ledger import Txn
from repository import instruments, transactions

D = Decimal
AMOUNT = re.compile(r'<span class="amount-value">([^<]*)</span>')


def page(client: FlaskClient) -> str:
    response = client.get("/yearly")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def section(html: str, name: str) -> str:
    """The words of the part headed ``name``: a year, or "all-years"."""
    found = re.search(
        rf'<section[^>]*aria-labelledby="{name}-title".*?</section>', html, re.S
    )
    assert found, name
    return visible_text(found[0])


def expire(portfolio: Portfolio, instrument_id: int, units: str, day: str) -> None:
    closing = Txn(None, date.fromisoformat(day), "Sell", D(units), D(0), D(0), None)
    transactions.insert(portfolio.conn, instrument_id, closing, None, closing="expiry")
    instruments.set_expired(portfolio.conn, instrument_id, date.fromisoformat(day))
    portfolio.conn.commit()


@pytest.fixture
def mixed(portfolio: Portfolio) -> Portfolio:
    """Four markets, a split, an expired option, an unlisted note and a sale at
    a loss; thirds and awkward rates, so that rounding has something to do."""
    orchid = portfolio.instrument("Orchid Bank", price="5")
    portfolio.txn(orchid, "Buy", "300", "10", day="2023-01-02", fees="10")
    portfolio.txn(orchid, "Div", "300", "0.3333", day="2023-06-01")
    portfolio.txn(orchid, "Sell", "100", "12", day="2024-03-01", fees="5")
    portfolio.txn(orchid, "Split", "0", "0", day="2024-04-01", ratio="3")
    portfolio.txn(orchid, "Sell", "200", "3", day="2025-03-01", fees="5")  # a loss
    cobalt = portfolio.instrument("Cobalt Cloud", "USD", price="25")
    portfolio.txn(cobalt, "Buy", "7", "20", day="2024-01-02", fees="1")
    portfolio.txn(cobalt, "Div", "7", "0.17", day="2024-07-01")
    portfolio.txn(cobalt, "Sell", "3", "23.45", day="2025-07-01", fees="1")
    option = portfolio.instrument("Cobalt Call", "USD")
    portfolio.txn(option, "Buy", "3", "41.11", day="2025-01-02")
    expire(portfolio, option, "3", "2025-09-19")
    fund = portfolio.instrument("Meridian Fund", "GBP", price="1.2")
    portfolio.txn(fund, "Buy", "1000", "1", day="2023-01-02")
    portfolio.txn(fund, "Div", "1000", "0.01234", day="2026-02-01")
    note = portfolio.instrument("Harbour Note", manual="1.1")
    portfolio.conn.execute("UPDATE instruments SET unlisted = 1 WHERE id = ?", (note,))
    portfolio.txn(note, "Buy", "900", "1", day="2024-01-02")
    portfolio.txn(note, "Sell", "300", "1.07", day="2026-05-01")
    portfolio.txn(note, "Div", "600", "0.0111", day="2026-06-01")
    lantern = portfolio.instrument("Lantern Foundry", "TWD", price="100")
    portfolio.txn(lantern, "Buy", "30", "90", day="2024-01-02")
    portfolio.txn(lantern, "Sell", "10", "95.5", day="2026-03-01")
    portfolio.rate("USD-SGD", "1.3579")
    portfolio.rate("TWD-SGD", "0.0421")
    return portfolio


def test_it_needs_a_login(client: FlaskClient) -> None:
    response = client.get("/yearly")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_with_nothing_it_says_what_will_appear(auth_client: FlaskClient) -> None:
    html = page(auth_client)
    text = visible_text(html)
    assert "Nothing to show yet." in text
    assert "once you record a sale, a dividend or an expiry" in text
    assert "<rect" not in html


def test_buys_alone_make_no_year(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "1", "1")
    assert "Nothing to show yet." in visible_text(page(auth_client))


def test_all_years_agree_with_the_summary(
    auth_client: FlaskClient, mixed: Portfolio
) -> None:
    summary = words(auth_client.get("/").get_data(as_text=True))
    realised = re.search(r"Realised gain.*?(−?S\$ [\d,.]+)", summary)
    dividends = re.search(r"Dividends collected\s*(S\$ [\d,.]+)", summary)
    assert realised
    assert dividends
    part = re.search(
        r'<section[^>]*aria-labelledby="all-years-title".*?</section>',
        page(auth_client),
        re.S,
    )
    assert part
    collected, made = AMOUNT.findall(part[0])
    assert collected == dividends[1]
    assert made.lstrip("+") == realised[1]


def test_each_year_is_listed_newest_first_with_its_markets(
    auth_client: FlaskClient, mixed: Portfolio
) -> None:
    html = page(auth_client)
    years = re.findall(r'<h2 id="(\d{4})-title"', html)
    assert years == ["2026", "2025", "2024", "2023"]
    text = section(html, "2025")
    assert "Realised loss" in text
    assert "SGD" in text
    assert "USD" in text
    assert "UK" not in text
    assert "US$ " in text  # the native amount beside the S$ one
    assert 'href="/transactions?year=2025"' in html
    assert "UK" in section(html, "2026")
    assert "TWD" in section(html, "2026")


def test_years_are_within_rounding_of_all_years(
    auth_client: FlaskClient, mixed: Portfolio
) -> None:
    html = page(auth_client)

    def figures(kind: str) -> list[Decimal]:
        found = re.findall(
            rf'data-total="{kind}".*?<span class="amount-value">([^<]*)</span>',
            html,
            re.S,
        )
        return [D(re.sub(r"[^\d.−]", "", f).replace("−", "-")) for f in found]

    for kind in ("dividends", "realised"):
        *each, whole = figures(kind)
        assert len(each) == 4
        # Each is rounded on its own: at most half a cent apiece.
        assert abs(sum(each) - whole) <= D("0.02")


def test_rounded_years_need_not_add_up_and_the_page_says_so(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Div", "120", "0.0367", day="2025-06-01")
    portfolio.txn(orchid, "Div", "120", "0.0367", day="2026-06-01")
    html = page(auth_client)
    for year in ("2025", "2026"):
        assert "Dividends S$ 4.40" in section(html, year)
        assert "S$ 4.41" not in section(html, year)
    assert "Dividends collected S$ 8.81" in section(html, "all-years")
    summary = words(auth_client.get("/").get_data(as_text=True))
    assert "S$ 8.81" in summary
    assert section(html, "all-years").count("a cent") == 1


def test_an_archived_instrument_still_counts(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(orchid, "Div", "100", "0.5", day="2025-06-01")
    portfolio.txn(orchid, "Sell", "100", "12", day="2025-07-01")
    portfolio.conn.execute(
        "UPDATE instruments SET archived = 1 WHERE id = ?", (orchid,)
    )
    portfolio.conn.commit()
    assert statement(page(auth_client)) == (
        "In 2025 you collected S$ 50.00 in dividends and made a realised gain of "
        "S$ 200.00."
    )


@pytest.mark.parametrize(("age", "said"), [(4, False), (5, True)])
def test_only_an_old_rate_is_warned_of(
    auth_client: FlaskClient, portfolio: Portfolio, age: int, said: bool
) -> None:
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    portfolio.txn(cobalt, "Div", "100", "2", day="2025-06-01")
    portfolio.rate("USD-SGD", "1.30", age_days=age)
    text = words(page(auth_client))
    assert ("The exchange rate for US$ is from" in text) == said
    assert "There is no exchange rate" not in text
    assert "US$ 1 = S$ 1.30" in text


def test_dividends_without_a_rate_are_said_in_the_statement(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(orchid, "Div", "100", "0.5", day="2025-06-01")
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    portfolio.txn(cobalt, "Div", "100", "2", day="2025-06-01")
    html = page(auth_client)
    assert statement(html) == (
        "In 2025 you collected S$ 50.00 in dividends and had no realised gain or "
        "loss. US$ dividends are not counted: there is no exchange rate."
    )
    assert "Dividends collected S$ 50.00 leaves out US$" in section(html, "all-years")
    assert "leaves out" not in section(html, "all-years").split("Realised gain")[1]


def test_a_realised_total_of_nothing_is_not_called_no_sales_when_some_are_left_out(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(orchid, "Sell", "50", "10", day="2025-07-01")  # broke even
    lantern = portfolio.instrument("Lantern Foundry", "TWD")
    portfolio.txn(lantern, "Buy", "10", "90", day="2024-01-02")
    portfolio.txn(lantern, "Sell", "10", "95", day="2025-03-01")
    assert statement(page(auth_client)) == (
        "In 2025 you collected no dividends and had a realised total of S$ 0.00. "
        "NT$ realised gains are not counted: there is no exchange rate."
    )


def test_a_currency_left_out_of_both_is_named_once(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Div", "100", "0.5", day="2025-06-01")
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    portfolio.txn(cobalt, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(cobalt, "Div", "100", "2", day="2025-06-01")
    portfolio.txn(cobalt, "Sell", "100", "12", day="2025-07-01")
    assert statement(page(auth_client)).endswith(
        " US$ dividends and realised gains are not counted: there is no exchange rate."
    )


def test_a_year_with_nothing_counted_names_what_is_missing(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    portfolio.txn(cobalt, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(cobalt, "Div", "100", "2", day="2025-06-01")
    portfolio.txn(cobalt, "Sell", "100", "12", day="2025-07-01")
    html = page(auth_client)
    assert statement(html) == (
        "In 2025 there is no S$ total: there is no exchange rate for US$."
    )
    whole = section(html, "all-years")
    assert "Dividends collected no rate for US$" in whole
    assert "Realised gain no rate for US$" in whole
    assert "S$ 0.00" not in whole


def test_the_statement_is_of_the_latest_year(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(orchid, "Div", "100", "0.5", day="2025-06-01")
    portfolio.txn(orchid, "Sell", "50", "8", day="2025-07-01")
    html = page(auth_client)
    assert statement(html) == (
        "In 2025 you collected S$ 50.00 in dividends and had a realised loss of "
        "S$ 100.00."
    )
    assert re.search(r'<strong class="loss">\s*<span class="amount">', html)


def test_this_year_is_said_as_so_far(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(orchid, "Sell", "50", "12", day="2027-01-02")
    assert statement(page(auth_client)) == (
        "So far in 2027 you collected no dividends and made a realised gain of "
        "S$ 100.00."
    )


def test_dividends_without_a_sale(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(orchid, "Div", "100", "0.5", day="2025-06-01")
    html = page(auth_client)
    assert statement(html) == (
        "In 2025 you collected S$ 50.00 in dividends and had no realised gain or loss."
    )
    assert "Realised gain S$ 0.00" in section(html, "2025")


def test_a_missing_rate_is_said_and_left_out(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    portfolio.txn(cobalt, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(cobalt, "Div", "100", "2", day="2025-06-01")
    html = page(auth_client)
    text = visible_text(html)
    assert (
        "There is no exchange rate for US$, so amounts in US$ are left out of "
        "the S$ figures." in text
    )
    assert statement(html) == (
        "In 2025 you had no realised gain or loss. US$ dividends are not counted: "
        "there is no exchange rate."
    )
    assert "US$ 200.00" in section(html, "2025")
    assert "no rate" in section(html, "2025")

    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(orchid, "Div", "100", "0.5", day="2025-06-01")
    html = page(auth_client)
    assert statement(html).startswith("In 2025 you collected S$ 50.00 in dividends")
    assert "Leaves out USD." in section(html, "2025")


def test_the_rate_used_is_said(auth_client: FlaskClient, mixed: Portfolio) -> None:
    text = words(page(auth_client))
    # Only today's rates are on file, so every past entry falls back to them.
    assert "converted to S$ at the exchange rate of its own day" in text
    assert "entries have no exchange rate on file for their day" in text
    assert "US$ 1 = S$ 1.3579" in text


def test_every_money_figure_can_be_hidden_and_the_policy_holds(
    auth_client: FlaskClient, mixed: Portfolio
) -> None:
    html = page(auth_client)
    main = html.split("<main", 1)[1].split("</main>", 1)[0]
    # The exchange rates are not anyone's money, and the summary shows them too.
    main = re.sub(r'<p class="footnote rates-note">.*?</p>', "", main, flags=re.S)
    bare = AMOUNT.sub("", main)
    assert not re.search(r"(S\$|US\$|NT\$)\s*−?\d", bare)
    assert " style=" not in html
    assert "data:" not in html


def test_it_is_in_the_more_menu_after_history(auth_client: FlaskClient) -> None:
    html = page(auth_client)
    top = html.split('class="top-nav', 1)[1].split("</nav>", 1)[0]
    bottom = html.split('class="bottom-nav', 1)[1].split("</nav>", 1)[0]
    items = r'class="dropdown-item[^"]*"[^>]*>([^<]+)<'
    assert re.findall(items, top)[:3] == ["History", "Yearly", "Other assets"]
    assert re.findall(items, bottom)[:4] == [
        "Cash",
        "History",
        "Yearly",
        "Other assets",
    ]
    for menu in (top, bottom):
        assert re.search(r'dropdown-item active"[^>]*>Yearly<', menu)
        assert re.search(r'dropdown-toggle active"', menu)
