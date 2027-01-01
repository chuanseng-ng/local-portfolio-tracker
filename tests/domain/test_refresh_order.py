"""Which is asked for first, what a run that stops says, and who imports whom."""

import ast
import datetime as dt
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from tests.domain.test_refresh import TODAY, add, conn, now, quote, quotes

from domain import refresh
from domain.refresh import refresh_prices
from feed.base import Quote
from feed.fake import FakeFeed
from repository import prices

__all__ = ["conn", "now"]  # fixtures


def test_rates_come_first_then_the_least_recently_fetched(
    conn: sqlite3.Connection,
) -> None:
    for name, ticker, age in (
        ("Alpha", "ALP", 0),
        ("Bravo", "BRV", 5),
        ("Delta", "DLT", None),
        ("charlie", "CHL", None),
        ("Echo", "ECH", 2),
    ):
        one = add(conn, name, ticker)
        if age is not None:
            day = TODAY - dt.timedelta(days=age)
            prices.set_price(conn, one, day, Decimal(1), "feed")
    add(conn, "Zed", None, "USD")
    conn.commit()
    feed = FakeFeed({})
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert feed.calls == ["USDSGD=X", "CHL", "DLT", "BRV", "ECH", "ALP"]
    # The sentence still lists names in their own order.
    assert result.failed == ("Alpha", "Bravo", "charlie", "Delta", "Echo")


def test_the_ones_a_slow_run_missed_are_first_next_time(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    for n in range(4):
        add(conn, f"Name {n}", f"N{n}")
    passed = [0.0]
    monkeypatch.setattr(refresh, "_seconds", lambda: passed[0])

    class Slow(FakeFeed):
        def quote(self, symbol: str) -> Quote:
            passed[0] += 35
            return super().quote(symbol)

    feed = Slow(quotes(*(quote(f"N{n}", "1") for n in range(4))))
    refresh_prices(conn, feed, TODAY, "daily")
    refresh_prices(conn, feed, TODAY, "daily")
    assert feed.calls == ["N0", "N1", "N2", "N3"]


def test_the_domain_does_not_import_the_routes() -> None:
    domain = Path(refresh.__file__).parent
    for module in sorted(domain.glob("*.py")):
        for node in ast.walk(ast.parse(module.read_text())):
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            tops = {n.split(".")[0] for n in names}
            assert not tops & {"routes", "flask"}, module
