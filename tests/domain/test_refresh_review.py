"""Review findings about a run: older quotes, locks, limits and failures."""

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from tests.domain.test_refresh import (
    TODAY,
    USD_SGD,
    YESTERDAY,
    Broken,
    add,
    conn,
    now,
    quote,
    quotes,
    rows,
    state,
)

from domain import refresh
from domain.refresh import refresh_prices
from feed.base import BadQuote, FeedUnavailable, Quote
from feed.fake import FakeFeed
from repository import prices
from setup.db import connect

__all__ = ["conn", "now"]  # fixtures


def test_an_older_quote_changes_nothing(conn: sqlite3.Connection) -> None:
    one = add(conn, "Alpha", "ALP.SI")
    prices.set_price(conn, one, TODAY, Decimal("3"), "feed")
    conn.execute(
        "UPDATE instruments SET last_fetch_failed_on = ?", (YESTERDAY.isoformat(),)
    )
    conn.commit()
    feed = FakeFeed(quotes(quote("ALP.SI", "2", date=YESTERDAY)))
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert (result.updated, result.failed, result.older) == (0, (), 1)
    assert rows(conn, one) == [(TODAY.isoformat(), "3", "feed")]
    assert state(conn, one) == (False, YESTERDAY)


def test_another_connection_can_write_between_two_quotes(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    add(conn, "Alpha", "ALP.SI")
    add(conn, "Cobalt", "CBLT", "USD")
    add(conn, "Chip Maker", "CHIP.TW", "TWD")
    other = connect(tmp_path / "portfolio.db")
    other.execute("PRAGMA busy_timeout = 0")
    open_during: list[bool] = []

    class Writing(FakeFeed):
        def quote(self, symbol: str) -> Quote:
            open_during.append(conn.in_transaction)
            other.execute("BEGIN IMMEDIATE")  # fails at once if the lock is held
            other.rollback()
            return super().quote(symbol)

    feed = Writing(
        quotes(
            quote("ALP.SI", "1"),
            quote("CBLT", "1", "USD"),
            quote("CHIP.TW", "1", "TWD"),
            quote("TWDSGD=X", "0.04"),
            USD_SGD,
        )
    )
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert result.rates_updated == 2
    assert open_during == [False] * 5
    other.close()


def test_three_failures_in_a_row_end_the_run_after_a_success(
    conn: sqlite3.Connection,
) -> None:
    for n in range(6):
        add(conn, f"Name {n}", f"N{n}")
    feed = Broken({"N0": quote("N0", "1"), "N4": quote("N4", "4")})
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert feed.calls == ["N0", "N1", "N2", "N3"]
    assert (result.updated, len(result.failed), result.unavailable) == (1, 5, False)


def test_a_bad_quote_is_not_an_outage(conn: sqlite3.Connection) -> None:
    for n in range(5):
        add(conn, f"Name {n}", f"N{n}")
    feed = Broken({f"N{n}": BadQuote for n in range(4)} | {"N4": quote("N4", "4")})
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert len(feed.calls) == 5
    assert (result.updated, result.unavailable) == (1, False)


def test_a_run_has_a_deadline(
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
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert feed.calls == ["N0", "N1"]
    assert (result.updated, result.failed) == (2, ("Name 2", "Name 3"))
    assert not result.unavailable


def test_a_run_that_blows_up_is_still_finished(conn: sqlite3.Connection) -> None:
    add(conn, "Alpha", "ALP.SI")
    add(conn, "Bravo", "BRV.SI")
    feed = Broken({"ALP.SI": quote("ALP.SI", "2"), "BRV.SI": ZeroDivisionError})
    with pytest.raises(ZeroDivisionError):
        refresh_prices(conn, feed, TODAY, "daily")
    assert not conn.in_transaction
    [row] = conn.execute("SELECT finished_at, updated FROM feed_runs").fetchall()
    assert row["finished_at"]
    assert row["updated"] == 1


def test_an_unreachable_feed_is_still_one(conn: sqlite3.Connection) -> None:
    add(conn, "Alpha", "ALP.SI")
    result = refresh_prices(conn, Broken({"ALP.SI": FeedUnavailable}), TODAY, "manual")
    assert result.unavailable
