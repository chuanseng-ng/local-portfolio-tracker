import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from repository import instruments, markets


def _create(
    conn: sqlite3.Connection, name: str, market_code: str = "SGD"
) -> instruments.Instrument:
    new_id = instruments.create(
        conn, name=name, market_code=market_code, category="Growth"
    )
    found = instruments.get(conn, new_id)
    assert found
    return found


def test_list_markets_in_sort_order(conn: sqlite3.Connection) -> None:
    listed = markets.list_markets(conn)
    assert [m.code for m in listed] == ["SGD", "USD", "GBP", "TWD"]
    assert listed[2] == markets.Market("GBP", "USD", "US$")


def test_create_and_get(conn: sqlite3.Connection) -> None:
    new_id = instruments.create(
        conn,
        name="Orchid Bank",
        market_code="SGD",
        category="Dividend",
        sector="Financials",
        ticker="ORC.DEMO",
    )
    assert instruments.get(conn, new_id) == instruments.Instrument(
        id=new_id,
        name="Orchid Bank",
        market_code="SGD",
        category="Dividend",
        sector="Financials",
        ticker="ORC.DEMO",
        manual_price=None,
        manual_price_date=None,
        annual_dividend_per_unit=None,
        archived=False,
        ticker_checked=False,
        last_fetch_failed_on=None,
        ticker_currency=None,
        currency_differs=False,
    )
    assert instruments.get(conn, new_id + 1) is None


def test_update_details_round_trips_decimals(conn: sqlite3.Connection) -> None:
    made = _create(conn, "Orchid Bank")
    instruments.update_details(
        conn,
        made.id,
        category="Cold Storage",
        sector=None,
        ticker=None,
        manual_price=Decimal("13.9951"),
        annual_dividend_per_unit=Decimal("0.0560"),
        today=date(2024, 5, 6),
    )
    found = instruments.get(conn, made.id)
    assert found
    assert found.category == "Cold Storage"
    assert str(found.manual_price) == "13.9951"
    assert found.manual_price_date == date(2024, 5, 6)
    assert str(found.annual_dividend_per_unit) == "0.0560"


def test_update_details_of_a_missing_instrument_raises(
    conn: sqlite3.Connection,
) -> None:
    with pytest.raises(LookupError):
        instruments.update_details(
            conn,
            99,
            category="Growth",
            sector=None,
            ticker=None,
            manual_price=None,
            annual_dividend_per_unit=None,
            today=date(2024, 5, 6),
        )


def test_find_by_name_is_per_market_and_ignores_case(
    conn: sqlite3.Connection,
) -> None:
    sgd = _create(conn, "Orchid Bank")
    usd = _create(conn, "Orchid Bank", "USD")
    assert instruments.find_by_name(conn, "SGD", "orchid BANK") == sgd
    assert instruments.find_by_name(conn, "USD", "Orchid Bank") == usd
    assert instruments.find_by_name(conn, "GBP", "Orchid Bank") is None
    assert instruments.find_by_name(conn, "SGD", "Orchid") is None


def test_list_by_market_hides_archived(conn: sqlite3.Connection) -> None:
    zed = _create(conn, "Zed Holdings")
    old = _create(conn, "apex Works")
    _create(conn, "Elsewhere", "USD")
    conn.execute("UPDATE instruments SET archived = 1 WHERE id = ?", (zed.id,))
    assert instruments.list_by_market(conn, "SGD") == [old]
    everything = instruments.list_by_market(conn, "SGD", include_archived=True)
    assert [i.name for i in everything] == ["apex Works", "Zed Holdings"]


def test_search_is_case_insensitive_substring(conn: sqlite3.Connection) -> None:
    _create(conn, "Harbourfront REIT")
    _create(conn, "Orchid Bank")
    _create(conn, "Harbour Lights", "USD")

    def names(query: str, market_code: str | None = None) -> list[str]:
        return [i.name for i in instruments.search(conn, query, market_code)]

    assert names("HARBOUR") == ["Harbour Lights", "Harbourfront REIT"]
    assert names("front re") == ["Harbourfront REIT"]
    assert names("harbour", market_code="USD") == ["Harbour Lights"]
    assert len(instruments.search(conn, "", limit=2)) == 2
    # Not wildcards.
    assert names("%") == []
    assert names("_") == []
