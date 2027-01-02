"""The other assets page and its forms. All names and figures invented."""

import re
import secrets
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import PASSWORD, USERNAME, today
from tests.routes.conftest import Portfolio
from tests.routes.test_summary_routes import statement, visible_text

from repository import other_assets
from repository.other_assets import RetirementBalance, UnlistedFund

D = Decimal
TODAY = today().isoformat()
FUTURE = (today() + timedelta(days=1)).isoformat()
NOT_A_NUMBER = "Enter the amount as a number, such as 1000.50."


def fund_form(**fields: str) -> dict[str, str]:
    return {
        "name": "Harbour Growth Fund",
        "kind": "fund",
        "currency": "SGD",
        "cost": "1,000",
        "value": "1200.50",
        "as_of": TODAY,
        "remarks": "",
        "submission_id": secrets.token_urlsafe(16),
    } | fields


def balance_form(**fields: str) -> dict[str, str]:
    return {
        "account": "Ordinary",
        "account_name": "",
        "amount": "5,000.00",
        "as_of": TODAY,
        "remarks": "",
        "submission_id": secrets.token_urlsafe(16),
    } | fields


def add_fund(
    portfolio: Portfolio,
    name: str = "Harbour Growth Fund",
    cost: str = "1000",
    value: str = "1200",
    currency: str = "SGD",
    age: int = 0,
    remarks: str | None = None,
) -> int:
    as_of = today() - timedelta(days=age)
    fund = UnlistedFund(None, name, currency, D(cost), D(value), remarks, as_of)
    number = other_assets.add_fund(portfolio.conn, fund)
    portfolio.conn.commit()
    return number


def add_balance(
    portfolio: Portfolio,
    account: str = "Ordinary",
    amount: str = "5000",
    age: int = 0,
    remarks: str | None = None,
) -> int:
    as_of = today() - timedelta(days=age)
    balance = RetirementBalance(None, account, D(amount), remarks, as_of)
    # As an import would: it may hold an account twice.
    number = other_assets.add_balance(portfolio.conn, balance, allow_duplicate=True)
    portfolio.conn.commit()
    return number


def funds(portfolio: Portfolio) -> list[UnlistedFund]:
    return other_assets.funds(portfolio.conn)


def balances(portfolio: Portfolio) -> list[RetirementBalance]:
    return other_assets.balances(portfolio.conn)


def text_of(client: FlaskClient, path: str = "/other-assets") -> str:
    response = client.get(path)
    assert response.status_code == 200
    return visible_text(response.text)


def long_date(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def stamp(client: FlaskClient, path: str) -> dict[str, str]:
    """What the page of a saved row sends back with it."""
    version = re.search(r'name="version" value="([^"]+)"', client.get(path).text)
    assert version
    return {"version": version[1], "submission_id": secrets.token_urlsafe(16)}


def field(page: str, name: str) -> str:
    found = re.search(rf'<input [^>]*name="{name}"[^>]*?value="([^"]*)"', page, re.S)
    assert found, name
    return found[1]


# --- the page ----------------------------------------------------------------


def test_with_nothing_it_says_so_and_offers_both(auth_client: FlaskClient) -> None:
    page = auth_client.get("/other-assets").text
    assert statement(page) == "Nothing here yet."
    assert 'href="/other-assets/funds/new"' in page
    assert 'href="/other-assets/balances/new"' in page


def test_the_page_opens_with_a_sentence(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, value="21000")
    add_balance(portfolio, amount="100000")
    add_balance(portfolio, "SRS", "80000")
    assert statement(auth_client.get("/other-assets").text) == (
        "Outside the market you have S$ 21,000.00 in other holdings, "
        "and S$ 180,000.00 in CPF and SRS."
    )


def test_half_a_sentence_with_only_funds(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, value="21000")
    page = auth_client.get("/other-assets").text
    assert statement(page) == (
        "Outside the market you have S$ 21,000.00 in other holdings."
    )
    assert "No CPF or SRS balances yet." in visible_text(page)
    assert 'href="/other-assets/balances/new"' in page


def test_half_a_sentence_with_only_balances(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_balance(portfolio, amount="180000")
    page = auth_client.get("/other-assets").text
    assert statement(page) == (
        "Outside the market you have S$ 180,000.00 in CPF and SRS."
    )
    assert "No other holdings yet." in visible_text(page)


def test_an_imported_style_fund(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    number = add_fund(portfolio, cost="18000", value="21000", remarks="held at bank")
    page = auth_client.get("/other-assets").text
    seen = visible_text(page)
    for part in (
        "Harbour Growth Fund",
        "S$ 21,000.00",
        "cost S$ 18,000.00",
        "▲ +S$ 3,000.00 (+16.67%)",
        f"as of {long_date(today())}",
        "held at bank",
        "Total in other holdings S$ 21,000.00",
    ):
        assert part in seen, part
    assert f'href="/other-assets/funds/{number}/edit"' in page
    assert "Update Harbour Growth Fund" in seen


def test_a_loss_and_a_fund_that_cost_nothing(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, "Lantern Income Plan", "200", "150")
    add_fund(portfolio, "Maple Note", "0", "10")
    seen = text_of(auth_client)
    assert "▼ −S$ 50.00 (−25.00%)" in seen
    assert "▲ +S$ 10.00 cost" not in seen
    assert "▲ +S$ 10.00" in seen
    assert "(–)" not in seen


def test_imported_style_balances(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_balance(portfolio, "SRS", "700", remarks="year end")
    add_balance(portfolio, "Ordinary", "100")
    add_balance(portfolio, "Ordinary", "200")  # both are shown
    page = auth_client.get("/other-assets").text
    seen = visible_text(page)
    assert "Total in CPF and SRS S$ 1,000.00" in seen
    assert re.findall(r'class="row-name">([^<]+)<', page) == [
        "Ordinary",
        "Ordinary",
        "SRS",
    ]
    assert "year end" in seen
    assert "S$ 100.00" in seen
    assert "S$ 200.00" in seen
    assert "cost" not in seen
    assert "▲" not in seen


def test_a_foreign_fund_shows_its_currency_and_the_converted_figure(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.rate("USD-SGD", "1.35")
    add_fund(portfolio, "Maple Note", "900", "1000", "USD")
    seen = text_of(auth_client)
    for part in (
        "US$ 1,000.00",
        "cost US$ 900.00",
        "▲ +US$ 100.00 (+11.11%)",
        "S$ 1,350.00 in Singapore dollars",
        "Total in other holdings S$ 1,350.00",
        f"US$ 1 = S$ 1.35 (rate as of {long_date(today())})",
    ):
        assert part in seen, part
    assert "in other holdings." in seen


def test_an_old_rate_is_warned_about(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.rate("USD-SGD", "1.35", age_days=20)
    add_fund(portfolio, currency="USD")
    day = long_date(today() - timedelta(days=20))
    assert f"The exchange rate for US$ is from {day}." in text_of(auth_client)


def test_a_fund_without_a_rate_is_tagged_and_left_out(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, value="100")
    add_fund(portfolio, "Maple Note", value="999", currency="USD")
    page = auth_client.get("/other-assets").text
    seen = visible_text(page)
    assert re.search(r'class="tag">no exchange rate, left out<', page)
    assert "Maple Note has no exchange rate and is left out." in seen
    assert "Total in other holdings S$ 100.00" in seen
    assert "US$ 999.00" in seen


def test_stale_at_91_days_and_not_at_90(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, age=90)
    add_balance(portfolio, age=91)
    page = auth_client.get("/other-assets").text
    day = long_date(today() - timedelta(days=91))
    assert page.count("not updated since") == 1
    assert re.search(rf'class="tag">not updated since {day}<', page)


def test_amounts_are_masked_by_hide(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.rate("USD-SGD", "1.35")
    number = add_fund(portfolio, cost="1111", value="2222", currency="USD")
    add_balance(portfolio, amount="3333")
    for path in ("/other-assets", f"/other-assets/funds/{number}/delete"):
        page = auth_client.get(path).text
        unmasked = re.sub(r'<span class="amount-value">[^<]*</span>', "", page)
        for figure in ("1,111", "2,222", "3,333", "2,999"):
            assert figure not in unmasked, (path, figure)
    form = auth_client.get(f"/other-assets/funds/{number}/edit").text
    assert len(re.findall(r'class="form-control amount-input', form)) == 2


def test_it_is_in_the_more_menu_of_both_navigations(
    auth_client: FlaskClient,
) -> None:
    page = auth_client.get("/other-assets").text
    top = page.split('class="top-nav', 1)[1].split("</nav>", 1)[0]
    bottom = page.split('class="bottom-nav', 1)[1].split("</nav>", 1)[0]
    items = r'class="dropdown-item[^"]*"[^>]*>([^<]+)<'
    assert re.findall(items, top)[:3] == ["History", "Yearly", "Other assets"]
    assert re.findall(items, bottom)[:4] == [
        "Cash",
        "History",
        "Yearly",
        "Other assets",
    ]
    for menu in (top, bottom):
        assert "dropdown-item active" in menu
        assert re.search(r'dropdown-toggle active"', menu)


# --- adding -------------------------------------------------------------------


def test_the_new_forms_start_today(auth_client: FlaskClient) -> None:
    for path in ("/other-assets/funds/new", "/other-assets/balances/new"):
        page = auth_client.get(path).text
        assert field(page, "as_of") == TODAY
    page = auth_client.get("/other-assets/funds/new").text
    assert re.search(r'<option value="SGD"\s+selected>S\$</option>', page)
    assert [*re.findall(r'<option value="([A-Z]{3})"', page)] == ["SGD", "USD", "TWD"]
    page = auth_client.get("/other-assets/balances/new").text
    options = re.findall(r'<option value="([^"]+)"', page)
    assert options == [*other_assets.ACCOUNTS, "Other"]


def test_add_a_fund(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    sent = fund_form(
        name="  Harbour   Growth Fund ", remarks=" at bank ", cost="S$ 1,000.5"
    )
    response = auth_client.post("/other-assets/funds/new", data=sent)
    assert response.status_code == 302
    assert response.location == "/other-assets"
    [fund] = funds(portfolio)
    assert (fund.name, fund.currency, fund.cost, fund.value) == (
        "Harbour Growth Fund",
        "SGD",
        D("1000.50"),
        D("1200.50"),
    )
    assert (fund.remarks, fund.as_of) == ("at bank", today())
    assert "Holding saved." in text_of(auth_client)
    # Sent twice, it is saved once.
    assert auth_client.post("/other-assets/funds/new", data=sent).status_code == 302
    assert len(funds(portfolio)) == 1
    assert "already saved" in text_of(auth_client)


def test_add_a_balance(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    sent = balance_form(account="SRS", remarks="bank", as_of="2024-01-31")
    response = auth_client.post("/other-assets/balances/new", data=sent)
    assert response.status_code == 302
    [balance] = balances(portfolio)
    assert (balance.account, balance.amount, balance.remarks) == (
        "SRS",
        D("5000.00"),
        "bank",
    )
    assert balance.as_of == date(2024, 1, 31)
    assert "Balance saved." in text_of(auth_client)
    auth_client.post("/other-assets/balances/new", data=sent)
    assert len(balances(portfolio)) == 1


def test_add_an_account_of_another_name(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    sent = balance_form(account="Other", account_name=" Rainy   day pot ")
    assert auth_client.post("/other-assets/balances/new", data=sent).status_code == 302
    sent = balance_form(account="Special")
    assert auth_client.post("/other-assets/balances/new", data=sent).status_code == 302
    assert [b.account for b in balances(portfolio)] == ["Special", "Rainy day pot"]


@pytest.mark.parametrize(
    ("changes", "sentence"),
    [
        ({"name": "  "}, "Enter a name."),
        ({"name": "harbour growth fund"}, "A holding with this name already exists."),
        ({"name": "N" * 101}, "At most 100 characters"),
        ({"currency": "EUR"}, "Choose a currency."),
        ({"cost": "lots"}, NOT_A_NUMBER),
        ({"value": ""}, NOT_A_NUMBER),
        ({"cost": "1.005"}, "Enter at most 2 decimal places."),
        ({"value": "-1"}, "Enter an amount of 0 or more."),
        ({"value": "1" * 13}, "Number is too large"),
        ({"as_of": FUTURE}, "Dates in the future are not allowed."),
        ({"as_of": "soon"}, "Enter a date."),
        ({"remarks": "r" * 201}, "At most 200 characters"),
    ],
)
def test_a_fund_that_is_refused(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    changes: Mapping[str, str],
    sentence: str,
) -> None:
    add_fund(portfolio)
    sent = fund_form(**({"name": "Maple Note"} | dict(changes)))
    response = auth_client.post("/other-assets/funds/new", data=sent)
    assert response.status_code == 200
    assert sentence in visible_text(response.text)
    assert len(funds(portfolio)) == 1


@pytest.mark.parametrize(
    ("changes", "sentence"),
    [
        (
            {"account": "Ordinary"},
            "This account already has a balance. Update it instead.",
        ),
        (
            {"account": "Other", "account_name": "ORDINARY"},
            "This account already has a balance. Update it instead.",
        ),
        ({"account": "Other"}, "Enter a name."),
        ({"account": "Other", "account_name": "n" * 101}, "At most 100 characters"),
        ({"account": ""}, "Choose an account."),
        ({"amount": "ten"}, NOT_A_NUMBER),
        ({"as_of": FUTURE}, "Dates in the future are not allowed."),
        ({"remarks": "r" * 201}, "At most 200 characters"),
    ],
)
def test_a_balance_that_is_refused(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    changes: Mapping[str, str],
    sentence: str,
) -> None:
    add_balance(portfolio)
    sent = balance_form(**({"account": "Special"} | dict(changes)))
    response = auth_client.post("/other-assets/balances/new", data=sent)
    assert response.status_code == 200
    assert sentence in visible_text(response.text)
    assert len(balances(portfolio)) == 1


def test_nought_is_an_amount(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    sent = fund_form(cost="0", value="0")
    assert auth_client.post("/other-assets/funds/new", data=sent).status_code == 302
    sent = balance_form(amount="0")
    assert auth_client.post("/other-assets/balances/new", data=sent).status_code == 302
    assert funds(portfolio)[0].value == 0
    assert balances(portfolio)[0].amount == 0


# --- changing and removing ----------------------------------------------------


def test_update_a_fund(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    number = add_fund(portfolio, age=200, remarks="at bank")
    path = f"/other-assets/funds/{number}/edit"
    page = auth_client.get(path).text
    assert field(page, "name") == "Harbour Growth Fund"
    assert field(page, "value") == "1200"
    # The stored date, which moves to today with a new figure.
    was = field(page, "as_of")
    assert was == (today() - timedelta(days=200)).isoformat()
    sent = fund_form(value="1,300", remarks="at bank", as_of=was, as_of_was=was)
    sent |= stamp(auth_client, path)
    response = auth_client.post(path, data=sent)
    assert response.status_code == 302
    [fund] = funds(portfolio)
    assert (fund.id, fund.value, fund.as_of) == (number, D("1300.00"), today())
    assert "Holding updated." in text_of(auth_client)


def test_update_a_balance(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    number = add_balance(portfolio, age=200)
    path = f"/other-assets/balances/{number}/edit"
    sent = balance_form(amount="6000", as_of="2024-05-05") | stamp(auth_client, path)
    assert auth_client.post(path, data=sent).status_code == 302
    [balance] = balances(portfolio)
    assert (balance.amount, balance.as_of) == (D("6000.00"), date(2024, 5, 5))
    assert "Balance updated." in text_of(auth_client)


def test_one_of_two_imported_duplicates_can_be_updated(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_balance(portfolio, amount="1")
    second = add_balance(portfolio, amount="2")
    add_balance(portfolio, "Special", "3")
    path = f"/other-assets/balances/{second}/edit"
    sent = balance_form(amount="20") | stamp(auth_client, path)
    assert auth_client.post(path, data=sent).status_code == 302
    assert [b.amount for b in balances(portfolio)] == [D(1), D(20), D(3)]
    # But it cannot be moved onto an account that has one.
    sent = balance_form(account="Special") | stamp(auth_client, path)
    response = auth_client.post(path, data=sent)
    assert "Update it instead." in response.text


def test_imported_funds_of_one_name_can_be_updated(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, "Maple Note")
    second = add_fund(portfolio, "Maple Note")
    path = f"/other-assets/funds/{second}/edit"
    sent = fund_form(name="Maple Note", value="7") | stamp(auth_client, path)
    assert auth_client.post(path, data=sent).status_code == 302


def test_an_imported_account_the_list_has_not(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add_balance(portfolio, "Education pot")
    page = auth_client.get(f"/other-assets/balances/{number}/edit").text
    assert re.search(r'<option value="Other"\s+selected', page)
    assert field(page, "account_name") == "Education pot"


def test_longer_imported_text_can_be_kept(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add_fund(portfolio, "N" * 150, remarks="r" * 300)
    path = f"/other-assets/funds/{number}/edit"
    page = auth_client.get(path).text
    assert 'maxlength="150"' in page
    assert 'maxlength="300"' in page
    sent = fund_form(name="N" * 150, remarks="r" * 300) | stamp(auth_client, path)
    assert auth_client.post(path, data=sent).status_code == 302


def test_an_imported_amount_finer_than_cents_is_said(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add_fund(portfolio, cost="10.005", value="33.3333333333")
    path = f"/other-assets/funds/{number}/edit"
    page = auth_client.get(path).text
    assert field(page, "cost") == "10.01"
    assert field(page, "value") == "33.33"
    seen = " ".join(re.sub(r"<[^>]+>", "", page).split())
    assert "The spreadsheet held S$ 10.005; saving stores S$ 10.01." in seen
    assert "saving stores S$ 33.33." in seen


@pytest.mark.parametrize("kind", ["funds", "balances"])
def test_delete_and_undo(
    auth_client: FlaskClient, portfolio: Portfolio, kind: str
) -> None:
    portfolio.rate("USD-SGD", "1.35")
    if kind == "funds":
        number = add_fund(portfolio, currency="USD", age=5, remarks="at bank")
    else:
        number = add_balance(portfolio, age=5, remarks="bank")
    read = funds if kind == "funds" else balances
    [before] = read(portfolio)
    path = f"/other-assets/{kind}/{number}/delete"
    assert (
        f"/other-assets/{kind}/{number}/delete"
        in auth_client.get(f"/other-assets/{kind}/{number}/edit").text
    )
    page = auth_client.get(path).text
    assert "You can undo it straight afterwards." in visible_text(page)
    sent = stamp(auth_client, path)
    response = auth_client.post(path, data=sent)
    assert response.status_code == 302
    assert read(portfolio) == []
    after = auth_client.get("/other-assets").text
    noun = "Holding" if kind == "funds" else "Balance"
    assert f"{noun} deleted." in visible_text(after)
    # Sent twice, it is done once and the way back is offered again.
    assert auth_client.post(path, data=sent).status_code == 302
    token = re.search(r'name="token" value="([^"]+)"', auth_client.get(path[:13]).text)
    assert token
    response = auth_client.post("/transactions/undo", data={"token": token[1]})
    assert response.location == "/other-assets"
    assert read(portfolio) == [before]


def test_removing_the_last_one_leaves_the_page_reading_right(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add_fund(portfolio)
    add_balance(portfolio, amount="10")
    path = f"/other-assets/funds/{number}/delete"
    auth_client.post(path, data=stamp(auth_client, path))
    seen = text_of(auth_client)
    assert "Outside the market you have S$ 10.00 in CPF and SRS." in seen
    assert "No other holdings yet." in seen


def test_a_page_gone_stale_changes_nothing(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add_fund(portfolio)
    path = f"/other-assets/funds/{number}/edit"
    first = stamp(auth_client, path)
    auth_client.post(path, data=fund_form(value="1") | stamp(auth_client, path))
    response = auth_client.post(path, data=fund_form(value="2") | first)
    assert response.status_code == 302
    assert funds(portfolio)[0].value == 1
    assert "This holding was changed or removed" in text_of(auth_client)


def test_what_is_not_there_is_not_found(auth_client: FlaskClient) -> None:
    for kind in ("funds", "balances"):
        for number in ("9", "99999999999999999999"):
            for what in ("edit", "delete"):
                path = f"/other-assets/{kind}/{number}/{what}"
                assert auth_client.get(path).status_code == 404, path


def test_a_form_without_its_id_is_not_saved(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add_fund(portfolio)
    for path, sent in (
        ("/other-assets/funds/new", fund_form(name="Maple Note")),
        ("/other-assets/balances/new", balance_form()),
        (f"/other-assets/funds/{number}/edit", fund_form(value="5")),
        (f"/other-assets/funds/{number}/delete", {}),
    ):
        response = auth_client.post(path, data=sent | {"submission_id": ""})
        assert response.status_code == 400, path
        assert "Reload the page and try again." in response.text
    assert [f.value for f in funds(portfolio)] == [D(1200)]
    assert balances(portfolio) == []


PATHS = [
    "/other-assets",
    "/other-assets/funds/new",
    "/other-assets/funds/1/edit",
    "/other-assets/funds/1/delete",
    "/other-assets/balances/new",
    "/other-assets/balances/1/edit",
    "/other-assets/balances/1/delete",
]


def test_every_page_needs_a_login(client: FlaskClient) -> None:
    for path in PATHS:
        response = client.get(path)
        assert response.status_code == 302, path
        assert "/login" in response.location
    assert client.post(PATHS[1], data=fund_form()).status_code == 302


def test_a_save_needs_the_csrf_token(csrf_app: Flask) -> None:
    client = csrf_app.test_client()
    token = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/login").text)
    assert token
    client.post(
        "/login",
        data={"username": USERNAME, "password": PASSWORD, "csrf_token": token[1]},
    )
    for path in PATHS[1:]:
        assert client.post(path, data=fund_form()).status_code == 400, path
