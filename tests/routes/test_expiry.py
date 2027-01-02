"""Marking a holding as expired, and undoing that. All figures are invented.

The option: 2 units bought at US$ 168.50 with US$ 3.00 in fees, so it cost
US$ 340.00, which at US$ 1 = S$ 1.30 is S$ 442.00.
"""

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import PASSWORD, USERNAME, today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_summary_routes import visible_text
from werkzeug.test import TestResponse

from domain.holdings import load_holding
from domain.ledger import Position, compute_position
from feed.base import Quote
from repository import instruments, transactions
from repository.transactions import TxnRow

OPTION = "Northwind Tech Jan 2027 Call"
BOUGHT = "2026-03-02"
EXPIRY = "2026-12-18"
SHOWN = "18 Dec 2026"


@pytest.fixture
def option(portfolio: Portfolio) -> int:
    new_id = portfolio.instrument(OPTION, "USD")
    portfolio.txn(new_id, "Buy", "2", "168.50", day=BOUGHT, fees="3.00")
    portfolio.rate("USD-SGD", "1.30")
    return new_id


def _version(client: FlaskClient, path: str) -> str:
    found = re.search(r'name="version" value="([^"]+)"', client.get(path).text)
    assert found
    return found[1]


def _mark(
    client: FlaskClient, instrument_id: int, day: str = EXPIRY, **more: str
) -> TestResponse:
    path = f"/instruments/{instrument_id}/expire"
    data = {"date": day, "version": _version(client, path)} | sent() | more
    return client.post(path, data=data)


def _undo(client: FlaskClient, instrument_id: int) -> TestResponse:
    path = f"/instruments/{instrument_id}/unexpire"
    return client.post(path, data={"version": _version(client, path)} | sent())


def _rows(portfolio: Portfolio, instrument_id: int) -> list[TxnRow]:
    return transactions.list_filtered(
        portfolio.conn, instrument_id=instrument_id, limit=-1
    )


def _expired_on(portfolio: Portfolio, instrument_id: int) -> date | None:
    found = instruments.get(portfolio.conn, instrument_id)
    assert found
    return found.expired_on


def _position(portfolio: Portfolio, instrument_id: int) -> Position:
    history = transactions.list_for_instrument(portfolio.conn, instrument_id)
    return compute_position(history)


def _page(client: FlaskClient, path: str) -> str:
    return visible_text(client.get(path).text)


# --- the action and its confirmation -----------------------------------------


def test_a_held_instrument_offers_the_action(
    auth_client: FlaskClient, option: int
) -> None:
    page = auth_client.get(f"/instruments/{option}").text
    assert f'href="/instruments/{option}/expire"' in page
    assert "Mark as expired" in page
    assert "Undo expiry" not in page


def test_nothing_held_is_not_offered_the_action(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    portfolio.txn(option, "Sell", "2", "10", day="2026-04-01")
    assert "Mark as expired" not in auth_client.get(f"/instruments/{option}").text
    for path in ("expire", "unexpire"):
        response = auth_client.get(f"/instruments/{option}/{path}")
        assert response.headers["Location"] == f"/instruments/{option}"
    data = {"date": EXPIRY} | sent()
    auth_client.post(f"/instruments/{option}/expire", data=data)
    assert len(_rows(portfolio, option)) == 2
    assert _expired_on(portfolio, option) is None


def test_the_confirmation_says_what_will_happen(
    auth_client: FlaskClient, option: int
) -> None:
    page = auth_client.get(f"/instruments/{option}/expire").text
    assert (
        "This closes 2 units at no value. US$ 340.00 of cost becomes a realised loss."
    ) in visible_text(page).replace(" .", ".")
    assert f'value="{today().isoformat()}"' in page
    assert f'max="{today().isoformat()}"' in page
    # "Hide amounts" masks the figure: it goes through the money macro.
    bare = re.sub(r'<span class="amount-value">[^<]*</span>', "", page)
    assert "340.00" not in bare


def test_one_unit_is_singular(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    new_id = portfolio.instrument("Northwind Tech Jan 2027 Put", "USD")
    portfolio.txn(new_id, "Buy", "1", "5", day=BOUGHT)
    text = _page(auth_client, f"/instruments/{new_id}/expire")
    assert "This closes 1 unit at no value." in text


@pytest.mark.parametrize(
    ("day", "refusal"),
    [
        ("", "Enter a date"),
        ((today() + timedelta(days=1)).isoformat(), "Date cannot be in the future"),
        (
            "2026-03-01",
            "The date cannot be before the latest transaction, on 2 Mar 2026.",
        ),
    ],
)
def test_a_date_that_will_not_do_is_refused(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    option: int,
    day: str,
    refusal: str,
) -> None:
    response = _mark(auth_client, option, day)
    assert response.status_code == 200
    assert refusal in response.text
    assert len(_rows(portfolio, option)) == 1
    assert _expired_on(portfolio, option) is None


def test_the_day_of_the_latest_transaction_will_do(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    assert _mark(auth_client, option, BOUGHT).status_code == 302
    assert _position(portfolio, option).units == 0


def test_a_holding_changed_since_the_page_is_shown_again(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    path = f"/instruments/{option}/expire"
    data = {"date": EXPIRY, "version": _version(auth_client, path)} | sent()
    portfolio.txn(option, "Buy", "1", "10", day="2026-04-01")
    response = auth_client.post(path, data=data)
    assert response.status_code == 200
    text = visible_text(response.text)
    assert "This holding has changed since you opened this page." in text
    assert "This closes 3 units" in text
    assert _expired_on(portfolio, option) is None


# --- what saving does --------------------------------------------------------


def test_marking_closes_the_position_at_no_value(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    response = _mark(auth_client, option, cash_record="1", cash_rate="1.30")
    assert response.status_code == 302
    assert response.headers["Location"] == f"/instruments/{option}"

    closing, _buy = _rows(portfolio, option)
    assert (closing.type, closing.units, closing.price, closing.fees) == (
        "Sell",
        Decimal(2),
        Decimal(0),
        Decimal(0),
    )
    assert (closing.date, closing.remarks, closing.closing) == (
        date(2026, 12, 18),
        "Expired",
        "expiry",
    )
    assert _expired_on(portfolio, option) == date(2026, 12, 18)
    position = _position(portfolio, option)
    assert (position.units, position.cost) == (Decimal(0), Decimal(0))
    assert position.realised == Decimal("-340.00")
    # No money moved, whatever the cash box would have said.
    cash = portfolio.conn.execute("SELECT COUNT(*) FROM cash_entries").fetchone()
    assert cash[0] == 0

    page = _page(auth_client, f"/instruments/{option}")
    assert "Marked as expired." in page
    assert f"expired {SHOWN}" in page
    assert "Realised gain ▼ −US$ 340.00" in page
    assert "Expired, 2 units at no value" in page
    assert "Sell" not in page
    assert "Undo expiry" in page
    assert "Mark as expired" not in page


def test_the_summary_counts_the_loss_and_no_longer_wants_a_price(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    cobalt = portfolio.instrument("Cobalt Cloud", "USD", price="25")
    portfolio.txn(cobalt, "Buy", "10", "20", day=BOUGHT)
    assert "1 holding has no price" in _page(auth_client, "/")

    _mark(auth_client, option)

    text = _page(auth_client, "/")
    assert "has no price" not in text
    assert "Realised gain ▼ −S$ 442.00" in text  # 340 × 1.30
    assert "You hold S$ 325.00" in text  # 250 × 1.30
    assert "S$ 65.00" in text  # 325 − 260 more than it cost


def test_holdings_hide_it_unless_closed_ones_are_shown(
    auth_client: FlaskClient, option: int
) -> None:
    _mark(auth_client, option)
    hidden = _page(auth_client, "/holdings/USD")
    assert OPTION not in hidden
    assert "Show closed (1)" in hidden
    assert "no price" not in hidden

    shown = _page(auth_client, "/holdings/USD?closed=1")
    assert OPTION in shown
    assert f"expired {SHOWN}" in shown
    assert "0 units" in shown
    assert "▼ −US$ 340.00" in shown
    assert ">closed<" not in auth_client.get("/holdings/USD?closed=1").text


def test_the_transactions_list_says_it_expired(
    auth_client: FlaskClient, option: int
) -> None:
    _mark(auth_client, option)
    text = _page(auth_client, "/transactions")
    assert "Expired, 2 units at no value" in text
    assert OPTION in text
    assert "Sell 2" not in text
    assert "▼ −US$ 340.00" in text


def test_the_feed_is_not_asked_for_an_expired_ticker(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    portfolio.conn.execute(
        "UPDATE instruments SET ticker = 'NWND.OPT' WHERE id = ?", (option,)
    )
    portfolio.conn.commit()
    assert [i.id for i in instruments.list_for_feed(portfolio.conn)] == [option]

    _mark(auth_client, option)
    assert instruments.list_for_feed(portfolio.conn) == []
    asked: list[str] = []
    feed = app.extensions["feed"]
    real = feed.quote

    def quote(symbol: str) -> Quote:
        asked.append(symbol)
        found: Quote = real(symbol)
        return found

    feed.quote = quote
    auth_client.post("/prices/refresh", data=sent())
    assert "NWND.OPT" not in asked

    # Nor does saving its details, though it was never checked.
    asked.clear()
    data = {"category": "Growth", "sector": "Options", "ticker": "NWND.OPT"}
    response = auth_client.post(f"/instruments/{option}", data=data | sent())
    assert response.status_code == 302
    assert asked == []

    _undo(auth_client, option)
    assert [i.id for i in instruments.list_for_feed(portfolio.conn)] == [option]


def test_a_double_submit_writes_one_closing_entry(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    path = f"/instruments/{option}/expire"
    data = {"date": EXPIRY, "version": _version(auth_client, path)} | sent()
    first = auth_client.post(path, data=data)
    again = auth_client.post(path, data=data, follow_redirects=True)
    assert first.status_code == 302
    assert "already saved" in again.text
    assert len(_rows(portfolio, option)) == 2

    path = f"/instruments/{option}/unexpire"
    data = {"version": _version(auth_client, path)} | sent()
    auth_client.post(path, data=data)
    again = auth_client.post(path, data=data, follow_redirects=True)
    assert "already saved" in again.text
    assert len(_rows(portfolio, option)) == 1


def test_a_second_form_does_not_close_it_twice(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    path = f"/instruments/{option}/expire"
    version = _version(auth_client, path)
    for _ in range(2):
        data = {"date": EXPIRY, "version": version} | sent()
        auth_client.post(path, data=data)
    assert len(_rows(portfolio, option)) == 2
    response = auth_client.get(path, follow_redirects=True)
    assert f"This already expired on {SHOWN}." in response.text


# --- undoing it ---------------------------------------------------------------


def test_undo_confirms_and_puts_back_units_and_cost(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    _mark(auth_client, option)
    text = _page(auth_client, f"/instruments/{option}/unexpire")
    assert "This puts back 2 units and US$ 340.00 of cost." in text.replace(" .", ".")

    response = _undo(auth_client, option)
    assert response.headers["Location"] == f"/instruments/{option}"
    assert _expired_on(portfolio, option) is None
    assert len(_rows(portfolio, option)) == 1
    position = _position(portfolio, option)
    assert (position.units, position.cost, position.realised) == (
        Decimal(2),
        Decimal(340),
        Decimal(0),
    )
    page = _page(auth_client, f"/instruments/{option}")
    assert "Expiry undone." in page
    assert "Mark as expired" in page


def test_undo_restores_cost_exactly_after_a_split_and_a_sale(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    # 3 units for 301, split into 6, 2 sold at 60: 4 remain, cost 200.666...
    new_id = portfolio.instrument(OPTION, "USD")
    portfolio.txn(new_id, "Buy", "3", "100", day=BOUGHT, fees="1")
    portfolio.txn(new_id, "Split", "0", "0", day="2026-04-01", ratio="2")
    portfolio.txn(new_id, "Sell", "2", "60", day="2026-05-01")
    before = _position(portfolio, new_id)

    _mark(auth_client, new_id)
    closed = _position(portfolio, new_id)
    assert (closed.units, closed.cost) == (Decimal(0), Decimal(0))
    # Everything paid, 301, less the 120 that came back.
    assert closed.realised == Decimal(-181)

    _undo(auth_client, new_id)
    assert _position(portfolio, new_id) == before
    assert before.units == 4


def test_undo_is_refused_while_a_later_transaction_exists(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    _mark(auth_client, option)
    # The app lets none in, so this one is put straight into the database.
    portfolio.txn(option, "Buy", "1", "10", day="2026-12-21")
    text = _page(auth_client, f"/instruments/{option}/unexpire")
    assert f"Remove the transactions after {SHOWN} first." in text
    response = auth_client.post(f"/instruments/{option}/unexpire", data=sent())
    assert f"Remove the transactions after {SHOWN} first." in response.text
    assert _expired_on(portfolio, option) is not None
    assert len(_rows(portfolio, option)) == 3

    # And that one can be removed, as the sentence says.
    later = _rows(portfolio, option)[0]
    edit = f"/transactions/{later.id}/edit"
    data = {"version": _version(auth_client, edit)} | sent()
    auth_client.post(f"/transactions/{later.id}/delete", data=data)
    assert len(_rows(portfolio, option)) == 2
    assert _undo(auth_client, option).status_code == 302


# --- the closing entry, and the rest of the history ---------------------------


def test_the_closing_entry_explains_itself_and_cannot_be_changed(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    _mark(auth_client, option)
    closing = _rows(portfolio, option)[0]
    page = auth_client.get(f"/transactions/{closing.id}/edit")
    assert page.status_code == 200
    assert f"expired on {SHOWN}" in visible_text(page.text)
    assert f'href="/instruments/{option}"' in page.text
    assert "<form" not in page.text.split("<main")[1].split("</main>")[0]

    forged: dict[str, Any] = {
        "type": "Sell",
        "date": EXPIRY,
        "units": "2",
        "price": "9",
        "version": "x",
    }
    for data in (forged | sent(), forged):
        for action in ("edit", "delete"):
            response = auth_client.post(
                f"/transactions/{closing.id}/{action}", data=data
            )
            assert response.status_code == 404, action
    preview = auth_client.post(
        "/api/transactions/preview", json={"txn_id": str(closing.id)}
    )
    assert preview.status_code == 404
    assert _rows(portfolio, option)[0] == closing


def _trade(instrument_id: int, day: str, kind: str = "Buy") -> dict[str, str]:
    return {
        "type": kind,
        "instrument_id": str(instrument_id),
        "date": day,
        "units": "1",
        "price": "5",
    }


@pytest.mark.parametrize(
    ("day", "kind", "refusal"),
    [
        (EXPIRY, "Buy", f"This expired on {SHOWN}. Undo the expiry to add a later"),
        ("2026-12-21", "Sell", f"This expired on {SHOWN}. Undo the expiry to add"),
        ("2026-04-01", "Buy", "Undo the expiry first."),
        ("2026-04-01", "Div", "Undo the expiry first."),
    ],
)
def test_nothing_is_added_to_an_expired_instrument(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    option: int,
    day: str,
    kind: str,
    refusal: str,
) -> None:
    _mark(auth_client, option)
    form = _trade(option, day, kind)
    response = auth_client.post("/transactions/new", data=form | sent())
    assert response.status_code == 200
    assert refusal in response.text
    assert "You hold 0" not in response.text
    preview = auth_client.post("/api/transactions/preview", json=form)
    assert refusal in preview.get_json()["errors"]["form"]
    assert len(_rows(portfolio, option)) == 2


def test_earlier_transactions_are_not_edited_or_deleted(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    _mark(auth_client, option)
    buy = _rows(portfolio, option)[1]
    edit = f"/transactions/{buy.id}/edit"
    assert "Undo the expiry first." in auth_client.get(edit).text
    data = _trade(option, BOUGHT) | {"version": _version(auth_client, edit)}
    response = auth_client.post(edit, data=data | sent())
    assert "Undo the expiry first." in response.text
    data = {"version": _version(auth_client, edit)} | sent()
    response = auth_client.post(
        f"/transactions/{buy.id}/delete", data=data, follow_redirects=True
    )
    assert "Undo the expiry first." in response.text
    assert _rows(portfolio, option)[1] == buy


def test_an_old_undo_button_cannot_change_an_expired_instrument(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    form = _trade(option, "2026-04-01", "Div") | sent()
    auth_client.post("/transactions/new", data=form)
    with auth_client.session_transaction() as session:
        token = session["undo"]
    _mark(auth_client, option)
    response = auth_client.post(
        "/transactions/undo", data={"token": token}, follow_redirects=True
    )
    assert "Undo the expiry first." in response.text
    assert len(_rows(portfolio, option)) == 3


def test_a_refused_undo_works_once_the_expiry_is_undone(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    auth_client.post("/transactions/new", data=_trade(option, "2026-04-01") | sent())
    with auth_client.session_transaction() as session:
        token = session["undo"]
    _mark(auth_client, option)
    response = auth_client.post(
        "/transactions/undo", data={"token": token}, follow_redirects=True
    )
    assert "Undo the expiry first." in response.text
    with auth_client.session_transaction() as session:
        assert session["undo"] == token

    _undo(auth_client, option)
    response = auth_client.post(
        "/transactions/undo", data={"token": token}, follow_redirects=True
    )
    assert "Undone." in response.text
    assert "Nothing to undo." not in response.text
    assert len(_rows(portfolio, option)) == 1
    with auth_client.session_transaction() as session:
        assert "undo" not in session


def test_an_older_transaction_links_to_where_the_expiry_is_undone(
    auth_client: FlaskClient, option: int, portfolio: Portfolio
) -> None:
    buy = _rows(portfolio, option)[0]
    edit = f"/transactions/{buy.id}/edit"
    link = f'<a class="line-link" href="/instruments/{option}">Open {OPTION}</a>'
    assert link not in auth_client.get(edit).text

    _mark(auth_client, option)
    # Under the refusal of a change, and under that of a deletion.
    assert auth_client.get(edit).text.count(link) == 2


def test_an_expired_instrument_names_no_price_in_use(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = portfolio.instrument("Northwind Tech Jan 2027 Put", "USD", manual="4")
    portfolio.txn(new_id, "Buy", "1", "5", day=BOUGHT)
    portfolio.rate("USD-SGD", "1.30")
    assert "price-in-use" in auth_client.get(f"/instruments/{new_id}").text
    _mark(auth_client, new_id, day=today().isoformat())
    assert "price-in-use" not in auth_client.get(f"/instruments/{new_id}").text


def test_a_price_of_zero_is_still_refused_on_the_transaction_form(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    form = _trade(option, "2026-04-01", "Sell") | {"price": "0"}
    response = auth_client.post("/transactions/new", data=form | sent())
    assert "Must be more than 0" in response.text
    assert len(_rows(portfolio, option)) == 1


def test_an_expired_holding_is_closed_and_not_unpriced(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    _mark(auth_client, option)
    found = instruments.get(portfolio.conn, option)
    assert found
    holding = load_holding(portfolio.conn, found, today())
    assert holding.closed
    assert not holding.unpriced


# --- the usual guards ---------------------------------------------------------

PATHS = ("expire", "unexpire")


@pytest.mark.parametrize("path", PATHS)
def test_the_pages_need_a_login(
    client: FlaskClient, portfolio: Portfolio, option: int, path: str
) -> None:
    url = f"/instruments/{option}/{path}"
    for response in (client.get(url), client.post(url, data=sent())):
        assert response.status_code == 302
        assert "/login" in response.headers["Location"]
    assert len(_rows(portfolio, option)) == 1


def test_a_save_needs_the_csrf_token(csrf_app: Flask, config: Any) -> None:
    client = csrf_app.test_client()
    token = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/login").text)
    assert token
    login = {"username": USERNAME, "password": PASSWORD, "csrf_token": token[1]}
    client.post("/login", data=login)
    for path in PATHS:
        assert client.post(f"/instruments/1/{path}", data=sent()).status_code == 400


def test_a_save_needs_the_forms_own_id(
    auth_client: FlaskClient, portfolio: Portfolio, option: int
) -> None:
    url = f"/instruments/{option}/expire"
    response = auth_client.post(url, data={"date": EXPIRY})
    assert response.status_code == 400
    assert "This form could not be submitted." in response.text
    assert len(_rows(portfolio, option)) == 1

    _mark(auth_client, option)
    response = auth_client.post(f"/instruments/{option}/unexpire", data={})
    assert response.status_code == 400
    assert _expired_on(portfolio, option) is not None


@pytest.mark.parametrize("path", PATHS)
def test_an_instrument_that_is_not_there(auth_client: FlaskClient, path: str) -> None:
    for number in (999, 2**70):
        assert auth_client.get(f"/instruments/{number}/{path}").status_code == 404
        response = auth_client.post(f"/instruments/{number}/{path}", data=sent())
        assert response.status_code == 404
