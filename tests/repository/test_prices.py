import sqlite3
from datetime import date
from decimal import Decimal

from repository import instruments, prices


def test_latest_feed_price(conn: sqlite3.Connection) -> None:
    orchid = instruments.create(
        conn, name="Orchid Bank", market_code="SGD", category="Dividend"
    )
    assert prices.latest_feed_price(conn, orchid) is None
    prices.set_price(conn, orchid, date(2024, 3, 2), Decimal("13.9951"), "feed")
    prices.set_price(conn, orchid, date(2024, 3, 1), Decimal("12"), "feed")
    # A manual row is not a feed price, however new.
    prices.set_price(conn, orchid, date(2024, 4, 1), Decimal("99"), "manual")
    assert prices.latest_feed_price(conn, orchid) == (
        Decimal("13.9951"),
        date(2024, 3, 2),
    )


def test_set_price_replaces_the_same_day(conn: sqlite3.Connection) -> None:
    orchid = instruments.create(
        conn, name="Orchid Bank", market_code="SGD", category="Dividend"
    )
    prices.set_price(conn, orchid, date(2024, 3, 1), Decimal("12"), "feed")
    prices.set_price(conn, orchid, date(2024, 3, 1), Decimal("12.5"), "feed")
    assert prices.latest_feed_price(conn, orchid) == (
        Decimal("12.5"),
        date(2024, 3, 1),
    )


def test_latest_rate(conn: sqlite3.Connection) -> None:
    assert prices.latest_rate(conn, "USD-SGD") is None
    prices.set_rate(conn, "USD-SGD", date(2024, 3, 2), Decimal("1.30"))
    prices.set_rate(conn, "USD-SGD", date(2024, 3, 1), Decimal("1.40"))
    prices.set_rate(conn, "GBP-SGD", date(2024, 4, 1), Decimal("1.70"))
    found = prices.latest_rate(conn, "USD-SGD")
    assert found
    assert (str(found[0]), found[1]) == ("1.30", date(2024, 3, 2))
    prices.set_rate(conn, "USD-SGD", date(2024, 3, 2), Decimal("1.35"))
    assert prices.latest_rate(conn, "USD-SGD") == (Decimal("1.35"), date(2024, 3, 2))
