"""The transactions list and the entry flow. All figures here are invented."""

import re
import secrets
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio
from tests.routes.test_summary_routes import visible_text
from werkzeug.test import TestResponse

from domain.ledger import compute_position
from repository import instruments, transactions
from repository.transactions import TxnRow

NEW = "/transactions/new"
PREVIEW = "/api/transactions/preview"
TODAY = today().isoformat()
FUTURE = (today() + timedelta(days=1)).isoformat()


def form(instrument_id: int | str, **fields: str) -> dict[str, str]:
    """A submitted Buy of 100 units at 2, with ``fields`` changed."""
    return {
        "type": "Buy",
        "instrument_id": str(instrument_id),
        "date": "2024-03-01",
        "units": "100",
        "price": "2",
        "fees": "0",
        "split_new": "",
        "split_old": "",
        "remarks": "",
        "submission_id": secrets.token_urlsafe(16),  # a new form each time
    } | fields


def rows(portfolio: Portfolio) -> list[TxnRow]:
    return transactions.list_filtered(portfolio.conn, limit=-1)


def held(portfolio: Portfolio, instrument_id: int) -> tuple[Decimal, Decimal]:
    history = transactions.list_for_instrument(portfolio.conn, instrument_id)
    position = compute_position(history)
    return position.units, position.cost


def stamp(client: FlaskClient, txn_id: int | None) -> dict[str, str]:
    """What the edit page adds to its forms: which row, as it was then."""
    page = client.get(f"/transactions/{txn_id}/edit").text
    version = re.search(r'name="version" value="([^"]+)"', page)
    sent = {"submission_id": secrets.token_urlsafe(16)}
    return sent | ({"version": version[1]} if version else {})


def undo(client: FlaskClient, page: str) -> TestResponse:
    token = re.search(r'name="token" value="([^"]+)"', page)
    assert token, "no Undo button"
    return client.post(
        "/transactions/undo", data={"token": token[1]}, follow_redirects=True
    )


@pytest.fixture
def orchid(portfolio: Portfolio) -> int:
    """100 units that cost 100."""
    new_id = portfolio.instrument("Orchid Bank")
    portfolio.txn(new_id, "Buy", "100", "1")
    return new_id


def test_add_buy_updates_position(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    response = auth_client.post(NEW, data=form(orchid, fees="5", remarks="top up"))
    assert response.status_code == 302
    assert response.headers["Location"] == "/transactions"
    assert held(portfolio, orchid) == (Decimal(200), Decimal(305))
    assert rows(portfolio)[0].remarks == "top up"
    page = auth_client.get("/transactions").text
    assert "Buy saved." in page
    assert "Undo" in page
    assert "Buy 100 Orchid Bank S$ 205.00 at S$ 2.00" in visible_text(page)


@pytest.mark.parametrize(
    ("kind", "noun", "word"),
    [
        ("Buy", "buy", "Buy"),
        ("Sell", "sale", "Sale"),
        ("Div", "dividend", "Dividend"),
        ("Split", "split", "Split"),
    ],
)
def test_the_button_and_the_confirmations_use_the_same_word(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    orchid: int,
    kind: str,
    noun: str,
    word: str,
) -> None:
    blank = auth_client.get(NEW).text
    assert re.search(rf'<span data-for="{kind}">Save {noun}</span>', blank)
    data = form(orchid, type=kind, units="10", split_new="2", split_old="1")
    saved = auth_client.post(NEW, data=data, follow_redirects=True)
    assert f"{word} saved." in saved.text
    (row,) = [r for r in rows(portfolio) if r.date.isoformat() == "2024-03-01"]
    edit = auth_client.get(f"/transactions/{row.id}/edit").text
    assert f"Delete {noun}" in edit
    updated = auth_client.post(
        f"/transactions/{row.id}/edit",
        data=data | {"remarks": "changed"} | stamp(auth_client, row.id),
        follow_redirects=True,
    )
    assert f"{word} updated." in updated.text
    deleted = auth_client.post(
        f"/transactions/{row.id}/delete",
        data=stamp(auth_client, row.id),
        follow_redirects=True,
    )
    assert f"{word} deleted." in deleted.text


def test_add_with_new_instrument_creates_both(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    data = form(
        "new", new_name=" Cobalt Cloud ", new_market="USD", new_category="Growth"
    )
    assert auth_client.post(NEW, data=data).status_code == 302
    (row,) = rows(portfolio)
    assert (row.instrument_name, row.market_code) == ("Cobalt Cloud", "USD")


def test_new_instrument_that_exists_is_refused(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    data = form("new", new_name="orchid bank", new_market="SGD", new_category="Growth")
    response = auth_client.post(NEW, data=data)
    assert response.status_code == 200
    assert "choose it from the list" in response.text
    assert len(rows(portfolio)) == 1


@pytest.mark.parametrize(
    ("fields", "field", "message"),
    [
        ({"units": ""}, "units", "Enter a number"),
        ({"units": "abc"}, "units", "Enter a number"),
        ({"units": "-1"}, "units", "Must be more than 0"),
        ({"units": "0"}, "units", "Must be more than 0"),
        ({"units": "1.123456789"}, "units", "At most 8 decimal places"),
        ({"price": "0"}, "price", "Must be more than 0"),
        ({"price": "1.1234567"}, "price", "At most 6 decimal places"),
        ({"fees": "-1"}, "fees", "Must be 0 or more"),
        ({"date": FUTURE}, "date", "Date cannot be in the future"),
        ({"date": "soon"}, "date", "Enter a date"),
        (
            {"type": "Split", "split_new": "0", "split_old": "1"},
            "split_new",
            "Must be more than 0",
        ),
        (
            {"type": "Split", "split_new": "4", "split_old": "0"},
            "split_old",
            "Must be more than 0",
        ),
    ],
)
def test_add_rejects_bad_input(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    orchid: int,
    fields: dict[str, str],
    field: str,
    message: str,
) -> None:
    data = form(orchid, remarks="keep me") | fields
    response = auth_client.post(NEW, data=data)
    assert response.status_code == 200
    assert re.search(rf'id="{field}-error"[^>]*>{message}<', response.text)
    assert 'value="keep me"' in response.text
    assert f'value="{data[field]}"' in response.text
    assert len(rows(portfolio)) == 1


def test_missing_instrument_is_refused(auth_client: FlaskClient) -> None:
    for choice in ("", "99", "x", "9" * 30):
        response = auth_client.post(NEW, data=form(choice))
        assert response.status_code == 200
        assert "Choose an instrument" in response.text


def test_tomorrow_is_the_future(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    tomorrow = (today() + timedelta(days=1)).isoformat()
    response = auth_client.post(NEW, data=form(orchid, date=tomorrow))
    assert "Date cannot be in the future" in response.text
    assert len(rows(portfolio)) == 1
    assert auth_client.post(NEW, data=form(orchid, date=TODAY)).status_code == 302


def test_sell_more_than_held_is_refused(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    response = auth_client.post(NEW, data=form(orchid, type="Sell", units="101"))
    assert response.status_code == 200
    assert "You hold 100 on this date. You cannot sell 101." in response.text
    assert 'value="101"' in response.text
    assert len(rows(portfolio)) == 1


@pytest.mark.parametrize("price", ["", "abc"])
def test_an_oversale_is_said_whatever_else_is_wrong(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int, price: str
) -> None:
    data = form(orchid, type="Sell", units="101", price=price)
    response = auth_client.post(NEW, data=data)
    assert "You hold 100 on this date. You cannot sell 101." in response.text
    assert len(rows(portfolio)) == 1


def test_a_sale_dated_before_anything_was_held_is_refused(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    data = form(orchid, type="Sell", units="1", date="2023-12-31")
    response = auth_client.post(NEW, data=data)
    assert "You hold 0 on this date. You cannot sell 1." in response.text
    assert len(rows(portfolio)) == 1


def test_editing_a_sale_past_what_is_held_is_refused(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    portfolio.txn(orchid, "Sell", "80", "2", day="2024-02-01")
    before = rows(portfolio)
    sale = next(row for row in before if row.type == "Sell")
    data = form(orchid, type="Sell", units="101", date="2024-02-01")
    data |= stamp(auth_client, sale.id)
    response = auth_client.post(f"/transactions/{sale.id}/edit", data=data)
    assert response.status_code == 200
    assert "You hold 100 on this date. You cannot sell 101." in response.text
    assert rows(portfolio) == before


@pytest.mark.parametrize(
    ("kind", "units", "oversold"),
    [("Sell", "101", True), ("Sell", "100", False), ("Buy", "101", False)],
)
def test_the_preview_says_whether_it_is_an_oversale(
    auth_client: FlaskClient,
    orchid: int,
    kind: str,
    units: str,
    oversold: bool,
) -> None:
    # Before a price is typed, which is when the warning is first of use.
    data = form(orchid, type=kind, units=units, price="")
    found = auth_client.post("/api/transactions/preview", json=data).get_json()
    assert found["oversell"] is oversold


def test_split_is_stored_from_new_and_old_units(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    data = form(orchid, type="Split", split_new="1", split_old="3")
    assert auth_client.post(NEW, data=data).status_code == 302
    split = rows(portfolio)[0]
    assert split.split_ratio == Decimal(1) / Decimal(3)
    assert held(portfolio, orchid) == (Decimal("33.33333333"), Decimal(100))
    assert "1 for 3" in visible_text(auth_client.get("/transactions").text)
    edit = auth_client.get(f"/transactions/{split.id}/edit").text
    assert re.search(r'name="split_new"[^>]*value="1"', edit)
    assert re.search(r'name="split_old"[^>]*value="3"', edit)
    again = data | stamp(auth_client, split.id)
    assert (
        auth_client.post(f"/transactions/{split.id}/edit", data=again).status_code
        == 302
    )
    assert rows(portfolio)[0].split_ratio == split.split_ratio


def test_dividend_keeps_units_and_collects(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    data = form(orchid, type="Div", units="100", price="0.25", fees="")
    assert auth_client.post(NEW, data=data).status_code == 302
    row = rows(portfolio)[0]
    assert (row.units, row.price, row.fees) == (
        Decimal(100),
        Decimal("0.25"),
        Decimal(0),
    )
    assert held(portfolio, orchid) == (Decimal(100), Decimal(100))


def test_edit_changes_the_row(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    (row,) = rows(portfolio)
    page = auth_client.get(f"/transactions/{row.id}/edit").text
    assert re.search(r'name="units"[^>]*value="100"', page)
    assert "Delete buy" in page
    data = form(orchid, units="150", price="1", date="2024-01-02")
    data |= stamp(auth_client, row.id)
    response = auth_client.post(f"/transactions/{row.id}/edit", data=data)
    assert response.status_code == 302
    assert held(portfolio, orchid) == (Decimal(150), Decimal(150))
    assert [r.id for r in rows(portfolio)] == [row.id]


def test_edit_then_undo_restores_the_old_values(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    (before,) = rows(portfolio)
    data = form(orchid, units="150", remarks="changed") | stamp(auth_client, before.id)
    page = auth_client.post(
        f"/transactions/{before.id}/edit", data=data, follow_redirects=True
    ).text
    assert "Undone" in undo(auth_client, page).text
    assert rows(portfolio) == [before]


def test_edit_that_breaks_later_sale_is_refused(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    (buy,) = rows(portfolio)
    portfolio.txn(orchid, "Sell", "80", "2", day="2024-02-01")
    before = rows(portfolio)
    data = form(orchid, units="50", date="2024-01-02") | stamp(auth_client, buy.id)
    response = auth_client.post(f"/transactions/{buy.id}/edit", data=data)
    assert response.status_code == 200
    assert "This would break a later transaction" in response.text
    assert "only 50 held on 1 Feb 2024" in response.text
    assert rows(portfolio) == before


def test_delete_that_breaks_later_sale_is_refused(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    (buy,) = rows(portfolio)
    portfolio.txn(orchid, "Sell", "80", "2", day="2024-02-01")
    page = auth_client.get(f"/transactions/{buy.id}/edit").text
    assert "would break a later transaction" in page
    response = auth_client.post(
        f"/transactions/{buy.id}/delete",
        data=stamp(auth_client, buy.id),
        follow_redirects=True,
    )
    assert "would break a later transaction" in response.text
    # The later sale, named by its units and date.
    assert "Cannot sell 80 units: only 0 held on 1 Feb 2024" in response.text
    assert len(rows(portfolio)) == 2


def test_delete_then_undo_restores_row(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    portfolio.txn(orchid, "Buy", "5", "3", day="2024-01-02")
    before = rows(portfolio)
    first = before[-1]
    page = auth_client.post(
        f"/transactions/{first.id}/delete",
        data=stamp(auth_client, first.id),
        follow_redirects=True,
    ).text
    assert len(rows(portfolio)) == 1
    assert "Undone" in undo(auth_client, page).text
    assert rows(portfolio) == before


def test_add_then_undo_removes_row(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    before = rows(portfolio)
    page = auth_client.post(NEW, data=form(orchid), follow_redirects=True).text
    assert "Undone" in undo(auth_client, page).text
    assert rows(portfolio) == before
    # One use only.
    assert "Nothing to undo" in undo(auth_client, page).text


def test_undo_also_removes_a_newly_added_instrument(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    data = form("new", new_name="Cobalt Cloud", new_market="USD", new_category="Growth")
    page = auth_client.post(NEW, data=data, follow_redirects=True).text
    undo(auth_client, page)
    assert rows(portfolio) == []
    assert instruments.search(portfolio.conn, "") == []


def test_undo_leaves_a_row_that_changed_since(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    page = auth_client.post(NEW, data=form(orchid), follow_redirects=True).text
    portfolio.conn.execute("UPDATE transactions SET units = '7' WHERE price = '2'")
    portfolio.conn.commit()
    assert "changed since" in undo(auth_client, page).text
    assert len(rows(portfolio)) == 2


def preview(client: FlaskClient, data: dict[str, str]) -> Any:
    response = client.post(PREVIEW, json=data)
    assert response.status_code == 200
    return response.get_json()


def test_preview_returns_before_and_after(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    result = preview(auth_client, form(orchid))
    assert result["ok"] is True
    assert result["errors"] == {}
    assert result["before"] == {"units": "100", "avg_cost": "1.00"}
    assert result["after"] == {"units": "200", "avg_cost": "1.50"}
    assert (result["symbol"], result["total"]) == ("S$", "S$ 200.00")
    assert result["realised"] is None
    assert len(rows(portfolio)) == 1


def test_preview_reports_realised_for_sell(
    auth_client: FlaskClient, orchid: int
) -> None:
    result = preview(auth_client, form(orchid, type="Sell", units="40", fees="1"))
    assert result["realised"] == "+S$ 39.00"
    assert result["after"] == {"units": "60", "avg_cost": "1.00"}


def test_preview_gives_the_exact_units_held_on_the_date(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    portfolio.txn(orchid, "Buy", "1000.5", "1", day="2024-05-01")
    result = preview(auth_client, form(orchid, type="Sell", units=""))
    assert (result["ok"], result["held"]) == (False, "100")
    later = preview(auth_client, form(orchid, type="Sell", date=TODAY))
    assert later["held"] == "1100.5"  # plain digits: it goes back into the input


def test_preview_of_an_edit_replaces_the_row(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    (row,) = rows(portfolio)
    data = form(orchid, units="150", date="2024-01-02", txn_id=str(row.id))
    result = preview(auth_client, data)
    assert result["before"]["units"] == "100"
    assert result["after"]["units"] == "150"


def test_preview_and_save_agree_on_errors(
    auth_client: FlaskClient, orchid: int
) -> None:
    data = form(orchid, type="Sell", units="101")
    result = preview(auth_client, data)
    assert result["ok"] is False
    assert result["errors"]["units"] in auth_client.post(NEW, data=data).text


def test_preview_refuses_junk(auth_client: FlaskClient) -> None:
    assert auth_client.post(PREVIEW, json=["x"]).status_code == 400
    assert auth_client.post(PREVIEW, data="x").status_code == 400


def test_list_filters_by_year_and_type(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    portfolio.txn(orchid, "Div", "100", "0.5", day="2023-06-01")
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    portfolio.txn(cobalt, "Buy", "10", "20", day="2023-07-01")

    def listed(query: str) -> list[str]:
        html = auth_client.get(f"/transactions?{query}").text
        body = html.split('id="txn-list"')[1] if 'id="txn-list"' in html else ""
        shown = visible_text(body.split("</ul>")[0])
        return re.findall(r"\d{1,2} [A-Z][a-z]{2} \d{4}", shown)

    assert listed("") == ["2 Jan 2024", "1 Jul 2023", "1 Jun 2023"]
    assert listed("year=2023") == ["1 Jul 2023", "1 Jun 2023"]
    assert listed("year=2023&type=Div") == ["1 Jun 2023"]
    assert listed("market=USD") == ["1 Jul 2023"]
    assert listed(f"instrument={orchid}") == ["2 Jan 2024", "1 Jun 2023"]
    assert len(listed("year=x&type=y&instrument=z&page=-1")) == 3
    empty = auth_client.get("/transactions?year=1999").text
    assert "Nothing matches these filters" in empty
    assert "US$ 200.00" in auth_client.get("/transactions").text


def test_list_is_paged(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    for _ in range(50):
        portfolio.txn(orchid, "Buy", "1", "1", day="2023-01-01")
    first = auth_client.get("/transactions").text
    assert "page=2" in first
    assert "1 Jan 2023" in visible_text(auth_client.get("/transactions?page=2").text)


def test_new_form_preselects_the_instrument(
    auth_client: FlaskClient, orchid: int
) -> None:
    page = auth_client.get(f"{NEW}?instrument={orchid}").text
    assert re.search(rf'<option value="{orchid}"[^>]*selected', page)
    assert f'value="{TODAY}"' in page
    assert "js/txn_form.js" in page


def test_instrument_search_api(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "1500", "1")
    portfolio.instrument("Orchid Cloud", "USD")
    found = auth_client.get("/api/instruments?q=ORCH").get_json()
    assert [item["name"] for item in found] == ["Orchid Bank", "Orchid Cloud"]
    assert found[0] == {
        "id": orchid,
        "name": "Orchid Bank",
        "market_code": "SGD",
        "units": "1,500",
    }
    usd = auth_client.get("/api/instruments?q=orch&market=USD").get_json()
    assert [item["name"] for item in usd] == ["Orchid Cloud"]


def test_unknown_transaction_is_404(auth_client: FlaskClient) -> None:
    for path in ("/transactions/99/edit", f"/transactions/{'9' * 30}/edit"):
        assert auth_client.get(path).status_code == 404
    gone = auth_client.post(
        "/transactions/99/delete", data=stamp(auth_client, 99), follow_redirects=True
    )
    assert "changed or removed since you opened this page" in gone.text


@pytest.mark.parametrize(
    "path",
    [NEW, "/transactions/1/edit", "/transactions/1/delete", "/transactions/undo"],
)
def test_changes_need_a_csrf_token(csrf_app: Flask, path: str) -> None:
    assert csrf_app.test_client().post(path).status_code == 400
