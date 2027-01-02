"""The cash page, its form, and the summary's sentence. All figures invented."""

import re
import secrets
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import PASSWORD, USERNAME, today
from tests.routes.conftest import Portfolio
from tests.routes.test_summary_routes import statement, visible_text

from domain.cash import CashEntry
from repository import cash_entries, transactions
from setup import db

D = Decimal
TODAY = today().isoformat()
FUTURE = (today() + timedelta(days=1)).isoformat()


def form(**fields: str) -> dict[str, str]:
    """A submitted injection of 100, with ``fields`` changed."""
    return {
        "date": "2024-03-01",
        "flow": "Inflow",
        "sub_flow": "Money Injection",
        "amount": "100",
        "related_asset": "",
        "remarks": "",
        "submission_id": secrets.token_urlsafe(16),
    } | fields


def add(
    portfolio: Portfolio,
    amount: str,
    flow: str = "Inflow",
    day: str = "2024-03-01",
    sub_flow: str = "",
    **fields: Any,
) -> int:
    sub_flow = sub_flow or (
        "Money Injection" if flow == "Inflow" else "Money Withdrawal"
    )
    entry = CashEntry(
        None, date.fromisoformat(day), flow, sub_flow, D(amount), **fields
    )
    number = cash_entries.add(portfolio.conn, entry)
    portfolio.conn.commit()
    return number


def stored(portfolio: Portfolio) -> list[CashEntry]:
    return cash_entries.page(portfolio.conn, -1, 0)


def linked(portfolio: Portfolio) -> tuple[int, int]:
    """A trade and the entry it wrote."""
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "10", "2")
    [trade] = transactions.list_filtered(portfolio.conn)
    assert trade.id
    number = add(
        portfolio,
        "20",
        "Outflow",
        sub_flow="Purchase of Asset",
        related_asset="Orchid Bank",
        transaction_id=trade.id,
        link_role="trade",
    )
    return trade.id, number


def stamp(client: FlaskClient, number: int) -> dict[str, str]:
    page = client.get(f"/cash/{number}/edit").text
    version = re.search(r'name="version" value="([^"]+)"', page)
    assert version
    return {"version": version[1], "submission_id": secrets.token_urlsafe(16)}


def text_of(client: FlaskClient, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200
    return visible_text(response.text)


# --- the page ----------------------------------------------------------------


def test_an_empty_ledger_says_what_to_do(auth_client: FlaskClient) -> None:
    page = auth_client.get("/cash").text
    assert "No cash entries yet." in visible_text(page)
    assert 'href="/cash/new"' in page


def test_the_balance_is_a_sentence(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(portfolio, "12345.67")
    assert "You have S$ 12,345.67 in cash." in text_of(auth_client, "/cash")


def test_an_overdrawn_ledger_says_so_in_red(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(portfolio, "120", "Outflow")
    page = auth_client.get("/cash").text
    assert "Your cash ledger is S$ 120.00 overdrawn." in visible_text(page)
    assert re.search(r'class="statement loss"', page)


def test_a_line_of_the_ledger(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    first = add(portfolio, "500", day="2024-01-02", remarks="opening")
    add(
        portfolio,
        "200",
        "Outflow",
        "2024-02-03",
        "Purchase of Asset",
        related_asset="Orchid Bank",
    )
    add(
        portfolio,
        "1.5",
        day="2024-03-04",
        sub_flow="Dividend Income",
        related_asset="Orchid Bank",
    )
    page = auth_client.get("/cash").text
    seen = visible_text(page)
    # Newest first, each with the total after it.
    order = [
        "Dividend income, Orchid Bank",
        "+S$ 1.50",
        "Balance S$ 301.50",
        "Purchase of asset, Orchid Bank",
        "−S$ 200.00",
        "Balance S$ 300.00",
        "Money injection",
        "+S$ 500.00",
        "Balance S$ 500.00",
        "opening",
    ]
    places = [seen.index(part) for part in order[:6]]
    assert places == sorted(places)
    assert all(part in seen for part in order)
    assert f'href="/cash/{first}/edit"' in page
    # Green is for gains: money in and out are both plain, told by their sign.
    assert "row-figure gain" not in page
    assert "row-figure loss" not in page


def test_an_unlisted_pairing_is_shown_as_it_is(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(portfolio, "3", sub_flow="Purchase of Asset")
    add(portfolio, "4", "Outflow", sub_flow="CPF top-up")
    seen = text_of(auth_client, "/cash")
    assert "Purchase of asset" in seen
    assert "CPF top-up" in seen
    assert "You have −" not in seen


def test_a_trades_entry_leads_to_the_trade(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    trade, number = linked(portfolio)
    page = auth_client.get("/cash").text
    assert "from a trade" in visible_text(page)
    assert f'href="/transactions/{trade}/edit"' in page
    assert f"/cash/{number}/" not in page


def test_totals_run_on_across_pages(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    for number in range(1, 61):  # 60 entries, three to a date
        day = date(2024, 1, 1) + timedelta(days=number // 3)
        add(portfolio, "1", day=day.isoformat())
    first = text_of(auth_client, "/cash")
    second = text_of(auth_client, "/cash?page=2")
    totals = [re.findall(r"Balance S\$ ([\d.]+)", text) for text in (first, second)]
    assert totals[0] == [f"{n}.00" for n in range(60, 10, -1)]
    assert totals[1] == [f"{n}.00" for n in range(10, 0, -1)]
    assert "You have S$ 60.00 in cash." in second
    assert "Older entries" in first
    assert "Newer entries" not in first
    assert "Newer entries" in second
    assert "Older entries" not in second
    # Past the end is the last page, not a blank one.
    assert "Balance S$ 10.00" in text_of(auth_client, "/cash?page=99")


def test_a_long_ledger_takes_few_queries(
    auth_client: FlaskClient, portfolio: Portfolio, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(321):
        day = date(2023, 1, 1) + timedelta(days=number // 7)
        add(portfolio, "1", day=day.isoformat())
    asked: list[str] = []
    connect = db.connect

    def watched(path: Any) -> Any:
        conn = connect(path)
        conn.set_trace_callback(asked.append)
        return conn

    monkeypatch.setattr(db, "connect", watched)
    assert auth_client.get("/cash?page=3").status_code == 200
    reads = [s for s in asked if s.lstrip().startswith("SELECT")]
    assert 0 < len(reads) <= 6, reads


def test_amounts_can_be_hidden(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    add(portfolio, "120", "Outflow", remarks="rent")
    add(portfolio, "20")
    for path in ("/cash", "/", "/cash/1/delete"):
        page = auth_client.get(path).text
        # Every figure is inside the span that "Hide" masks.
        bare = re.sub(r'<span class="amount-value">[^<]*</span>', "", page)
        assert not re.search(r"S\$\s?\d", bare), path


# --- adding ------------------------------------------------------------------


def test_the_form_offers_todays_date_and_every_pairing(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.instrument("Orchid Bank")
    page = auth_client.get("/cash/new").text
    assert f'value="{TODAY}"' in page
    assert "Money in" in page
    assert "Money out" in page
    assert "Money in: Dividend income" in page
    assert "Money out: Purchase of asset" in page
    assert '<option value="Orchid Bank">' in page
    assert "Save entry" in page


def test_add_an_entry(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    response = auth_client.post(
        "/cash/new",
        data=form(
            flow="Outflow",
            sub_flow="Money Withdrawal",
            amount="12.35",
            related_asset="  Northwind   Tech ",
            remarks="rent",
        ),
        follow_redirects=True,
    )
    assert "Entry saved." in response.text
    [entry] = stored(portfolio)
    assert (entry.flow, entry.sub_flow, str(entry.amount)) == (
        "Outflow",
        "Money Withdrawal",
        "12.35",
    )
    assert (entry.related_asset, entry.remarks) == ("Northwind Tech", "rent")
    assert (entry.transaction_id, entry.link_role) == (None, None)


@pytest.mark.parametrize(
    ("fields", "sentence"),
    [
        ({"amount": ""}, "Enter the amount as a number, such as 1000.50."),
        ({"amount": "0"}, "Enter an amount above 0."),
        ({"amount": "0.004"}, "Enter the amount as a number, such as 1000.50."),
        ({"amount": "-5"}, "Enter an amount above 0."),
        ({"amount": "ten"}, "Enter the amount as a number, such as 1000.50."),
        ({"amount": "1" * 13}, "Number is too large"),
        ({"date": ""}, "Enter a date."),
        ({"date": "2024-02-30"}, "Enter a date."),
        ({"date": FUTURE}, "Dates in the future are not allowed."),
        ({"sub_flow": ""}, "Choose what the money was for."),
        # Without the script, any pairing can be sent.
        ({"sub_flow": "Money Withdrawal"}, "Choose what the money was for."),
        ({"flow": "Sideways"}, "Choose what the money was for."),
        ({"remarks": "x" * 501}, "At most 500 characters"),
        ({"related_asset": "x" * 201}, "At most 200 characters"),
    ],
)
def test_a_refused_entry(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    fields: dict[str, str],
    sentence: str,
) -> None:
    response = auth_client.post("/cash/new", data=form(**fields))
    assert response.status_code == 200
    assert sentence in visible_text(response.text)
    assert stored(portfolio) == []


def test_the_same_form_twice_writes_once(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    sent = form()
    auth_client.post("/cash/new", data=sent)
    again = auth_client.post("/cash/new", data=sent, follow_redirects=True)
    assert "already saved" in again.text
    assert len(stored(portfolio)) == 1


def test_a_form_without_its_id_writes_nothing(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    response = auth_client.post("/cash/new", data=form(submission_id=""))
    assert response.status_code == 400
    assert "could not be submitted" in response.text
    assert stored(portfolio) == []


# --- changing and deleting ---------------------------------------------------


def test_edit_an_entry(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    number = add(portfolio, "5", conversion_ratio=D("1.3"))
    page = auth_client.get(f"/cash/{number}/edit").text
    assert 'value="5"' in page
    assert f'href="/cash/{number}/delete"' in page
    sent = form(amount="7") | stamp(auth_client, number)
    response = auth_client.post(
        f"/cash/{number}/edit", data=sent, follow_redirects=True
    )
    assert "Entry updated." in response.text
    [entry] = stored(portfolio)
    assert (entry.id, entry.amount, entry.conversion_ratio) == (number, D(7), D("1.3"))
    again = auth_client.post(f"/cash/{number}/edit", data=sent, follow_redirects=True)
    assert "already saved" in again.text


def test_an_imported_pairing_must_be_chosen_again(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add(portfolio, "5", sub_flow="Purchase of Asset")
    sent = form(sub_flow="Purchase of Asset") | stamp(auth_client, number)
    response = auth_client.post(f"/cash/{number}/edit", data=sent)
    assert "Choose what the money was for." in response.text
    assert stored(portfolio)[0].sub_flow == "Purchase of Asset"


def test_an_entry_changed_elsewhere_is_left_alone(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add(portfolio, "5")
    old = stamp(auth_client, number)
    auth_client.post(
        f"/cash/{number}/edit", data=form(amount="6") | stamp(auth_client, number)
    )
    for action, data in [("edit", form(amount="9") | old), ("delete", old)]:
        data = data | {"submission_id": secrets.token_urlsafe(16)}
        response = auth_client.post(
            f"/cash/{number}/{action}", data=data, follow_redirects=True
        )
        assert "changed or removed since you opened this page" in response.text
    assert [e.amount for e in stored(portfolio)] == [D(6)]


def test_delete_asks_first_and_can_be_undone(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add(portfolio, "5", remarks="keep me", conversion_ratio=D("1.3"))
    add(portfolio, "6")
    before = stored(portfolio)
    asking = auth_client.get(f"/cash/{number}/delete")
    assert "Delete entry" in asking.text
    assert stored(portfolio) == before

    response = auth_client.post(
        f"/cash/{number}/delete",
        data=stamp(auth_client, number),
        follow_redirects=True,
    )
    assert "Entry deleted." in response.text
    assert len(stored(portfolio)) == 1
    token = re.search(r'name="token" value="([^"]+)"', response.text)
    assert token
    assert "Undo" in response.text

    undone = auth_client.post(
        "/transactions/undo", data={"token": token[1]}, follow_redirects=True
    )
    assert "Undone." in undone.text
    assert undone.request.path == "/cash"
    assert stored(portfolio) == before


def test_undo_after_the_id_was_taken_again(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add(portfolio, "5")
    response = auth_client.post(
        f"/cash/{number}/delete",
        data=stamp(auth_client, number),
        follow_redirects=True,
    )
    token = re.search(r'name="token" value="([^"]+)"', response.text)
    assert token
    add(portfolio, "8")  # SQLite gives it the id that has just come free
    auth_client.post("/transactions/undo", data={"token": token[1]})
    assert sorted(e.amount for e in stored(portfolio)) == [D(5), D(8)]


def test_a_trades_entry_is_not_changed_here(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    trade, number = linked(portfolio)
    for path in (f"/cash/{number}/edit", f"/cash/{number}/delete"):
        page = auth_client.get(path)
        assert page.status_code == 200
        assert "was written by a trade" in page.text
        assert f'href="/transactions/{trade}/edit"' in page.text
        assert 'name="amount"' not in page.text
        assert auth_client.post(path, data=form()).status_code == 404
    [entry] = stored(portfolio)
    assert entry.amount == D(20)


def test_no_such_entry(auth_client: FlaskClient) -> None:
    assert auth_client.get("/cash/9/edit").status_code == 404
    assert auth_client.get("/cash/9/delete").status_code == 404
    response = auth_client.post("/cash/9/delete", data=form(), follow_redirects=True)
    assert "changed or removed" in response.text


# --- who may, and from where -------------------------------------------------


def test_the_pages_need_a_login(client: FlaskClient) -> None:
    for path in ("/cash", "/cash/new", "/cash/1/edit", "/cash/1/delete"):
        response = client.get(path)
        assert response.status_code == 302
        assert "/login" in response.location
    assert client.post("/cash/new", data=form()).status_code == 302


def test_a_save_needs_the_csrf_token(csrf_app: Flask, config: Any) -> None:
    client = csrf_app.test_client()
    page = client.get("/login").text
    token = re.search(r'name="csrf_token" value="([^"]+)"', page)
    assert token
    client.post(
        "/login",
        data={"username": USERNAME, "password": PASSWORD, "csrf_token": token[1]},
    )
    for path in ("/cash/new", "/cash/1/edit", "/cash/1/delete"):
        assert client.post(path, data=form()).status_code == 400, path


# --- the summary and the navigation ------------------------------------------


def test_the_summary_mentions_the_cash(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    before = auth_client.get("/").text
    assert "in cash" not in before
    add(two_markets, "12345.67")
    page = auth_client.get("/").text
    seen = visible_text(page)
    assert "You also have S$ 12,345.67 in cash." in seen
    assert re.search(r'<a [^>]*href="/cash"[^>]*><span>You also have', page)
    # The holdings total is as it was.
    assert statement(page) == statement(before)
    assert statement(page).startswith("You hold S$ 1,525.00.")


def test_the_summary_says_when_cash_is_overdrawn(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    add(two_markets, "120", "Outflow")
    seen = text_of(auth_client, "/")
    assert "Your cash ledger is S$ 120.00 overdrawn." in seen
    assert "You also have" not in seen


def test_cash_with_no_holdings_is_still_mentioned(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(portfolio, "50")
    assert "You have S$ 50.00 in cash." in text_of(auth_client, "/")


def test_cash_is_in_both_navigations(auth_client: FlaskClient) -> None:
    page = auth_client.get("/cash").text
    top = page.split('class="top-nav', 1)[1].split("</nav>", 1)[0]
    bottom = page.split('class="bottom-nav', 1)[1].split("</nav>", 1)[0]
    assert re.findall(r'class="nav-link[^"]*"[^>]*>\s*([A-Za-z]+)<', top) == [
        "Summary",
        "Holdings",
        "Transactions",
        "Cash",
        "More",
    ]
    assert 'aria-current="page"' in top
    menu = bottom.split("dropdown-menu", 1)[1]
    assert re.findall(r'class="dropdown-item[^"]*"[^>]*>([^<]+)<', menu)[0] == "Cash"
    assert "dropdown-item active" in menu  # on the cash page
    assert "Cash" not in bottom.split("dropdown-menu", 1)[0]
