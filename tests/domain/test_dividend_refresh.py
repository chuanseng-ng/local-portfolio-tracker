"""A refresh stores what the feed says about dividends. All names invented."""

import datetime as dt
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from domain.pricing import FeedDividend
from domain.refresh import refresh_prices
from feed.base import Payment, Quote
from feed.fake import FakeFeed
from repository import instruments, prices
from setup import clock
from setup.db import connect, migrate

D = Decimal
TODAY = dt.date(2027, 1, 1)
NOW = dt.datetime(2026, 12, 31, 16, 5, tzinfo=dt.UTC)
AUGUST = dt.date(2026, 8, 15)
NOVEMBER = dt.date(2026, 11, 12)
TWO = (Payment(AUGUST, D("0.1")), Payment(NOVEMBER, D("0.2")))


@pytest.fixture(autouse=True)
def now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utc_now", lambda: NOW)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "portfolio.db")
    migrate(conn)
    yield conn
    conn.close()


def add(conn: sqlite3.Connection, ticker: str | None = "HERON.SI") -> int:
    new_id = instruments.create(
        conn,
        name=f"Heron {ticker}",
        market_code="SGD",
        category="Growth",
        ticker=ticker,
    )
    conn.commit()
    return new_id


def quote(
    payments: tuple[Payment, ...] | None,
    currency: str = "SGD",
    date: dt.date = TODAY,
) -> Quote:
    return Quote("HERON.SI", "Heron Wharf", currency, D(4), date, payments)


def run(conn: sqlite3.Connection, *found: Quote) -> None:
    feed = FakeFeed({q.symbol: q for q in found})
    refresh_prices(conn, feed, TODAY, "daily")


def stored(conn: sqlite3.Connection, instrument_id: int) -> FeedDividend | None:
    found = instruments.get(conn, instrument_id)
    assert found
    return found.feed_dividend


def test_the_sum_the_latest_day_the_count_and_when(conn: sqlite3.Connection) -> None:
    new_id = add(conn)
    run(conn, quote(TWO))
    row = conn.execute(
        "SELECT feed_dividend, feed_dividend_date, feed_dividend_count, "
        "feed_dividend_checked FROM instruments WHERE id = ?",
        (new_id,),
    ).fetchone()
    assert tuple(row) == ("0.3", "2026-11-12", 2, "2027-01-01")
    assert stored(conn, new_id) == FeedDividend(D("0.3"), NOVEMBER, 2)


def test_no_payments_is_an_answer(conn: sqlite3.Connection) -> None:
    new_id = add(conn)
    run(conn, quote(()))
    assert stored(conn, new_id) == FeedDividend(None, None, 0)


def test_dividends_not_known_leave_what_is_stored(conn: sqlite3.Connection) -> None:
    new_id = add(conn)
    run(conn, quote(TWO))
    run(conn, quote(None))
    assert stored(conn, new_id) == FeedDividend(D("0.3"), NOVEMBER, 2)
    assert prices.latest_feed_price(conn, new_id) == (D(4), TODAY)


def test_a_failed_fetch_leaves_what_is_stored(conn: sqlite3.Connection) -> None:
    new_id = add(conn)
    run(conn, quote(TWO))
    run(conn)  # the feed has nothing under the symbol
    assert stored(conn, new_id) == FeedDividend(D("0.3"), NOVEMBER, 2)
    refresh_prices(conn, FakeFeed({}, unavailable=True), TODAY, "daily")
    assert stored(conn, new_id) == FeedDividend(D("0.3"), NOVEMBER, 2)


def test_an_older_price_still_brings_the_dividends(conn: sqlite3.Connection) -> None:
    new_id = add(conn)
    run(conn, quote(()))
    run(conn, quote(TWO, date=TODAY - dt.timedelta(days=1)))
    assert stored(conn, new_id) == FeedDividend(D("0.3"), NOVEMBER, 2)


def test_another_currency_is_converted(conn: sqlite3.Connection) -> None:
    new_id = add(conn)
    conn.execute("UPDATE instruments SET ticker_currency = 'USD'")
    conn.commit()
    usd = Quote("USDSGD=X", "USD/SGD", "SGD", D("1.30"), TODAY)
    run(conn, quote(TWO, "USD"), usd)
    # 0.3 × 1.30
    assert stored(conn, new_id) == FeedDividend(D("0.39"), NOVEMBER, 2)


def test_without_a_rate_nothing_is_stored(conn: sqlite3.Connection) -> None:
    new_id = add(conn)
    conn.execute("UPDATE instruments SET ticker_currency = 'USD'")
    conn.commit()
    run(conn, quote(TWO, "USD"))
    assert stored(conn, new_id) is None


def test_the_wrong_currency_stores_nothing(conn: sqlite3.Connection) -> None:
    new_id = add(conn)
    run(conn, quote(TWO, "USD"))
    assert stored(conn, new_id) is None


def test_an_instrument_without_a_ticker_is_not_asked(
    conn: sqlite3.Connection,
) -> None:
    new_id = add(conn, ticker=None)
    feed = FakeFeed({})
    refresh_prices(conn, feed, TODAY, "daily")
    assert feed.calls == []
    assert stored(conn, new_id) is None


def test_a_ticker_changed_while_asking_keeps_nothing_of_the_old(
    conn: sqlite3.Connection,
) -> None:
    new_id = add(conn)

    class Edits(FakeFeed):
        def quote(self, symbol: str) -> Quote:
            conn.execute("UPDATE instruments SET ticker = 'OTHER.SI'")
            conn.commit()
            return super().quote(symbol)

    refresh_prices(conn, Edits({"HERON.SI": quote(TWO)}), TODAY, "daily")
    assert stored(conn, new_id) is None


def test_another_ticker_forgets_the_old_ones_dividends(
    conn: sqlite3.Connection,
) -> None:
    new_id = add(conn)
    run(conn, quote(TWO))
    instruments.update_details(
        conn,
        new_id,
        category="Growth",
        sector=None,
        ticker="OTHER.SI",
        manual_price=None,
        annual_dividend_per_unit=None,
        today=TODAY,
    )
    conn.commit()
    assert stored(conn, new_id) is None
