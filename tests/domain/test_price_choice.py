"""Which of the manual price and the feed price a holding is valued with: the
one dated later, the manual one on the same day. All figures here are invented."""

import datetime as dt
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Literal

import pytest
from tests.feed.test_yahoo_review import feed as yahoo_dated

from domain.holdings import Holding, load_holding
from domain.ledger import Txn
from domain.refresh import refresh_prices
from domain.snapshot import take_snapshot
from feed.base import Quote
from feed.fake import FakeFeed
from repository import instruments, prices, transactions
from setup.db import connect, migrate

D = Decimal
TODAY = dt.date(2027, 1, 2)


def ago(days: int) -> dt.date:
    return TODAY - dt.timedelta(days=days)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "portfolio.db")
    migrate(conn)
    yield conn
    conn.close()


def txn(
    kind: Literal["Buy", "Split"], day: dt.date, units: str, ratio: str | None = None
) -> Txn:
    price = D(2) if kind == "Buy" else D(0)
    return Txn(
        None,
        day,
        kind,
        D(units),
        price,
        D(0),
        None if ratio is None else D(ratio),
    )


def save(
    conn: sqlite3.Connection,
    held: int,
    manual: str | None,
    day: dt.date,
    ticker: str | None = "ALP.SI",
) -> None:
    instruments.update_details(
        conn,
        held,
        category="Growth",
        sector=None,
        ticker=ticker,
        manual_price=None if manual is None else D(manual),
        annual_dividend_per_unit=None,
        today=day,
    )
    conn.commit()


def holding_of(
    conn: sqlite3.Connection,
    *,
    manual: tuple[str, int] | None = None,
    feed: tuple[str, int] | None = None,
    ticker: str | None = "ALP.SI",
    market: str = "SGD",
) -> int:
    """100 units bought at 2, long ago. Each price is (figure, days ago)."""
    held = instruments.create(
        conn, name="Alpha Works", market_code=market, category="Growth", ticker=ticker
    )
    transactions.insert(conn, held, txn("Buy", dt.date(2025, 1, 2), "100"), None)
    if manual:
        save(conn, held, manual[0], ago(manual[1]), ticker)
    if feed:
        prices.set_price(conn, held, ago(feed[1]), D(feed[0]), "feed")
    conn.commit()
    return held


def load(conn: sqlite3.Connection, held: int) -> Holding:
    instrument = instruments.get(conn, held)
    assert instrument
    return load_holding(conn, instrument, TODAY)


def in_use(holding: Holding) -> tuple[Decimal | None, str | None, dt.date | None]:
    v = holding.valuation
    return v.last_price, v.price_source, holding.price_date


@pytest.mark.parametrize(
    ("manual", "feed", "expected", "worth"),
    [
        pytest.param(("3", 3), ("4", 0), ("4", "feed", 0), "400", id="manual older"),
        pytest.param(("3", 0), ("4", 2), ("3", "manual", 0), "300", id="manual newer"),
        pytest.param(("3", 1), ("4", 1), ("3", "manual", 1), "300", id="same date"),
        pytest.param(("3", 20), None, ("3", "manual", 20), "300", id="only manual"),
        pytest.param(None, ("4", 2), ("4", "feed", 2), "400", id="only feed"),
    ],
)
def test_the_later_price_is_used(
    conn: sqlite3.Connection,
    manual: tuple[str, int] | None,
    feed: tuple[str, int] | None,
    expected: tuple[str, str, int],
    worth: str,
) -> None:
    holding = load(conn, holding_of(conn, manual=manual, feed=feed))
    price, source, days = expected
    assert in_use(holding) == (D(price), source, ago(days))
    assert holding.valuation.market_value == D(worth)


def test_the_unused_price_is_kept_beside_the_one_in_use(
    conn: sqlite3.Connection,
) -> None:
    holding = load(conn, holding_of(conn, manual=("3", 3), feed=("4", 0)))
    assert holding.used
    assert holding.unused
    assert (holding.used.source, holding.used.amount) == ("feed", D(4))
    assert (holding.unused.source, holding.unused.amount, holding.unused.date) == (
        "manual",
        D(3),
        ago(3),
    )


def test_neither_price(conn: sqlite3.Connection) -> None:
    holding = load(conn, holding_of(conn))
    assert in_use(holding) == (None, None, None)
    assert holding.unpriced
    assert (holding.used, holding.unused) == (None, None)


def test_a_manual_price_without_a_date_is_current(conn: sqlite3.Connection) -> None:
    held = holding_of(conn, manual=("3", 3), feed=("4", 0))
    conn.execute("UPDATE instruments SET manual_price_date = NULL")
    assert in_use(load(conn, held)) == (D(3), "manual", None)


def test_a_manual_price_from_before_a_split_and_a_feed_price_after_it(
    conn: sqlite3.Connection,
) -> None:
    held = holding_of(conn, manual=("8", 5), feed=("2.5", 1))
    transactions.insert(conn, held, txn("Split", ago(3), "0", "4"), None)
    holding = load(conn, held)
    assert in_use(holding) == (D("2.5"), "feed", ago(1))
    assert not holding.split_adjusted
    assert holding.valuation.market_value == D(1000)  # 400 units
    assert holding.unused
    assert holding.unused.amount == D(2)
    assert holding.unused.split_adjusted


def test_a_feed_price_from_before_a_split_and_a_manual_price_after_it(
    conn: sqlite3.Connection,
) -> None:
    held = holding_of(conn, manual=("2.5", 1), feed=("8", 5))
    transactions.insert(conn, held, txn("Split", ago(3), "0", "4"), None)
    holding = load(conn, held)
    assert in_use(holding) == (D("2.5"), "manual", ago(1))
    assert not holding.split_adjusted
    assert holding.unused
    assert holding.unused.amount == D(2)


def test_the_price_in_use_is_the_one_adjusted_for_a_split(
    conn: sqlite3.Connection,
) -> None:
    held = holding_of(conn, manual=("12", 6), feed=("8", 5))
    transactions.insert(conn, held, txn("Split", ago(3), "0", "4"), None)
    holding = load(conn, held)
    assert in_use(holding) == (D(2), "feed", ago(5))
    assert holding.split_adjusted


def test_a_converted_feed_price_newer_than_the_manual_one(
    conn: sqlite3.Connection,
) -> None:
    held = holding_of(conn, manual=("3", 3))
    conn.execute("UPDATE instruments SET ticker_currency = 'USD'")
    prices.set_rate(conn, "USD-SGD", TODAY, D("1.30"))
    quote = Quote("ALP.SI", "Alpha Works Ltd", "USD", D(4), TODAY)
    usd_sgd = Quote("USDSGD=X", "USD/SGD", "SGD", D("1.30"), TODAY)
    feed = FakeFeed({"ALP.SI": quote, "USDSGD=X": usd_sgd})
    assert refresh_prices(conn, feed, TODAY, "manual").updated == 1
    holding = load(conn, held)
    assert in_use(holding) == (D("5.2"), "feed", TODAY)
    assert holding.converted_from == "USD"


def test_a_converted_feed_price_that_is_not_in_use_tags_nothing(
    conn: sqlite3.Connection,
) -> None:
    held = holding_of(conn, manual=("3", 0), feed=("4", 2))
    conn.execute("UPDATE instruments SET ticker_currency = 'USD'")
    assert load(conn, held).converted_from is None


@pytest.mark.parametrize("read_on", [-2, 31], ids=["too far ahead", "too old"])
def test_a_quote_the_feed_refuses_is_no_newer_price(
    conn: sqlite3.Connection, read_on: int
) -> None:
    held = holding_of(conn, manual=("3", 40))
    quoted_on = dt.date(2027, 1, 1)  # what tests.feed's answer is dated
    yahoo = yahoo_dated(
        b'{"chart":{"result":[{"meta":{"currency":"SGD","symbol":"ALP.SI",'
        b'"exchangeTimezoneName":"Asia/Singapore","regularMarketPrice":9,'
        b'"regularMarketTime":1798794000}}],"error":null}}',
        quoted_on + dt.timedelta(days=read_on),
    )
    assert refresh_prices(conn, yahoo, TODAY, "manual").failed == ("Alpha Works",)
    assert in_use(load(conn, held)) == (D(3), "manual", ago(40))


def test_an_instrument_without_a_ticker_uses_its_manual_price(
    conn: sqlite3.Connection,
) -> None:
    holding = load(conn, holding_of(conn, manual=("3", 30), ticker=None))
    assert in_use(holding) == (D(3), "manual", ago(30))
    assert not holding.old
    assert not holding.stale


def test_a_price_typed_today_wins_over_todays_feed_price(
    conn: sqlite3.Connection,
) -> None:
    held = holding_of(conn, manual=("3", 3), feed=("4", 0))
    save(conn, held, "5", TODAY)
    assert in_use(load(conn, held)) == (D(5), "manual", TODAY)


def test_clearing_the_manual_price_leaves_the_feed(conn: sqlite3.Connection) -> None:
    held = holding_of(conn, manual=("3", 0), feed=("4", 2))
    save(conn, held, None, TODAY)
    holding = load(conn, held)
    assert in_use(holding) == (D(4), "feed", ago(2))
    assert holding.unused is None


@pytest.mark.parametrize(
    ("manual", "feed", "old"),
    [
        pytest.param(("3", 9), ("4", 12), False, id="a typed price is not flagged"),
        pytest.param(("3", 9), ("4", 1), False, id="new feed, old manual unused"),
        pytest.param(("3", 1), ("4", 9), False, id="new manual, old feed unused"),
        pytest.param(("3", 20), ("4", 9), True, id="old feed in use"),
    ],
)
def test_age_is_that_of_the_price_in_use(
    conn: sqlite3.Connection,
    manual: tuple[str, int],
    feed: tuple[str, int],
    old: bool,
) -> None:
    assert load(conn, holding_of(conn, manual=manual, feed=feed)).old is old


@pytest.mark.parametrize(
    ("manual_days", "stale"),
    [pytest.param(20, True, id="feed"), pytest.param(1, False, id="manual")],
)
def test_a_failed_fetch_marks_only_a_feed_price_in_use_stale(
    conn: sqlite3.Connection, manual_days: int, stale: bool
) -> None:
    held = holding_of(conn, manual=("3", manual_days), feed=("4", 12))
    conn.execute("UPDATE instruments SET last_fetch_failed_on = '2027-01-02'")
    assert load(conn, held).stale is stale


def test_the_snapshot_values_with_the_price_in_use(conn: sqlite3.Connection) -> None:
    holding_of(conn, manual=("3", 3), feed=("4", 0))
    assert take_snapshot(conn, TODAY) == ()
    row = conn.execute("SELECT value FROM snapshots").fetchone()
    assert D(row["value"]) == D(400)
