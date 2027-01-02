"""The cash ledger's finer points: negative trades, the rate's date, order,
renames, typed amounts and imported entries. All figures here are invented."""

import re
from datetime import date, timedelta
from decimal import Decimal
from html.parser import HTMLParser

import pytest
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_cash_routes import add
from tests.routes.test_cash_routes import form as cash_form
from tests.routes.test_cash_routes import stamp as cash_stamp
from tests.routes.test_transaction_cash import (
    RATE_NEEDED,
    cash,
    change,
    delete,
    lines,
    preview,
    ticked,
    trade_id,
)
from tests.routes.test_transaction_routes import NEW, form, rows, undo

from domain.cash import CashEntry
from repository import cash_entries

D = Decimal
BAD_AMOUNT = "Enter the amount as a number, such as 1000.50."
CHECK_RATE = "Check the exchange rate, then save again."
SAVED_WITH = "The rate this trade was saved with."
NOT_FROM_DATE = (
    "This rate is not from the trade's date. Overtype it with the rate you paid."
)


def day_words(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


_VOID = {"br", "hr", "img", "input", "link", "meta", "path", "line", "rect"}


class _Shown(HTMLParser):
    """The words of a page that no ``hidden`` attribute covers."""

    def __init__(self) -> None:
        super().__init__()
        self.words: list[str] = []
        self.open: list[bool] = []  # for each open element, whether it hides

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _VOID:
            self.open.append("hidden" in dict(attrs))

    def handle_endtag(self, tag: str) -> None:
        if tag not in _VOID and self.open:
            self.open.pop()

    def handle_data(self, data: str) -> None:
        if not any(self.open):
            self.words.append(data)


def seen(html: str) -> str:
    """The words that are not hidden, single-spaced."""
    parser = _Shown()
    parser.feed(html)
    return " ".join("".join(parser.words).split())


def element(html: str, marker: str) -> str:
    """The opening tag that holds ``marker``."""
    found = re.search(rf"<[^<>]*{re.escape(marker)}[^<>]*>", html)
    assert found, marker
    return found[0]


@pytest.fixture
def orchid(portfolio: Portfolio) -> int:
    new_id = portfolio.instrument("Orchid Bank")
    return new_id


@pytest.fixture
def held(portfolio: Portfolio, orchid: int) -> int:
    portfolio.txn(orchid, "Buy", "100", "1")
    return orchid


@pytest.fixture
def cobalt(portfolio: Portfolio) -> int:
    portfolio.rate("USD-SGD", "1.30")
    return portfolio.instrument("Cobalt Cloud", "USD")


# --- a trade that nets below zero, or to nothing -----------------------------


def sale(instrument_id: int, price: str, **fields: str) -> dict[str, str]:
    return ticked(instrument_id, type="Sell", units="1", price=price) | fields


def last_txn(portfolio: Portfolio) -> int:
    found = max(row.id or 0 for row in rows(portfolio))
    return found


def test_fees_above_a_sales_proceeds_come_out_of_cash(
    auth_client: FlaskClient, portfolio: Portfolio, held: int
) -> None:
    sent_form = sale(held, "2")
    assert preview(auth_client, **sent_form)["cash_out"] == "S$ 3.00"
    auth_client.post(NEW, data=sent_form)
    assert lines(portfolio) == [("Outflow", "Money Withdrawal", "3.00", "trade")]
    [entry] = cash(portfolio)
    assert entry.remarks == "Fees above proceeds"

    txn = last_txn(portfolio)
    page = auth_client.get(f"/transactions/{txn}/edit").text
    assert "checked" in element(page, 'id="cash_record"')
    assert "This records S$ 3.00 out of cash." in seen(page)

    change(auth_client, txn, sale(held, "12"))
    assert lines(portfolio) == [("Inflow", "Proceeds from Sale", "7.00", "trade")]
    [after] = cash(portfolio)
    assert (after.id, after.remarks) == (entry.id, None)


def test_a_sale_that_nets_to_nothing_says_so(
    auth_client: FlaskClient, portfolio: Portfolio, held: int
) -> None:
    sent_form = sale(held, "5")
    found = preview(auth_client, **sent_form)
    assert found["cash_nil"] is True
    assert (found["cash_in"], found["cash_out"]) == (None, None)
    assert preview(auth_client, **sale(held, "6"))["cash_nil"] is False
    unticked = form(held, type="Sell", units="1", price="5", fees="5")
    assert preview(auth_client, **unticked)["cash_nil"] is False
    auth_client.post(NEW, data=sent_form)
    assert cash(portfolio) == []


# --- the rate's date ----------------------------------------------------------


def new_page(client: FlaskClient, instrument_id: int) -> str:
    return client.get(f"/transactions/new?instrument={instrument_id}").text


def refused_page(client: FlaskClient, data: dict[str, str]) -> str:
    return client.post(NEW, data=data | {"units": ""}).text


@pytest.mark.parametrize(("age", "warned"), [(0, False), (7, False), (8, True)])
def test_the_rate_on_file_shows_its_date(
    auth_client: FlaskClient, portfolio: Portfolio, age: int, warned: bool
) -> None:
    portfolio.rate("USD-SGD", "1.30", age_days=age)
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    page = new_page(auth_client, cobalt)
    from_day = day_words(today() - timedelta(days=age))
    assert f"Latest rate on file, from {from_day}." in seen(page)
    assert ("hidden" not in element(page, 'data-p="rate_warning"')) is warned
    assert NOT_FROM_DATE in page


@pytest.mark.parametrize(("offset", "warned"), [(7, False), (8, True)])
def test_a_trade_well_before_the_rates_date_is_warned(
    auth_client: FlaskClient, cobalt: int, offset: int, warned: bool
) -> None:
    day = (today() - timedelta(days=offset)).isoformat()
    page = refused_page(
        auth_client, ticked(cobalt, date=day, cash_rate="1.3", cash_rate_for="USD")
    )
    assert ("hidden" not in element(page, 'data-p="rate_warning"')) is warned


def test_an_overtyped_rate_is_not_called_the_one_on_file(
    auth_client: FlaskClient, cobalt: int
) -> None:
    page = refused_page(
        auth_client, ticked(cobalt, cash_rate="1.42", cash_rate_for="USD")
    )
    assert "hidden" in element(page, 'data-p="rate_note"')


def test_a_saved_rate_is_said_to_be_saved(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    auth_client.post(NEW, data=ticked(cobalt, cash_rate="1.42"))
    page = auth_client.get(f"/transactions/{trade_id(portfolio)}/edit").text
    assert SAVED_WITH in seen(page)
    assert "Latest rate on file" not in seen(page)
    assert "hidden" in element(page, 'data-p="rate_warning"')


# --- removing entries is said -------------------------------------------------


def test_removing_a_new_money_pair_is_mentioned(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid, cash_new_money="1"))
    txn = trade_id(portfolio)
    said = "Its 2 cash ledger entries are removed."
    found = preview(auth_client, **form(orchid, txn_id=str(txn)))
    assert (found["cash_removed"], found["cash_change"]) == (said, None)
    page = auth_client.get(f"/transactions/{txn}/edit").text
    assert f"{said} Your cash balance stays the same." in seen(page)
    assert (
        preview(auth_client, **ticked(orchid, txn_id=str(txn)))["cash_removed"] is None
    )


def test_removing_one_entry_is_mentioned(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid))
    txn = trade_id(portfolio)
    found = preview(auth_client, **form(orchid, txn_id=str(txn)))
    assert found["cash_removed"] == "Its cash ledger entry is removed."
    assert (found["cash_change"], found["cash_way"]) == ("S$ 205.00", "up")
    page = auth_client.get(f"/transactions/{txn}/edit").text
    assert (
        "Its cash ledger entry is removed. Your cash balance goes up by S$ 205.00"
        in seen(page)
    )


# --- order ---------------------------------------------------------------------


def test_new_money_goes_in_before_it_is_spent(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid, cash_new_money="1"))
    assert [e.link_role for e in cash(portfolio)] == ["injection", "trade"]
    first = cash(portfolio)
    change(
        auth_client, trade_id(portfolio), ticked(orchid, cash_new_money="1", price="3")
    )
    assert [(e.id, e.link_role) for e in cash(portfolio)] == [
        (e.id, e.link_role) for e in first
    ]


def test_new_money_added_on_edit_still_goes_in_first(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid))
    before = cash(portfolio)
    page = change(auth_client, trade_id(portfolio), ticked(orchid, cash_new_money="1"))
    assert [e.link_role for e in cash(portfolio)] == ["injection", "trade"]
    assert "Undone." in undo(auth_client, page).text
    assert cash(portfolio) == before


def test_an_older_pair_keeps_its_ids(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid))
    txn = trade_id(portfolio)
    [spent] = cash(portfolio)
    put = CashEntry(
        None,
        spent.date,
        "Inflow",
        "Money Injection",
        spent.amount,
        conversion_ratio=D(1),
        transaction_id=txn,
        link_role="injection",
    )
    cash_entries.add(portfolio.conn, put)
    portfolio.conn.commit()
    old = [(e.id, e.link_role) for e in cash(portfolio)]
    change(auth_client, txn, ticked(orchid, cash_new_money="1", price="3"))
    assert [(e.id, e.link_role) for e in cash(portfolio)] == old


def test_undo_of_a_delete_keeps_the_new_money_first(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid, cash_new_money="1"))
    page = delete(auth_client, trade_id(portfolio))
    add(portfolio, "9")  # takes a freed id
    undo(auth_client, page)
    roles = [e.link_role for e in cash(portfolio) if e.link_role]
    assert roles == ["injection", "trade"]


# --- renaming an instrument ----------------------------------------------------


def rename(client: FlaskClient, instrument_id: int, name: str) -> None:
    response = client.post(
        f"/instruments/{instrument_id}",
        data=sent() | {"name": name, "category": "Growth"},
        follow_redirects=True,
    )
    assert "Details saved." in response.text


def test_renaming_an_instrument_renames_its_trades_entries_only(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(NEW, data=ticked(orchid, cash_new_money="1"))
    add(portfolio, "9", related_asset="Orchid Bank")
    other = portfolio.instrument("Heron Foods")
    auth_client.post(NEW, data=ticked(other))
    rename(auth_client, orchid, "Orchid Group")
    assert sorted(str(e.related_asset) for e in cash(portfolio)) == [
        "Heron Foods",
        "Orchid Bank",  # typed by the owner, or imported
        "Orchid Group",
        "Orchid Group",
    ]


@pytest.mark.parametrize("how", ["delete", "edit"])
def test_undo_after_a_rename_uses_the_new_name(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int, how: str
) -> None:
    auth_client.post(NEW, data=ticked(orchid))
    txn = trade_id(portfolio)
    if how == "delete":
        page = delete(auth_client, txn)
    else:
        page = change(auth_client, txn, ticked(orchid, price="3"))
    rename(auth_client, orchid, "Orchid Group")
    assert "Undone." in undo(auth_client, page).text
    [entry] = cash(portfolio)
    assert (str(entry.amount), entry.related_asset) == ("205.00", "Orchid Group")


# --- typed amounts -------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("1,000", "1000.00"),
        ("1,000.50", "1000.50"),
        ("S$ 1,000.50", "1000.50"),
        ("S$12", "12.00"),
        (" 1234567.5 ", "1234567.50"),
        ("1.500", "1.50"),
    ],
)
def test_an_amount_as_the_app_prints_it(
    auth_client: FlaskClient, portfolio: Portfolio, typed: str, stored: str
) -> None:
    auth_client.post("/cash/new", data=cash_form(amount=typed))
    [entry] = cash(portfolio)
    assert str(entry.amount) == stored


@pytest.mark.parametrize(
    "typed", ["", "ten", "1e3", "1,00", "10,00.5", "US$ 5", "1 000"]
)
def test_other_text_is_not_an_amount(
    auth_client: FlaskClient, portfolio: Portfolio, typed: str
) -> None:
    response = auth_client.post("/cash/new", data=cash_form(amount=typed))
    assert BAD_AMOUNT in response.text
    assert cash(portfolio) == []


@pytest.mark.parametrize("typed", ["12.345", "0.004", "S$ 1,000.005"])
def test_an_amount_finer_than_cents_is_said(
    auth_client: FlaskClient, portfolio: Portfolio, typed: str
) -> None:
    response = auth_client.post("/cash/new", data=cash_form(amount=typed))
    assert "Enter at most 2 decimal places." in response.text
    assert cash(portfolio) == []


@pytest.mark.parametrize("typed", ["0", "0.00", "S$ 0", "-5", "−5", "-1,000"])
def test_zero_and_less_are_not_above_zero(auth_client: FlaskClient, typed: str) -> None:
    response = auth_client.post("/cash/new", data=cash_form(amount=typed))
    assert "Enter an amount above 0." in response.text


def test_the_rate_field_takes_separators(
    auth_client: FlaskClient, portfolio: Portfolio, cobalt: int
) -> None:
    auth_client.post(NEW, data=ticked(cobalt, cash_rate="S$ 1,000.5"))
    assert cash(portfolio)[0].conversion_ratio == D("1000.5")


def test_units_price_and_fees_take_separators(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(
        NEW, data=form(orchid, units="1,000", price="1,234.5", fees="1,000")
    )
    [row] = rows(portfolio)
    assert (row.units, row.price, row.fees) == (D(1000), D("1234.5"), D(1000))


# --- imported entries ----------------------------------------------------------

LONG = "33.333333333333336"


def test_an_imported_entry_can_be_saved_as_it_is(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add(portfolio, LONG, related_asset="A" * 200, remarks="r" * 500)
    page = auth_client.get(f"/cash/{number}/edit").text
    assert 'value="33.33"' in page
    assert "The spreadsheet held S$ 33.333333333…; saving stores S$ 33.33." in seen(
        page
    )
    assert 'maxlength="200"' in page
    assert 'maxlength="500"' in page
    assert str(cash(portfolio)[0].amount) == LONG  # nothing changes until saved

    response = auth_client.post(
        f"/cash/{number}/edit",
        data=cash_form(amount="33.33", related_asset="A" * 200, remarks="r" * 500)
        | cash_stamp(auth_client, number),
        follow_redirects=True,
    )
    assert "Entry updated." in response.text
    [entry] = cash(portfolio)
    assert str(entry.amount) == "33.33"
    assert "spreadsheet held" not in auth_client.get(f"/cash/{number}/edit").text


def test_an_amount_of_two_places_has_no_hint(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = add(portfolio, "33.500")
    assert "spreadsheet held" not in auth_client.get(f"/cash/{number}/edit").text


# --- the second save -----------------------------------------------------------


def test_a_filled_in_rate_asks_to_be_checked(
    auth_client: FlaskClient, cobalt: int
) -> None:
    response = auth_client.post(NEW, data=ticked(cobalt, cash_rate=""))
    assert CHECK_RATE in response.text
    assert RATE_NEEDED not in response.text


def test_with_no_rate_to_fill_in_the_first_message_stands(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    lotus = portfolio.instrument("Lotus Foundry", "TWD")
    response = auth_client.post(NEW, data=ticked(lotus, cash_rate=""))
    assert RATE_NEEDED in response.text
    assert CHECK_RATE not in response.text


# --- words and colour ----------------------------------------------------------


def test_a_buy_with_new_money_is_said_in_one_sentence(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    auth_client.post(
        NEW, data=ticked(orchid, cash_new_money="1", units="650", fees="0")
    )
    page = auth_client.get(f"/transactions/{trade_id(portfolio)}/edit").text
    assert (
        "This records S$ 1,300.00 of new money into cash and the same out for "
        "this buy. Your cash balance stays the same."
    ) in " ".join(seen(page).split())


@pytest.mark.parametrize("path", ["/cash", "/cash/{}/delete"])
def test_money_in_is_not_coloured_as_a_gain(
    auth_client: FlaskClient, portfolio: Portfolio, path: str
) -> None:
    number = add(portfolio, "5")
    page = auth_client.get(path.format(number)).text
    assert "+S$ 5.00" in page
    assert not re.search(r'class="row-figure[^"]*gain', page)
