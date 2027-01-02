"""Trades writing the cash ledger. All figures here are invented."""

import re
import secrets
from datetime import date
from decimal import Decimal

import pytest
from flask.testing import FlaskClient
from tests.routes.conftest import Portfolio
from tests.routes.test_summary_routes import visible_text
from tests.routes.test_transaction_routes import NEW, PREVIEW, form, rows, stamp, undo

from domain.cash import CashEntry
from repository import cash_entries, instruments

D = Decimal
RATE_NEEDED = "Enter the exchange rate, or untick the cash ledger box."
RATE_OFFERED = "Check the exchange rate, then save again."


def cash(portfolio: Portfolio) -> list[CashEntry]:
    return cash_entries.page(portfolio.conn, -1, 0)[::-1]


def lines(portfolio: Portfolio) -> list[tuple[str, str, str, str | None]]:
    return [(e.flow, e.sub_flow, str(e.amount), e.link_role) for e in cash(portfolio)]


def ticked(instrument_id: int | str, **fields: str) -> dict[str, str]:
    """A Buy of 100 at 2 with 5 of fees, to go in the cash ledger."""
    return form(instrument_id, fees="5", cash_record="1") | fields


def trade_id(portfolio: Portfolio) -> int:
    [row] = rows(portfolio)
    assert row.id
    return row.id


def change(client: FlaskClient, txn_id: int, data: dict[str, str]) -> str:
    response = client.post(
        f"/transactions/{txn_id}/edit",
        data=data | stamp(client, txn_id),
        follow_redirects=True,
    )
    assert response.status_code == 200
    return response.text


@pytest.fixture
def orchid(portfolio: Portfolio) -> int:
    return portfolio.instrument("Orchid Bank")


@pytest.fixture
def cobalt(portfolio: Portfolio) -> int:
    """A US instrument, with US$ 1 = S$ 1.30 on file."""
    portfolio.rate("USD-SGD", "1.30")
    return portfolio.instrument("Cobalt Cloud", "USD")


# --- adding ------------------------------------------------------------------


def test_a_buy_takes_its_cost_with_fees_out_of_cash(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid))
    assert lines(portfolio) == [("Outflow", "Purchase of Asset", "205.00", "trade")]
    [entry] = cash(portfolio)
    assert entry.transaction_id == trade_id(portfolio)
    assert (entry.date, entry.related_asset) == (date(2024, 3, 1), "Orchid Bank")
    assert entry.conversion_ratio == D(1)


@pytest.mark.parametrize(
    ("kind", "sub_flow", "amount"),
    [("Sell", "Proceeds from Sale", "95.00"), ("Div", "Dividend Income", "100.00")],
)
def test_money_received_goes_into_cash(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    orchid: int,
    kind: str,
    sub_flow: str,
    amount: str,
) -> None:
    portfolio.txn(orchid, "Buy", "100", "1")
    # "Paid with new money" is for a buy only, and a dividend has no fees.
    auth_client.post(
        NEW, data=ticked(orchid, type=kind, units="50", cash_new_money="1")
    )
    expected = amount if kind == "Sell" else "100.00"
    assert lines(portfolio) == [("Inflow", sub_flow, expected, "trade")]


def test_paid_with_new_money_writes_the_injection_too(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid, cash_new_money="1"))
    assert lines(portfolio) == [
        ("Inflow", "Money Injection", "205.00", "injection"),
        ("Outflow", "Purchase of Asset", "205.00", "trade"),
    ]
    assert cash_entries.balance(portfolio.conn) == D(0)


def test_unticked_writes_nothing(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=form(orchid, cash_new_money="1"))
    assert len(rows(portfolio)) == 1
    assert cash(portfolio) == []


def test_a_split_writes_nothing(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    portfolio.txn(cobalt, "Buy", "100", "1")
    # Its fields are hidden, but are still sent.
    auth_client.post(
        NEW,
        data=ticked(
            cobalt,
            type="Split",
            split_new="2",
            split_old="1",
            cash_rate="",
            cash_new_money="1",
        ),
    )
    assert len(rows(portfolio)) == 2
    assert cash(portfolio) == []


def test_a_new_instrument_is_named_in_the_ledger(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    auth_client.post(
        NEW,
        data=ticked(
            "new", new_name="Lantern Utilities", new_market="SGD", new_category="Growth"
        ),
    )
    [entry] = cash(portfolio)
    assert entry.related_asset == "Lantern Utilities"


def test_the_same_form_twice_writes_one_entry(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    sent = ticked(orchid)
    auth_client.post(NEW, data=sent)
    auth_client.post(NEW, data=sent)
    assert len(rows(portfolio)) == 1
    assert len(cash(portfolio)) == 1


# --- exchange rates ----------------------------------------------------------


def test_the_form_offers_the_rate_on_file(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int, orchid: int
) -> None:
    page = auth_client.get(f"/transactions/new?instrument={cobalt}").text
    assert re.search(r'id="cash_rate"[^>]*value="1.3"', page)
    assert "Exchange rate to S$" in page
    assert re.search(r'id="cash_record"[^>]*checked', page)
    assert not re.search(r'id="cash_new_money"[^>]*checked', page)
    # The script fills it in for whichever instrument is chosen.
    assert re.search(r'data-currency="USD" data-rate="1.3"', page)


@pytest.mark.parametrize(("rate", "amount"), [("1.3", "266.50"), ("1.35125", "277.01")])
def test_a_foreign_trade_uses_the_rate_sent(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    cobalt: int,
    rate: str,
    amount: str,
) -> None:
    auth_client.post(NEW, data=ticked(cobalt, cash_rate=rate, cash_rate_for="USD"))
    [entry] = cash(portfolio)
    assert (str(entry.amount), entry.conversion_ratio) == (amount, D(rate))


def test_a_london_trade_is_in_us_dollars(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    meridian = portfolio.instrument("Meridian World Fund", "GBP")
    auth_client.post(NEW, data=ticked(meridian, cash_rate="2"))
    assert str(cash(portfolio)[0].amount) == "410.00"


def test_with_no_rate_on_file_one_must_be_typed(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    lotus = portfolio.instrument("Lotus Foundry", "TWD")
    page = auth_client.get(f"/transactions/new?instrument={lotus}").text
    assert re.search(r'id="cash_rate"[^>]*value=""', page)
    response = auth_client.post(NEW, data=ticked(lotus, cash_rate=""))
    assert RATE_NEEDED in response.text
    assert rows(portfolio) == []
    assert cash(portfolio) == []
    # Typed, or the box unticked, and it saves.
    auth_client.post(NEW, data=ticked(lotus, cash_rate="0.042"))
    assert str(cash(portfolio)[0].amount) == "8.61"
    auth_client.post(NEW, data=form(lotus, cash_rate=""))
    assert len(rows(portfolio)) == 2
    assert len(cash(portfolio)) == 1


@pytest.mark.parametrize(
    ("rate", "sentence"),
    [
        ("0", "Must be more than 0"),
        ("-1", "Must be more than 0"),
        ("one", "Enter a number"),
        ("1.123456789", "At most 8 decimal places"),
    ],
)
def test_a_rate_must_be_a_positive_number(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    cobalt: int,
    rate: str,
    sentence: str,
) -> None:
    response = auth_client.post(NEW, data=ticked(cobalt, cash_rate=rate))
    assert sentence in response.text
    assert rows(portfolio) == []


def test_a_form_without_the_rate_is_given_it_and_not_saved(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    # Without the script, choosing an instrument fills nothing in: the rate on
    # file is offered, never used unseen.
    response = auth_client.post(NEW, data=ticked(cobalt, cash_rate=""))
    assert RATE_OFFERED in response.text
    assert re.search(r'id="cash_rate"[^>]*value="1.3"', response.text)
    assert rows(portfolio) == []


def test_a_rate_offered_for_another_currency_is_not_used(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    portfolio.rate("TWD-SGD", "0.042")
    lotus = portfolio.instrument("Lotus Foundry", "TWD")
    # The page opened on a US instrument; another was chosen without script.
    response = auth_client.post(
        NEW, data=ticked(lotus, cash_rate="1.3", cash_rate_for="USD")
    )
    assert RATE_OFFERED in response.text
    assert re.search(r'id="cash_rate"[^>]*value="0.042"', response.text)
    assert rows(portfolio) == []


# --- editing -----------------------------------------------------------------


def test_the_edit_page_shows_what_was_written(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    auth_client.post(NEW, data=ticked(cobalt, cash_rate="1.4", cash_new_money="1"))
    page = auth_client.get(f"/transactions/{trade_id(portfolio)}/edit").text
    assert re.search(r'id="cash_record"[^>]*checked', page)
    assert re.search(r'id="cash_new_money"[^>]*checked', page)
    # The rate that was paid, not today's.
    assert re.search(r'id="cash_rate"[^>]*value="1.4"', page)


def test_a_trade_without_entries_is_left_without_them(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    portfolio.txn(cobalt, "Buy", "10", "1")  # as an imported one is
    page = auth_client.get(f"/transactions/{trade_id(portfolio)}/edit").text
    assert not re.search(r'id="cash_record"[^>]*checked', page)
    # Should the box be ticked, today's rate is there.
    assert re.search(r'id="cash_rate"[^>]*value="1.3"', page)


@pytest.mark.parametrize(
    ("fields", "expected", "day"),
    [
        ({"units": "200"}, ["405.00"], "2024-03-01"),
        ({"price": "3"}, ["305.00"], "2024-03-01"),
        ({"fees": "0"}, ["200.00"], "2024-03-01"),
        ({"date": "2024-02-01"}, ["205.00"], "2024-02-01"),
        ({"type": "Div", "units": "10"}, ["20.00"], "2024-03-01"),
    ],
)
def test_the_entries_follow_an_edit(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    orchid: int,
    fields: dict[str, str],
    expected: list[str],
    day: str,
) -> None:
    auth_client.post(NEW, data=ticked(orchid))
    first = cash(portfolio)
    change(auth_client, trade_id(portfolio), ticked(orchid) | fields)
    found = cash(portfolio)
    assert [str(e.amount) for e in found] == expected
    assert [e.date.isoformat() for e in found] == [day]
    # The same entry, changed, so that it keeps its place on its date.
    assert [e.id for e in found] == [e.id for e in first]
    if fields.get("type") == "Div":
        assert (found[0].flow, found[0].sub_flow) == ("Inflow", "Dividend Income")


def test_unticking_new_money_removes_the_injection_and_unticking_all_of_it(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid, cash_new_money="1"))
    txn = trade_id(portfolio)
    change(auth_client, txn, ticked(orchid))
    assert [e.link_role for e in cash(portfolio)] == ["trade"]
    change(auth_client, txn, form(orchid))
    assert cash(portfolio) == []


def test_changing_a_buy_to_a_split_removes_them(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    portfolio.txn(orchid, "Buy", "100", "1", day="2024-01-02")
    auth_client.post(NEW, data=ticked(orchid, cash_new_money="1"))
    txn = rows(portfolio)[0].id
    assert txn
    change(
        auth_client,
        txn,
        ticked(orchid, type="Split", split_new="2", split_old="1"),
    )
    assert rows(portfolio)[0].type == "Split"
    assert cash(portfolio) == []


def test_other_entries_are_never_touched(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    loose = CashEntry(None, date(2024, 3, 1), "Inflow", "Money Injection", D(9))
    cash_entries.add(portfolio.conn, loose)
    portfolio.conn.commit()
    [before] = cash(portfolio)
    auth_client.post(NEW, data=ticked(orchid))
    txn = trade_id(portfolio)
    change(auth_client, txn, ticked(orchid, units="1"))
    auth_client.post(f"/transactions/{txn}/delete", data=stamp(auth_client, txn))
    assert cash(portfolio) == [before]


def test_a_page_opened_before_the_rate_changed_cannot_overwrite_it(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    auth_client.post(NEW, data=ticked(cobalt, cash_rate="1.3"))
    txn = trade_id(portfolio)
    old = stamp(auth_client, txn)
    change(auth_client, txn, ticked(cobalt, cash_rate="1.5"))
    response = auth_client.post(
        f"/transactions/{txn}/edit",
        data=ticked(cobalt, cash_rate="1.3") | old,
        follow_redirects=True,
    )
    assert "changed or removed since you opened this page" in response.text
    assert cash(portfolio)[0].conversion_ratio == D("1.5")


# --- delete and undo ---------------------------------------------------------


def delete(client: FlaskClient, txn: int) -> str:
    response = client.post(
        f"/transactions/{txn}/delete",
        data=stamp(client, txn),
        follow_redirects=True,
    )
    assert "Buy deleted." in response.text
    return response.text


def test_delete_and_undo_restore_the_same_entries(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    auth_client.post(NEW, data=ticked(cobalt, cash_rate="1.41", cash_new_money="1"))
    before = cash(portfolio)
    page = delete(auth_client, trade_id(portfolio))
    assert cash(portfolio) == []

    assert "Undone." in undo(auth_client, page).text
    assert cash(portfolio) == before


def test_undo_of_a_delete_after_an_id_was_taken(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid))
    page = delete(auth_client, trade_id(portfolio))
    loose = CashEntry(None, date(2024, 3, 1), "Inflow", "Money Injection", D(9))
    cash_entries.add(portfolio.conn, loose)  # takes the freed id
    portfolio.conn.commit()
    assert "Undone." in undo(auth_client, page).text
    assert sorted(str(e.amount) for e in cash(portfolio)) == ["205.00", "9"]


def test_undo_of_an_edit_restores_the_entries(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    auth_client.post(NEW, data=ticked(cobalt, cash_rate="1.41", cash_new_money="1"))
    before = cash(portfolio)
    page = change(
        auth_client, trade_id(portfolio), ticked(cobalt, units="7", cash_rate="2")
    )
    assert cash(portfolio) != before
    assert "Undone." in undo(auth_client, page).text
    assert cash(portfolio) == before


def test_undo_of_an_edit_that_unticked_the_box(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid))
    before = cash(portfolio)
    page = change(auth_client, trade_id(portfolio), form(orchid, fees="5"))
    assert cash(portfolio) == []
    undo(auth_client, page)
    assert cash(portfolio) == before


def test_undo_of_an_add_takes_the_entries_too(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    page = auth_client.post(
        NEW, data=ticked(orchid, cash_new_money="1"), follow_redirects=True
    ).text
    assert "Undone." in undo(auth_client, page).text
    assert rows(portfolio) == []
    assert cash(portfolio) == []


# --- what is shown before saving ---------------------------------------------


def preview(client: FlaskClient, **body: str) -> dict[str, object]:
    response = client.post(PREVIEW, json=body)
    assert response.status_code == 200
    found = response.get_json()
    return {key: found[key] for key in found if key.startswith("cash_")}


NOTHING = {
    "cash_in": None,
    "cash_out": None,
    "cash_nil": False,
    "cash_removed": None,
    "cash_change": None,
    "cash_way": None,
}


def test_the_preview_says_what_goes_in_and_out(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    body = ticked(cobalt, cash_rate="1.5")
    assert preview(auth_client, **body) == NOTHING | {"cash_out": "S$ 307.50"}
    body["cash_new_money"] = "1"
    assert preview(auth_client, **body) == NOTHING | {
        "cash_in": "S$ 307.50",
        "cash_out": "S$ 307.50",
    }
    portfolio.txn(cobalt, "Buy", "100", "1")
    assert preview(auth_client, **body | {"type": "Sell"}) == NOTHING | {
        "cash_in": "S$ 292.50"
    }
    assert preview(auth_client, **form(cobalt)) == NOTHING
    assert preview(auth_client, **body | {"cash_rate": ""}) == NOTHING


def test_the_preview_of_an_edit_says_how_cash_changes(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid))
    txn = str(trade_id(portfolio))
    assert preview(auth_client, **ticked(orchid, txn_id=txn)) == NOTHING | {
        "cash_out": "S$ 205.00"
    }
    assert preview(auth_client, **ticked(orchid, txn_id=txn, price="3")) == NOTHING | {
        "cash_out": "S$ 305.00",
        "cash_change": "S$ 100.00",
        "cash_way": "down",
    }
    assert preview(auth_client, **form(orchid, txn_id=txn)) == NOTHING | {
        "cash_removed": "Its cash ledger entry is removed.",
        "cash_change": "S$ 205.00",
        "cash_way": "up",
    }


def test_the_edit_page_carries_the_preview_without_script(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid))
    txn = trade_id(portfolio)
    page = auth_client.get(f"/transactions/{txn}/edit").text
    # The words of a direction the trade does not go are there, but hidden.
    assert re.search(r'data-p="cash_in_part" hidden', page)
    assert re.search(r'data-p="cash_pair" hidden', page)
    seen = visible_text(page)
    assert "This records" in seen
    assert "S$ 205.00 out of cash ." in seen
    # And deleting says what it would do to the cash.
    assert re.search(r"Your cash balance goes up by S\$ 205.00", seen)


def test_the_instrument_of_an_edit_stays_in_the_ledger(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid))
    portfolio.conn.execute(
        "UPDATE instruments SET name = 'Orchid Group' WHERE id = ?", (orchid,)
    )
    portfolio.conn.commit()
    assert instruments.get(portfolio.conn, orchid)
    change(auth_client, trade_id(portfolio), ticked(orchid))
    assert cash(portfolio)[0].related_asset == "Orchid Group"


def test_a_form_without_its_id_writes_no_cash(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    response = auth_client.post(
        NEW, data=ticked(orchid, submission_id=secrets.token_hex(2))
    )
    assert response.status_code == 400
    assert cash(portfolio) == []
