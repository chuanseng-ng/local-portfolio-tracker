"""Faults found in review of the entry flow. All figures here are invented."""

import re
import sqlite3
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.routes.conftest import Portfolio
from tests.routes.test_summary_routes import visible_text
from tests.routes.test_transaction_routes import (
    NEW,
    PREVIEW,
    form,
    held,
    preview,
    rows,
    stamp,
    undo,
)
from werkzeug.test import TestResponse

from repository import transactions

CHANGED = "This transaction was changed or removed since you opened this page"
UNDO = "/transactions/undo"


@pytest.fixture
def orchid(portfolio: Portfolio) -> int:
    """100 units that cost 100."""
    new_id = portfolio.instrument("Orchid Bank")
    portfolio.txn(new_id, "Buy", "100", "1")
    return new_id


def hidden(page: str, name: str) -> str:
    found = re.search(rf'name="{name}" value="([^"]+)"', page)
    assert found, name
    return found[1]


def delete(client: FlaskClient, txn_id: int | None) -> TestResponse:
    return client.post(
        f"/transactions/{txn_id}/delete",
        data=stamp(client, txn_id),
        follow_redirects=True,
    )


def session_cookie(client: FlaskClient) -> str:
    cookie = client.get_cookie("portfolio_session")
    assert cookie
    return cookie.value


# --- undo -------------------------------------------------------------------


def test_the_same_undo_posted_twice_restores_one_row(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    (row,) = rows(portfolio)
    token = hidden(delete(auth_client, row.id).text, "token")
    # The second request is sent with the cookie the first one was sent with.
    cookie = session_cookie(auth_client)
    auth_client.post(UNDO, data={"token": token})
    auth_client.set_cookie("portfolio_session", cookie)
    again = auth_client.post(UNDO, data={"token": token}, follow_redirects=True)
    assert "Nothing to undo" in again.text
    assert rows(portfolio) == [row]


def test_undo_needs_the_token_of_the_latest_change(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    first = auth_client.post(NEW, data=form(orchid), follow_redirects=True).text
    auth_client.post(NEW, data=form(orchid, units="3"))
    before = rows(portfolio)
    for token in (hidden(first, "token"), "made-up", ""):
        response = auth_client.post(UNDO, data={"token": token}, follow_redirects=True)
        assert "Nothing to undo" in response.text
        assert rows(portfolio) == before


def test_undo_is_refused_when_later_transactions_depend_on_it(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    page = auth_client.post(NEW, data=form(orchid), follow_redirects=True).text
    portfolio.txn(orchid, "Sell", "150", "3", day="2024-04-01")
    before = rows(portfolio)
    assert "later transactions depend on it" in undo(auth_client, page).text
    assert rows(portfolio) == before


def test_only_the_latest_change_is_kept(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    for _ in range(3):
        auth_client.post(NEW, data=form(orchid))
    count = portfolio.conn.execute("SELECT COUNT(*) FROM undo_entries").fetchone()[0]
    assert count == 1


@pytest.mark.parametrize("action", ["delete", "edit"])
def test_undo_keeps_a_long_remark_and_the_cookie_small(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int, action: str
) -> None:
    remarks = "".join(chr(0x1F300 + i * 3) for i in range(200))
    auth_client.post(NEW, data=form(orchid, remarks=remarks))
    (added, _) = rows(portfolio)
    assert added.remarks == remarks
    if action == "delete":
        page = delete(auth_client, added.id).text
    else:
        data = form(orchid, remarks=remarks[::-1]) | stamp(auth_client, added.id)
        page = auth_client.post(
            f"/transactions/{added.id}/edit", data=data, follow_redirects=True
        ).text
    # A browser drops a cookie of more than about 4,000 bytes.
    assert len(session_cookie(auth_client)) < 1000
    assert "Undone" in undo(auth_client, page).text
    assert rows(portfolio)[0] == added


def test_undoing_a_delete_restores_when_it_was_recorded(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    portfolio.conn.execute("UPDATE transactions SET created_at = '2020-05-06 07:08:09'")
    portfolio.conn.commit()
    (row,) = rows(portfolio)
    undo(auth_client, delete(auth_client, row.id).text)
    stored = portfolio.conn.execute("SELECT created_at FROM transactions").fetchone()
    assert stored[0] == "2020-05-06 07:08:09"


# --- the same form sent twice -----------------------------------------------


def test_every_change_form_carries_its_own_submission_id(
    auth_client: FlaskClient, orchid: int
) -> None:
    ids = [hidden(auth_client.get(NEW).text, "submission_id") for _ in range(2)]
    edit = auth_client.get("/transactions/1/edit").text
    ids += re.findall(r'name="submission_id" value="([^"]+)"', edit)
    assert len(ids) == 4  # two new pages, then the edit and the delete forms
    assert len(set(ids)) == 4


def test_a_repeated_add_writes_once(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    sent = hidden(auth_client.get(NEW).text, "submission_id")
    data = form("new", new_name="Cobalt Cloud", new_market="USD", new_category="Growth")
    data["submission_id"] = sent
    cookie = session_cookie(auth_client)
    first = auth_client.post(NEW, data=data)
    # A double click: the browser drops the first answer and its cookie.
    auth_client.set_cookie("portfolio_session", cookie)
    second = auth_client.post(NEW, data=data)
    assert (second.status_code, second.headers["Location"]) == (
        302,
        first.headers["Location"],
    )
    assert len(rows(portfolio)) == 1
    page = auth_client.get("/transactions").text
    assert "Added Buy 100 Cobalt Cloud" in page
    undo(auth_client, page)
    assert rows(portfolio) == []


def test_a_used_form_says_that_changed_values_were_not_saved(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    """Going back to a saved form and changing it must not look like a save."""
    data = form(orchid, submission_id="a" * 22)
    auth_client.post(NEW, data=data, follow_redirects=True)
    response = auth_client.post(NEW, data=data | {"units": "5"}, follow_redirects=True)
    assert "this change was not" in response.text
    assert len(rows(portfolio)) == 2


def test_a_form_that_was_refused_can_be_sent_again(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    data = form(orchid, units="", submission_id="b" * 22)
    assert auth_client.post(NEW, data=data).status_code == 200
    assert auth_client.post(NEW, data=data | {"units": "5"}).status_code == 302
    assert len(rows(portfolio)) == 2


def test_old_submissions_are_pruned(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    portfolio.conn.execute(
        "INSERT INTO form_submissions (id, created_at, result_url) VALUES "
        "('old', datetime('now', '-25 hours'), '/'), "
        "('recent', datetime('now', '-23 hours'), '/')"
    )
    portfolio.conn.commit()
    auth_client.post(NEW, data=form(orchid, submission_id="c" * 22))
    stored = portfolio.conn.execute("SELECT id FROM form_submissions ORDER BY id")
    assert [row[0] for row in stored] == ["c" * 22, "recent"]


@pytest.mark.parametrize("action", ["edit", "delete"])
def test_a_repeated_edit_or_delete_is_not_an_error(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int, action: str
) -> None:
    (row,) = rows(portfolio)
    data = form(orchid, units="150") | stamp(auth_client, row.id)
    data["submission_id"] = "d" * 22
    path = f"/transactions/{row.id}/{action}"
    auth_client.post(path, data=data)
    after = rows(portfolio)
    response = auth_client.post(path, data=data, follow_redirects=True)
    assert response.status_code == 200
    assert CHANGED not in response.text
    assert ("Saved Buy 150" if action == "edit" else "Deleted Buy 100") in response.text
    assert rows(portfolio) == after


# --- a page left open -------------------------------------------------------


def test_ids_are_not_used_again(portfolio: Portfolio, orchid: int) -> None:
    (row,) = rows(portfolio)
    transactions.delete(portfolio.conn, row.id or 0)
    portfolio.txn(orchid, "Buy", "1", "1")
    assert rows(portfolio)[0].id != row.id


@pytest.mark.parametrize("action", ["edit", "delete"])
def test_a_page_for_a_removed_transaction_cannot_touch_another(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int, action: str
) -> None:
    (row,) = rows(portfolio)
    left_open = stamp(auth_client, row.id)
    delete(auth_client, row.id)
    auth_client.post(NEW, data=form(orchid, units="7", remarks="the new one"))
    before = rows(portfolio)
    response = auth_client.post(
        f"/transactions/{row.id}/{action}",
        data=form(orchid, units="999") | left_open,
        follow_redirects=True,
    )
    assert CHANGED in response.text
    assert rows(portfolio) == before


@pytest.mark.parametrize("action", ["edit", "delete"])
def test_a_page_for_a_since_edited_transaction_writes_nothing(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int, action: str
) -> None:
    (row,) = rows(portfolio)
    left_open = stamp(auth_client, row.id)
    portfolio.conn.execute("UPDATE transactions SET remarks = 'from elsewhere'")
    portfolio.conn.commit()
    before = rows(portfolio)
    for stale in (left_open, {}):
        response = auth_client.post(
            f"/transactions/{row.id}/{action}",
            data=form(orchid, units="999") | stale,
            follow_redirects=True,
        )
        assert CHANGED in response.text
        assert rows(portfolio) == before


# --- split terms ------------------------------------------------------------


def test_a_split_keeps_the_terms_typed_and_can_be_saved_again(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    data = form(orchid, type="Split", split_new="1.12345678", split_old="3")
    assert auth_client.post(NEW, data=data).status_code == 302
    split = rows(portfolio)[0]
    assert split.split_ratio == Decimal("1.12345678") / Decimal(3)
    stored = portfolio.conn.execute(
        "SELECT split_new, split_old FROM transactions WHERE type = 'Split'"
    ).fetchone()
    assert tuple(stored) == ("1.12345678", "3")
    assert "1.12345678 for 3" in visible_text(auth_client.get("/transactions").text)
    page = auth_client.get(f"/transactions/{split.id}/edit").text
    assert re.search(r'name="split_new"[^>]*value="1.12345678"', page)
    assert re.search(r'name="split_old"[^>]*value="3"', page)
    again = data | stamp(auth_client, split.id)
    response = auth_client.post(f"/transactions/{split.id}/edit", data=again)
    assert response.status_code == 302
    assert rows(portfolio)[0] == split


def test_terms_that_reduce_are_shown_as_typed(
    auth_client: FlaskClient, orchid: int
) -> None:
    auth_client.post(NEW, data=form(orchid, type="Split", split_new="4", split_old="2"))
    assert "4 for 2" in visible_text(auth_client.get("/transactions").text)


def test_a_split_must_have_its_terms(portfolio: Portfolio, orchid: int) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        portfolio.conn.execute(
            "INSERT INTO transactions "
            "(date, type, instrument_id, units, price, split_ratio) "
            "VALUES ('2024-01-02', 'Split', ?, '0', '0', '4')",
            (orchid,),
        )


# --- same-day order ---------------------------------------------------------


def test_an_edited_row_keeps_its_place_among_that_days_rows(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    portfolio.txn(orchid, "Sell", "40", "2")  # same day, after the buy of 100
    portfolio.txn(orchid, "Buy", "7", "1")  # and after the sale
    (later, sale, _) = rows(portfolio)
    data = form(orchid, type="Sell", units="100", date="2024-01-02")
    # Only the 100 bought before it count, not the 7 bought after.
    result = preview(auth_client, data | {"txn_id": str(sale.id)})
    assert result["held"] == "100"
    too_many = data | {"units": "101"} | stamp(auth_client, sale.id)
    response = auth_client.post(f"/transactions/{sale.id}/edit", data=too_many)
    assert "only 100 held" in response.text
    ok = data | stamp(auth_client, sale.id)
    assert auth_client.post(f"/transactions/{sale.id}/edit", data=ok).status_code == 302
    assert [row.id for row in rows(portfolio)] == [later.id, sale.id, 1]
    assert held(portfolio, orchid)[0] == Decimal(7)


# --- nonsense that must not be a 500 ----------------------------------------

HUGE = "9" * 5000


@pytest.mark.parametrize("choice", [HUGE, "1" * 13, "١"])
def test_an_instrument_id_that_is_no_id_is_a_field_error(
    auth_client: FlaskClient, choice: str
) -> None:
    response = auth_client.post(NEW, data=form(choice))
    assert response.status_code == 200
    assert "Choose an instrument" in response.text
    result = preview(auth_client, form(choice))
    assert result["errors"]["instrument_id"] == "Choose an instrument"


def test_huge_ids_in_addresses_and_previews(
    auth_client: FlaskClient, orchid: int
) -> None:
    for txn_id in (HUGE, "x", "-1"):
        response = auth_client.post(PREVIEW, json=form(orchid, txn_id=txn_id))
        assert response.status_code == 400, txn_id[:20]
    for path in (f"/transactions/{HUGE}/edit", f"/instruments/{HUGE}"):
        assert auth_client.get(path).status_code == 404
    assert auth_client.post(f"/transactions/{HUGE}/delete").status_code == 404
    assert auth_client.get(f"/transactions?instrument={HUGE}").status_code == 200
    assert auth_client.get(f"{NEW}?instrument={HUGE}").status_code == 200


@pytest.mark.parametrize("field", ["new_name", "remarks", "date", "units"])
def test_text_that_cannot_be_encoded_is_refused(
    auth_client: FlaskClient, app: Flask, orchid: int, field: str
) -> None:
    data = form("new", new_name="Cobalt", new_market="USD", new_category="Growth")
    # A lone surrogate, which only JSON can carry.
    response = auth_client.post(PREVIEW, json=data | {field: "\ud800"})
    assert response.status_code == 400
