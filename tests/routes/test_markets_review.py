"""What a review of the Markets page found."""

import sqlite3
from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.importer import workbook
from tests.restore import files, filled
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_import_routes import upload
from tests.routes.test_markets_routes import (
    add,
    change,
    code_of,
    generation,
    post,
    words,
)

from domain import market_rules
from feed.base import Quote
from feed.fake import FakeFeed
from repository import markets, settings
from restore import reader, service
from setup.db import connect
from setup.money import as_typed, parse_decimal

# --- 1: a fund is never in a currency no market has ---------------------------


def add_fund(portfolio: Portfolio, currency: str) -> int:
    cursor = portfolio.conn.execute(
        "INSERT INTO manual_holdings "
        "(name, currency, cost, current_value, as_of_date, kind) "
        "VALUES ('Maple Note', ?, '1000', '1100', '2024-01-02', 'fund')",
        (currency,),
    )
    portfolio.conn.commit()
    assert cursor.lastrowid
    return cursor.lastrowid


def funds(portfolio: Portfolio) -> list[str]:
    rows = portfolio.conn.execute("SELECT currency FROM manual_holdings")
    return [row[0] for row in rows]


def delete_fund(client: FlaskClient, fund: int) -> str:
    """Delete it and return the token of the way back."""
    page = client.get(f"/other-assets/funds/{fund}/delete").text
    version = page.split('name="version" value="')[1].split('"')[0]
    done = post(client, f"/other-assets/funds/{fund}/delete", version=version)
    return done.text.split('name="token" value="')[1].split('"')[0]


def test_a_change_of_currency_ends_the_way_back(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(auth_client)
    code = code_of(portfolio, "HKD")
    token = delete_fund(auth_client, add_fund(portfolio, "HKD"))

    change(auth_client, code, name="HKD", currency="JPY", symbol="")
    page = post(auth_client, "/transactions/undo", token=token)

    assert "Nothing to undo." in words(page.text)
    assert funds(portfolio) == []


def test_undo_does_not_bring_back_a_currency_no_market_has(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(auth_client)
    token = delete_fund(auth_client, add_fund(portfolio, "HKD"))
    # However the market came to be gone.
    portfolio.conn.execute("DELETE FROM markets WHERE currency = 'HKD'")
    portfolio.conn.commit()

    page = post(auth_client, "/transactions/undo", token=token)

    assert "Cannot undo: no market has HKD any more." in words(page.text)
    assert funds(portfolio) == []


def test_the_fund_form_keeps_a_currency_the_owner_did_not_change(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    fund = add_fund(portfolio, "HKD")  # no market has it

    form = auth_client.get(f"/other-assets/funds/{fund}/edit").text

    assert '<option value="HKD" selected>' in form
    version = form.split('name="version" value="')[1].split('"')[0]
    page = post(
        auth_client,
        f"/other-assets/funds/{fund}/edit",
        version=version,
        name="Maple Note",
        kind="fund",
        currency="HKD",
        cost="1000",
        value="1100",
        as_of="2024-01-02",
        as_of_was="2024-01-02",
        remarks="kept",
    )
    assert "No market has HKD. Add one on Markets" in words(page.text)
    assert funds(portfolio) == ["HKD"]


def test_an_export_with_a_fund_no_market_can_hold_is_refused(tmp_path: Path) -> None:
    filled.make(tmp_path / "source.db")
    with closing(connect(tmp_path / "source.db")) as conn:
        conn.execute("UPDATE manual_holdings SET currency = 'HKD'")
        conn.commit()
        data = files.export(conn)

    with pytest.raises(reader.Refused) as refused:
        service.prepare(reader.read(data))

    assert "no market has its currency" in str(refused.value)


# --- 2: the picker is filled from the markets that are offered ----------------


def test_hidden_markets_do_not_use_up_the_pickers_ten(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    for number in range(12):
        portfolio.instrument(f"A{number:02} Bank", "USD")
    portfolio.instrument("Zed Bank")
    post(auth_client, "/markets/USD/hide")

    found = auth_client.get("/api/instruments?q=Bank").json

    assert found is not None
    assert [item["name"] for item in found] == ["Zed Bank"]


# --- 3: no symbol changes what an amount means --------------------------------


@pytest.mark.parametrize(
    "symbol", [".", "Fr.", ".k", ",", "+$", "$-", "−", "$1", "H\u200bK"]
)
def test_symbols_that_could_be_read_as_a_number_are_refused(
    auth_client: FlaskClient, portfolio: Portfolio, symbol: str
) -> None:
    add(auth_client, "HKD", "HKD", symbol)

    assert len(markets.list_markets(portfolio.conn)) == 4


@pytest.mark.parametrize("symbol", ["S$", "HK$", "CN¥", "Rp", "R.M", "K D", "₩"])
@pytest.mark.parametrize("amount", [".5", "5", "1,234.5", "-5"])
def test_an_accepted_symbol_leaves_an_amount_as_it_is(
    auth_client: FlaskClient, portfolio: Portfolio, symbol: str, amount: str
) -> None:
    add(auth_client, "HKD", "HKD", symbol)
    stored = markets.list_markets(portfolio.conn)[-1].symbol
    assert stored == symbol

    plain = as_typed(amount)

    assert as_typed(amount, symbol) == plain
    assert as_typed(f"{symbol} {amount}", symbol) == plain
    assert as_typed(f"{symbol}{amount}", symbol) == plain
    if not amount.startswith("-"):
        assert parse_decimal(plain, max_dp=2) == Decimal(amount.replace(",", ""))


# --- 4: the symbol follows the currency unless the owner chose it -------------


def test_the_usual_symbol_follows_the_currency(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(auth_client)
    code = code_of(portfolio, "HKD")

    change(auth_client, code, name="HKD", currency="JPY", symbol="HK$")

    assert markets.list_markets(portfolio.conn)[-1].symbol == "¥"


def test_the_owners_own_symbol_is_kept(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(auth_client, "HKD", "HKD", "$HK")
    code = code_of(portfolio, "HKD")

    change(auth_client, code, name="HKD", currency="JPY", symbol="$HK")

    assert markets.list_markets(portfolio.conn)[-1].symbol == "$HK"


# --- 5: a form made before a market changed saves nothing ---------------------


@pytest.mark.parametrize(
    ("path", "fields"),
    [
        ("/markets/new", {"name": "HKD", "currency": "HKD", "symbol": ""}),
        ("/markets/TWD/hide", {}),
        ("/markets/TWD/up", {}),
        ("/markets/TWD/remove", {}),
    ],
)
def test_every_change_of_a_market_makes_open_forms_old(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    path: str,
    fields: dict[str, str],
) -> None:
    before = generation(auth_client)

    post(auth_client, path, **fields)

    assert generation(auth_client) != before


def test_renaming_and_showing_make_open_forms_old_too(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    before = generation(auth_client)
    change(auth_client, "TWD", name="T", currency="TWD", symbol="NT$")
    renamed = generation(auth_client)
    post(auth_client, "/markets/TWD/unhide")

    assert renamed != before
    assert generation(auth_client) != renamed


def test_a_trade_form_left_open_across_a_currency_change_saves_nothing(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    opened = generation(auth_client)
    change(auth_client, "TWD", name="TWD", currency="JPY", symbol="")

    page = auth_client.post(
        "/transactions/new",
        data={
            **sent(),
            "generation": opened,
            "type": "Buy",
            "instrument_id": "new",
            "new_name": "Harbour Bank",
            "new_market": "TWD",
            "new_category": "Growth",
            "date": "2024-08-01",
            "units": "1",
            "price": "55",
        },
    )

    assert page.status_code == 409
    count = portfolio.conn.execute("SELECT COUNT(*) FROM instruments").fetchone()[0]
    assert count == 0


class _Meanwhile(FakeFeed):
    """A feed that answers after the owner has done something with the markets."""

    def __init__(self, quote: Quote, client: FlaskClient, url: str) -> None:
        super().__init__({quote.symbol: quote})
        self.client, self.url = client, url

    def quote(self, symbol: str) -> Quote:
        post(self.client, self.url)
        return super().quote(symbol)


@pytest.mark.parametrize("action", ["remove", "hide"])
def test_a_market_changed_while_the_ticker_was_looked_up_takes_nothing(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio, action: str
) -> None:
    opened = generation(auth_client)
    quote = Quote("2330.TW", "Chip", "TWD", Decimal(55), today() - timedelta(1))
    app.extensions["feed"] = _Meanwhile(quote, auth_client, f"/markets/TWD/{action}")

    page = auth_client.post(
        "/instruments/new",
        data={
            **sent(),
            "generation": opened,
            "market": "TWD",
            "name": "Chip",
            "category": "Growth",
            "ticker": "2330.TW",
            "confirmed_ticker": "2330.TW",
            "shown_currency": "TWD",
            "shown_market": "TWD",
        },
    )

    assert page.status_code == 409
    assert "Nothing was saved" in words(page.text)
    count = portfolio.conn.execute("SELECT COUNT(*) FROM instruments").fetchone()[0]
    assert count == 0


# --- names, the import, moving and the order ----------------------------------


@pytest.mark.parametrize("name", ["\u200b", "HK\u200d", "A\x07B"])
def test_a_name_with_hidden_characters_is_refused(
    auth_client: FlaskClient, portfolio: Portfolio, name: str
) -> None:
    page = add(auth_client, name)

    assert "Use a name without hidden characters." in words(page.text)
    assert len(markets.list_markets(portfolio.conn)) == 4


def test_the_import_says_the_name_a_market_comes_back_under(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.conn.execute("DELETE FROM markets WHERE code = 'GBP'")
    markets.create(portfolio.conn, currency="GBP", symbol="£", label="UK")
    portfolio.conn.commit()

    page = upload(auth_client, workbook.build())

    assert (
        "The UK market was removed, so it is added again as UK 2, since another "
        "market is called UK." in words(page.text)
    )


def test_after_a_move_the_button_keeps_the_focus(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    page = post(auth_client, "/markets/USD/down").text

    form = page.split('action="/markets/USD/down"')[1].split("</form>")[0]
    assert "autofocus" in form
    assert page.count("autofocus") == 1


def test_at_the_end_the_focus_goes_to_the_way_back(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    page = post(auth_client, "/markets/USD/up").text

    form = page.split('action="/markets/USD/down"')[1].split("</form>")[0]
    assert "autofocus" in form


def orders(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    rows = conn.execute(
        "SELECT sort_order, typeof(sort_order) FROM markets ORDER BY sort_order"
    )
    return [(row[0], row[1]) for row in rows]


def test_adding_and_removing_number_the_order_again(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    portfolio.conn.execute(
        "UPDATE markets SET sort_order = 9223372036854775807 WHERE code = 'TWD'"
    )
    portfolio.conn.commit()

    add(auth_client)

    assert orders(portfolio.conn) == [(place, "integer") for place in range(1, 6)]
    post(auth_client, "/markets/USD/remove")
    assert orders(portfolio.conn) == [(place, "integer") for place in range(1, 5)]


@pytest.mark.parametrize("value", [2**63 - 1, -1, 1_000_001])
def test_an_order_far_out_is_refused_on_restore(tmp_path: Path, value: int) -> None:
    filled.make(tmp_path / "source.db")
    data = files.export_of(tmp_path / "source.db")
    spoilt = files.changed(
        data, lambda found: files.cell(found, "markets", 1, "sort_order", value)
    )

    with pytest.raises(reader.Refused):
        service.prepare(reader.read(spoilt))


def test_a_symbol_is_at_most_four_characters(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    page = add(auth_client, "HKD", "HKD", "WWWWW")

    assert "At most 4 characters." in words(page.text)
    assert market_rules.MAX_SYMBOL == 4
    # Nothing was changed, so nothing open has become old.
    assert settings.generation(portfolio.conn) == ""
