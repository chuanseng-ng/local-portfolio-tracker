"""Importing the spreadsheet after its markets were removed or hidden."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.importer import workbook
from tests.routes.test_import_routes import confirm, imported, upload, words

from repository import markets
from setup.db import DB_FILENAME, connect


@pytest.fixture
def conn(app: Flask) -> Iterator[sqlite3.Connection]:
    path = app.extensions["portfolio_config"].data_dir / DB_FILENAME
    with closing(connect(path)) as found:
        yield found


def markets_of(conn: sqlite3.Connection) -> dict[str, markets.Market]:
    return {market.code: market for market in markets.list_markets(conn)}


def instruments_in(conn: sqlite3.Connection, code: str) -> int:
    found = markets.recorded(conn).get(code)
    return found.instruments if found else 0


def test_a_removed_market_is_added_again_and_said(
    auth_client: FlaskClient, conn: sqlite3.Connection
) -> None:
    conn.execute("DELETE FROM markets WHERE code = 'TWD'")
    conn.commit()

    page = upload(auth_client, workbook.build())

    assert "The TWD market was removed, so it is added again." in words(page.text)
    assert "TWD" not in markets_of(conn), "checking writes nothing"

    imported(auth_client)

    again = markets_of(conn)["TWD"]
    assert (again.label, again.currency, again.symbol) == ("TWD", "TWD", "NT$")
    assert instruments_in(conn, "TWD") > 0


def test_a_hidden_market_is_shown_again_and_said(
    auth_client: FlaskClient, conn: sqlite3.Connection
) -> None:
    markets.set_hidden(conn, "TWD", True)
    conn.commit()

    page = upload(auth_client, workbook.build())

    assert "The TWD market is hidden, so it is shown again." in words(page.text)
    assert markets_of(conn)["TWD"].hidden

    imported(auth_client)

    assert not markets_of(conn)["TWD"].hidden


def test_a_market_changed_while_empty_takes_the_sheets_currency_again(
    auth_client: FlaskClient, conn: sqlite3.Connection
) -> None:
    markets.update(conn, "GBP", currency="GBP", symbol="£", label="London")
    conn.commit()

    page = upload(auth_client, workbook.build())

    said = "The London market is set to USD, the currency the spreadsheet has it in."
    assert said in words(page.text)

    imported(auth_client)

    london = markets_of(conn)["GBP"]
    assert (london.label, london.currency, london.symbol) == ("London", "USD", "US$")


def test_a_name_taken_by_another_market_is_not_taken_from_it(
    auth_client: FlaskClient, conn: sqlite3.Connection
) -> None:
    conn.execute("DELETE FROM markets WHERE code = 'TWD'")
    mine = markets.create(conn, currency="TWD", symbol="NT$", label="TWD")
    conn.commit()

    imported(auth_client)

    assert markets_of(conn)["TWD"].label == "TWD 2"
    assert markets_of(conn)[mine].label == "TWD"


def test_nothing_is_said_of_markets_that_are_as_the_sheet_needs(
    auth_client: FlaskClient, conn: sqlite3.Connection
) -> None:
    markets.create(conn, currency="HKD", symbol="HK$", label="HKD")
    conn.commit()

    page = upload(auth_client, workbook.build())

    assert "market is" not in words(page.text)
    response = confirm(auth_client, workbook.build())
    assert response.status_code == 302
    assert list(markets_of(conn))[-1].startswith("HKD-")
