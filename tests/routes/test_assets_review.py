"""What a review of the other assets pages found. All names and figures invented."""

import re
from contextlib import closing
from datetime import timedelta
from decimal import Decimal

import pytest
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio
from tests.routes.test_cash_routes import add as add_cash
from tests.routes.test_other_assets_routes import (
    add_balance,
    add_fund,
    balance_form,
    balances,
    field,
    fund_form,
    funds,
    long_date,
    stamp,
)
from tests.routes.test_summary_net_worth import block, summary
from tests.routes.test_summary_routes import statement, visible_text

from domain.snapshot import take_snapshot
from setup.config import Config
from setup.db import DB_FILENAME, connect

D = Decimal
TAKEN = "This account already has a balance. Update it instead."
HINT = "Moves to today when you change the amount."


def snapshot_row(config: Config) -> dict[str, str]:
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        take_snapshot(conn, today())
        row = conn.execute("SELECT * FROM snapshots").fetchone()
        return dict(row)


# --- the "as of" date on edit ------------------------------------------------

OLD = today() - timedelta(days=200)
THEIRS = (today() - timedelta(days=30)).isoformat()


def edit(
    client: FlaskClient, portfolio: Portfolio, kind: str, **changes: str
) -> object:
    """Send the edit page back as it stands but for ``changes``; the stored date."""
    if kind == "funds":
        number = add_fund(portfolio, age=200)
    else:
        number = add_balance(portfolio, age=200)
    path = f"/other-assets/{kind}/{number}/edit"
    page = client.get(path).text
    assert field(page, "as_of") == OLD.isoformat()
    assert field(page, "as_of_was") == OLD.isoformat()
    assert HINT in visible_text(page)
    if kind == "funds":
        sent = fund_form(cost="1000", value="1200")
    else:
        sent = balance_form(amount="5000")
    sent |= {"as_of": OLD.isoformat(), "as_of_was": OLD.isoformat()}
    sent |= changes | stamp(client, path)
    assert client.post(path, data=sent).status_code == 302
    [item] = funds(portfolio) if kind == "funds" else balances(portfolio)
    return item.as_of


@pytest.mark.parametrize(
    ("kind", "changes"),
    [
        ("funds", {"value": "1,300"}),
        ("funds", {"cost": "900"}),
        ("balances", {"amount": "6000"}),
    ],
)
def test_a_new_amount_is_of_today(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    kind: str,
    changes: dict[str, str],
) -> None:
    assert edit(auth_client, portfolio, kind, **changes) == today()


@pytest.mark.parametrize(
    ("kind", "changes"),
    [
        ("funds", {"value": "1,300", "as_of": THEIRS}),
        ("funds", {"as_of": THEIRS}),
        ("balances", {"amount": "6000", "as_of": THEIRS}),
        ("balances", {"as_of": THEIRS}),
    ],
)
def test_a_date_the_owner_changed_is_theirs(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    kind: str,
    changes: dict[str, str],
) -> None:
    assert str(edit(auth_client, portfolio, kind, **changes)) == THEIRS


@pytest.mark.parametrize(
    ("kind", "changes"),
    [
        ("funds", {"name": "Maple Note", "remarks": "moved"}),
        ("funds", {"currency": "USD"}),
        ("funds", {"value": "1,200.00"}),
        ("balances", {"remarks": "moved"}),
        ("balances", {"account": "SRS", "amount": "5,000.00"}),
    ],
)
def test_without_a_new_amount_the_date_stays(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    kind: str,
    changes: dict[str, str],
) -> None:
    assert edit(auth_client, portfolio, kind, **changes) == OLD


def test_an_amount_finer_than_cents_saved_as_shown_keeps_the_date(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add_balance(portfolio, amount="10.005", age=200)
    path = f"/other-assets/balances/{number}/edit"
    sent = balance_form(amount="10.01", as_of=OLD.isoformat())
    sent |= {"as_of_was": OLD.isoformat()} | stamp(auth_client, path)
    assert auth_client.post(path, data=sent).status_code == 302
    assert balances(portfolio)[0].as_of == OLD


def test_a_refused_edit_keeps_what_the_date_was(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add_fund(portfolio, age=200)
    path = f"/other-assets/funds/{number}/edit"
    sent = fund_form(value="lots", as_of=OLD.isoformat())
    sent |= {"as_of_was": OLD.isoformat()} | stamp(auth_client, path)
    page = auth_client.post(path, data=sent).text
    assert field(page, "as_of") == OLD.isoformat()
    assert field(page, "as_of_was") == OLD.isoformat()


def test_the_new_forms_have_no_hint(auth_client: FlaskClient) -> None:
    for path in ("/other-assets/funds/new", "/other-assets/balances/new"):
        page = auth_client.get(path).text
        assert HINT not in page
        assert "as_of_was" not in page


# --- stale figures on the summary --------------------------------------------


def test_one_stale_figure_of_each_kind(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, age=100)
    add_fund(portfolio, "Maple Note")
    add_balance(portfolio, age=91)
    seen = visible_text(summary(auth_client))
    fund_day = long_date(today() - timedelta(days=100))
    cpf_day = long_date(today() - timedelta(days=91))
    assert f"1 other holding has not been updated since {fund_day}." in seen
    assert f"1 CPF or SRS balance has not been updated since {cpf_day}." in seen


def test_several_stale_figures_of_each_kind(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, age=100)
    add_fund(portfolio, "Maple Note", age=200)
    for account, age in (("Ordinary", 91), ("SRS", 300), ("Special", 95)):
        add_balance(portfolio, account, age=age)
    add_balance(portfolio, "Medisave")
    seen = visible_text(summary(auth_client))
    fund_day = long_date(today() - timedelta(days=200))
    cpf_day = long_date(today() - timedelta(days=300))
    assert (
        "2 other holdings have not been updated lately. "
        f"The oldest figure is from {fund_day}." in seen
    )
    assert (
        "3 CPF or SRS balances have not been updated lately. "
        f"The oldest figure is from {cpf_day}." in seen
    )


# --- totals to the cent ------------------------------------------------------


def test_balances_are_rounded_before_they_are_added(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_balance(portfolio, "Ordinary", "1.005")
    add_balance(portfolio, "SRS", "1.005")
    page = auth_client.get("/other-assets").text
    assert statement(page) == "Outside the market you have S$ 2.02 in CPF and SRS."
    assert "Total in CPF and SRS S$ 2.02" in visible_text(page)
    assert block(summary(auth_client)) == [
        "CPF and SRS S$ 2.02",
        "Total with CPF and SRS S$ 2.02",
    ]


def test_the_summary_and_the_history_have_the_same_total(
    auth_client: FlaskClient, portfolio: Portfolio, config: Config
) -> None:
    held = portfolio.instrument("Orchid Bank", price="10.004")
    portfolio.txn(held, "Buy", "1", "10.004")
    add_cash(portfolio, "1.004")
    assert block(summary(auth_client)) == [
        "Listed holdings S$ 10.00",
        "Cash S$ 1.00",
        "Total S$ 11.00",
    ]
    row = snapshot_row(config)
    assert D(row["value"]) == D("11.00")
    assert D(row["cost"]) == D("11.00")
    assert D(row["cash"]) == D("1.00")
    assert D(row["unrealised"]) == 0


# --- a day without a fund's rate ---------------------------------------------


def test_a_skipped_day_is_said_without_listed_holdings(
    auth_client: FlaskClient, portfolio: Portfolio, config: Config
) -> None:
    add_fund(portfolio, currency="USD")
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        assert take_snapshot(conn, today()) == ("USD",)
    assert (
        "Today's history snapshot was skipped: no exchange rate for USD."
        in visible_text(summary(auth_client)).replace("&#39;", "'")
    )


def test_a_foreign_fund_alone_can_be_refreshed(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio)
    assert "Refresh prices" not in summary(auth_client)
    add_fund(portfolio, "Maple Note", currency="USD")
    assert "Refresh prices" in summary(auth_client)


# --- undo --------------------------------------------------------------------


def delete(client: FlaskClient, kind: str, number: int) -> str:
    """Delete a row and return the undo token."""
    path = f"/other-assets/{kind}/{number}/delete"
    assert client.post(path, data=stamp(client, path)).status_code == 302
    token = re.search(r'name="token" value="([^"]+)"', client.get("/other-assets").text)
    assert token
    return token[1]


def undo(client: FlaskClient, token: str) -> str:
    response = client.post("/transactions/undo", data={"token": token})
    assert response.location == "/other-assets"
    return client.get("/other-assets").text


def test_undo_does_not_make_a_second_fund_of_a_name(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    token = delete(auth_client, "funds", add_fund(portfolio, "Harbour <b>Fund"))
    add_fund(portfolio, "harbour <b>fund", value="7")
    page = undo(auth_client, token)
    assert "Not restored: a holding named Harbour &lt;b&gt;Fund already exists." in page
    assert "Harbour <b>Fund" not in page
    assert [f.value for f in funds(portfolio)] == [D(7)]


def test_undo_does_not_give_an_account_a_second_balance(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    token = delete(auth_client, "balances", add_balance(portfolio))
    add_balance(portfolio, amount="7")
    page = undo(auth_client, token)
    assert "Not restored: Ordinary already has a balance." in visible_text(page)
    assert [b.amount for b in balances(portfolio)] == [D(7)]


@pytest.mark.parametrize("kind", ["funds", "balances"])
def test_undo_puts_back_one_of_two_imported_namesakes(
    auth_client: FlaskClient, portfolio: Portfolio, kind: str
) -> None:
    add = add_fund if kind == "funds" else add_balance
    add(portfolio)
    token = delete(auth_client, kind, add(portfolio))
    assert "Undone." in visible_text(undo(auth_client, token))
    read = funds if kind == "funds" else balances
    assert len(read(portfolio)) == 2


# --- sentences ---------------------------------------------------------------


def test_only_left_out_funds_are_counted_in_words(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_fund(portfolio, currency="USD")
    assert statement(auth_client.get("/other-assets").text) == (
        "Outside the market you have 1 other holding, "
        "left out because it has no exchange rate."
    )
    add_fund(portfolio, "Maple Note", currency="USD")
    assert statement(auth_client.get("/other-assets").text) == (
        "Outside the market you have 2 other holdings, "
        "left out because they have no exchange rate."
    )
    add_balance(portfolio, amount="10")
    assert statement(auth_client.get("/other-assets").text) == (
        "Outside the market you have 2 other holdings, "
        "left out because they have no exchange rate, and S$ 10.00 in CPF and SRS."
    )


@pytest.mark.parametrize("what", ["cash", "fund", "balance"])
def test_without_listed_holdings_something_is_still_recorded(
    auth_client: FlaskClient, portfolio: Portfolio, what: str
) -> None:
    if what == "cash":
        add_cash(portfolio, "5")
    elif what == "fund":
        add_fund(portfolio)
    else:
        add_balance(portfolio)
    page = summary(auth_client)
    assert "Nothing recorded yet." not in page
    assert statement(page) == "You hold no listed investments yet."
    assert page.index("You hold no listed") < page.index("Everything together")


@pytest.mark.parametrize(
    ("path", "sent"),
    [
        ("/other-assets/funds/new", fund_form(cost="1.005")),
        ("/other-assets/funds/new", fund_form(value="1.005")),
        ("/other-assets/balances/new", balance_form(amount="1.005")),
    ],
)
def test_too_many_places_are_said(
    auth_client: FlaskClient, path: str, sent: dict[str, str]
) -> None:
    page = auth_client.post(path, data=sent).text
    assert "Enter at most 2 decimal places." in visible_text(page)


# --- names typed for an account ----------------------------------------------


@pytest.mark.parametrize(
    ("typed", "account"),
    [
        ("CPF Ordinary", "Ordinary"),
        ("ordinary ", "Ordinary"),
        ("cpf  oa-invest", "OA - Invest"),
        ("CPF SRS", "SRS"),
    ],
)
def test_a_listed_account_typed_by_hand_is_refused(
    auth_client: FlaskClient, portfolio: Portfolio, typed: str, account: str
) -> None:
    sent = balance_form(account="Other", account_name=typed)
    page = auth_client.post("/other-assets/balances/new", data=sent).text
    assert f"Choose {account} from the list." in visible_text(page)
    assert balances(portfolio) == []
    add_balance(portfolio, account)
    sent = balance_form(account="Other", account_name=typed)
    page = auth_client.post("/other-assets/balances/new", data=sent).text
    assert TAKEN in visible_text(page)
    assert len(balances(portfolio)) == 1


def test_other_is_not_a_name(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    sent = balance_form(account="Other", account_name=" other ")
    page = auth_client.post("/other-assets/balances/new", data=sent).text
    assert "Enter the account's name." in visible_text(page).replace("&#39;", "'")
    assert balances(portfolio) == []


def test_an_imported_name_like_a_listed_account_can_be_kept(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add_balance(portfolio, "CPF Ordinary")
    path = f"/other-assets/balances/{number}/edit"
    sent = balance_form(account="Other", account_name="CPF Ordinary", amount="7")
    sent |= stamp(auth_client, path)
    assert auth_client.post(path, data=sent).status_code == 302
    assert (balances(portfolio)[0].account, balances(portfolio)[0].amount) == (
        "CPF Ordinary",
        D(7),
    )
