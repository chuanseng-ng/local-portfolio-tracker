"""A refresh of prices and rates, against a fake feed and a real database."""

import datetime as dt
import socket
import sqlite3
import threading
from collections.abc import Iterator, Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from demo.seed import demo_quotes, seed
from domain.refresh import (
    RefreshRunning,
    RefreshTooSoon,
    refresh_prices,
    seconds_until_next_manual,
)
from feed.base import FeedUnavailable, Quote, UnknownSymbol
from feed.fake import FakeFeed
from repository import instruments, other_assets, prices
from repository.other_assets import UnlistedFund
from setup import clock
from setup.db import connect, migrate

TODAY = dt.date(2027, 1, 1)
NOW = dt.datetime(2026, 12, 31, 16, 5, tzinfo=dt.UTC)
YESTERDAY = TODAY - dt.timedelta(days=1)


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("a refresh test tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture(autouse=True)
def now(monkeypatch: pytest.MonkeyPatch) -> list[dt.datetime]:
    """The clock, which a test moves by replacing the only item."""
    moment = [NOW]
    monkeypatch.setattr(clock, "utc_now", lambda: moment[0])
    return moment


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "portfolio.db")
    migrate(conn)
    yield conn
    conn.close()


def add(
    conn: sqlite3.Connection,
    name: str,
    ticker: str | None,
    market: str = "SGD",
) -> int:
    new_id = instruments.create(
        conn, name=name, market_code=market, category="Growth", ticker=ticker
    )
    conn.commit()
    return new_id


def quote(
    symbol: str, price: str, currency: str = "SGD", date: dt.date = TODAY
) -> Quote:
    return Quote(symbol, f"{symbol} Ltd", currency, Decimal(price), date)


def quotes(*found: Quote) -> dict[str, Quote]:
    return {q.symbol: q for q in found}


USD_SGD = quote("USDSGD=X", "1.35")


def rows(conn: sqlite3.Connection, instrument_id: int) -> list[tuple[str, str, str]]:
    found = conn.execute(
        "SELECT date, price, source FROM prices WHERE instrument_id = ? ORDER BY date",
        (instrument_id,),
    )
    return [tuple(row) for row in found]


def state(conn: sqlite3.Connection, instrument_id: int) -> tuple[bool, dt.date | None]:
    found = instruments.get(conn, instrument_id)
    assert found
    return found.ticker_checked, found.last_fetch_failed_on


def test_a_price_is_written_on_the_day_of_the_quote(conn: sqlite3.Connection) -> None:
    one = add(conn, "Alpha", "ALP.SI")
    feed = FakeFeed(quotes(quote("ALP.SI", "41.2", date=YESTERDAY)))
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert (result.updated, result.failed, result.unavailable) == (1, (), False)
    assert rows(conn, one) == [("2026-12-31", "41.2", "feed")]
    assert state(conn, one) == (True, None)


def test_it_is_committed(conn: sqlite3.Connection, tmp_path: Path) -> None:
    one = add(conn, "Alpha", "ALP.SI")
    refresh_prices(conn, FakeFeed(quotes(quote("ALP.SI", "2"))), TODAY, "daily")
    assert not conn.in_transaction
    other = connect(tmp_path / "portfolio.db")
    assert rows(other, one) == [("2027-01-01", "2", "feed")]
    other.close()


def test_a_later_price_of_the_same_day_replaces_the_earlier_one(
    conn: sqlite3.Connection,
) -> None:
    one = add(conn, "Alpha", "ALP.SI")
    prices.set_price(conn, one, TODAY, Decimal("1"), "feed")
    conn.commit()
    refresh_prices(conn, FakeFeed(quotes(quote("ALP.SI", "2"))), TODAY, "manual")
    assert rows(conn, one) == [("2027-01-01", "2", "feed")]


def test_a_manual_price_is_never_touched(conn: sqlite3.Connection) -> None:
    one = add(conn, "Alpha", "ALP.SI")
    prices.set_price(conn, one, TODAY, Decimal("1"), "manual")
    instruments.update_details(
        conn,
        one,
        category="Growth",
        sector=None,
        ticker="ALP.SI",
        manual_price=Decimal("9"),
        annual_dividend_per_unit=None,
        today=TODAY,
    )
    conn.commit()
    refresh_prices(conn, FakeFeed(quotes(quote("ALP.SI", "2"))), TODAY, "manual")
    assert rows(conn, one) == [("2027-01-01", "1", "manual")]
    found = instruments.get(conn, one)
    assert found
    assert (found.manual_price, found.manual_price_date) == (Decimal("9"), TODAY)


@pytest.mark.parametrize("unavailable", [False, True], ids=["unknown", "unreachable"])
def test_a_failed_instrument_keeps_its_price(
    conn: sqlite3.Connection, unavailable: bool
) -> None:
    one = add(conn, "Alpha", "ALP.SI")
    prices.set_price(conn, one, YESTERDAY, Decimal("3"), "feed")
    conn.commit()
    result = refresh_prices(
        conn, FakeFeed({}, unavailable=unavailable), TODAY, "manual"
    )
    assert (result.updated, result.failed) == (0, ("Alpha",))
    assert result.unavailable is unavailable
    assert rows(conn, one) == [("2026-12-31", "3", "feed")]
    assert state(conn, one) == (False, TODAY)


def test_a_later_success_clears_the_failure(
    conn: sqlite3.Connection, now: list[dt.datetime]
) -> None:
    one = add(conn, "Alpha", "ALP.SI")
    refresh_prices(conn, FakeFeed({}), TODAY, "manual")
    now[0] += dt.timedelta(minutes=2)
    refresh_prices(conn, FakeFeed(quotes(quote("ALP.SI", "2"))), TODAY, "manual")
    assert state(conn, one) == (True, None)


def test_the_failures_are_named_in_name_order(conn: sqlite3.Connection) -> None:
    for name in ("charlie", "Alpha", "Bravo"):
        add(conn, name, f"{name.upper()}.SI")
    add(conn, "Delta", "DEL.SI")
    feed = FakeFeed(quotes(quote("DEL.SI", "1")))
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert (result.updated, result.failed) == (1, ("Alpha", "Bravo", "charlie"))


def test_archived_and_tickerless_instruments_are_left_alone(
    conn: sqlite3.Connection,
) -> None:
    add(conn, "No ticker", None)
    add(conn, "Blank ticker", "")
    gone = add(conn, "Gone", "GONE.SI")
    conn.execute("UPDATE instruments SET archived = 1 WHERE id = ?", (gone,))
    conn.commit()
    feed = FakeFeed({})
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert (result.updated, result.failed, result.unavailable) == (0, (), False)
    assert feed.calls == []
    # Nothing was asked, so nothing was run and the next try need not wait.
    assert seconds_until_next_manual(conn, NOW) == 0


def test_one_rate_for_each_foreign_currency(conn: sqlite3.Connection) -> None:
    add(conn, "Cobalt", "CBLT", "USD")
    add(conn, "Fund", "FUND.L", "GBP")  # a London fund priced in US dollars
    feed = FakeFeed(
        quotes(quote("CBLT", "1", "USD"), quote("FUND.L", "2", "USD"), USD_SGD)
    )
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert feed.calls.count("USDSGD=X") == 1
    assert (result.rates_updated, result.rates_failed) == (1, ())
    assert prices.latest_rate(conn, "USD-SGD") == (Decimal("1.35"), TODAY)


def test_a_manual_only_foreign_holding_still_gets_its_rate(
    conn: sqlite3.Connection,
) -> None:
    add(conn, "Private Fund", None, "USD")
    result = refresh_prices(conn, FakeFeed(quotes(USD_SGD)), TODAY, "manual")
    assert (result.updated, result.failed, result.rates_updated) == (0, (), 1)


@pytest.mark.parametrize("kind", ["manual", "daily"])
def test_an_unlisted_funds_currency_gets_its_rate(
    conn: sqlite3.Connection, kind: Any
) -> None:
    for name, currency in (("Maple Note", "USD"), ("Harbour Growth Fund", "SGD")):
        other_assets.add_fund(
            conn,
            UnlistedFund(None, name, currency, Decimal(1), Decimal(1), None, YESTERDAY),
        )
    conn.commit()
    feed = FakeFeed(quotes(USD_SGD))
    result = refresh_prices(conn, feed, TODAY, kind)
    assert feed.calls == ["USDSGD=X"]
    assert (result.rates_updated, result.rates_failed) == (1, ())
    assert prices.latest_rate(conn, "USD-SGD") == (Decimal("1.35"), TODAY)


def test_a_rate_that_fails_is_named_and_the_old_one_stays(
    conn: sqlite3.Connection,
) -> None:
    add(conn, "Chip Maker", "CHIP.TW", "TWD")
    prices.set_rate(conn, "TWD-SGD", YESTERDAY, Decimal("0.04"))
    conn.commit()
    feed = FakeFeed(quotes(quote("CHIP.TW", "5", "TWD")))
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert (result.updated, result.rates_failed) == (1, ("TWD-SGD",))
    assert prices.latest_rate(conn, "TWD-SGD") == (Decimal("0.04"), YESTERDAY)


def test_a_rate_quoted_in_the_wrong_currency_is_refused(
    conn: sqlite3.Connection,
) -> None:
    add(conn, "Private Fund", None, "USD")
    feed = FakeFeed(quotes(quote("USDSGD=X", "0.74", "USD")))
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert result.rates_failed == ("USD-SGD",)
    assert prices.latest_rate(conn, "USD-SGD") is None


def test_a_price_in_another_currency_is_refused_until_the_owner_accepts_it(
    conn: sqlite3.Connection, now: list[dt.datetime]
) -> None:
    one = add(conn, "Fund", "FUND.L", "GBP")
    feed = FakeFeed(quotes(quote("FUND.L", "81.45", "GBP"), USD_SGD))
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert (result.updated, result.failed) == (0, ("Fund",))
    assert rows(conn, one) == []
    # What the ticker check records when the owner says "Use it anyway".
    conn.execute(
        "UPDATE instruments SET ticker_checked = 1, ticker_currency = 'GBP' "
        "WHERE id = ?",
        (one,),
    )
    conn.commit()
    now[0] += dt.timedelta(minutes=2)
    # Accepted, and converted: 81.45 pounds * 1.7 / 1.35.
    feed.quotes["GBPSGD=X"] = quote("GBPSGD=X", "1.7")
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert (result.updated, result.failed) == (1, ())
    assert rows(conn, one) == [("2027-01-01", "102.56666667", "feed")]


def test_a_checked_ticker_that_changes_currency_keeps_its_old_price(
    conn: sqlite3.Connection, now: list[dt.datetime]
) -> None:
    one = add(conn, "Orchid Bank", "ORC.SI")
    feed = FakeFeed(quotes(quote("ORC.SI", "41.20")))
    refresh_prices(conn, feed, TODAY, "manual")
    before = rows(conn, one)
    now[0] += dt.timedelta(minutes=2)
    feed.quotes["ORC.SI"] = quote("ORC.SI", "30", "USD")
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert result.failed == ("Orchid Bank",)
    assert rows(conn, one) == before


def test_the_first_price_in_the_markets_currency_settles_the_tickers(
    conn: sqlite3.Connection,
) -> None:
    one = add(conn, "Orchid Bank", "ORC.SI")
    feed = FakeFeed(quotes(quote("ORC.SI", "41.20")))
    assert refresh_prices(conn, feed, TODAY, "manual").updated == 1
    found = instruments.get(conn, one)
    assert found
    assert found.ticker_currency == "SGD"


def test_being_checked_is_not_consent_to_another_currency(
    conn: sqlite3.Connection,
) -> None:
    one = add(conn, "Orchid Bank", "ORC.SI")
    conn.execute("UPDATE instruments SET ticker_checked = 1 WHERE id = ?", (one,))
    conn.commit()
    feed = FakeFeed(quotes(quote("ORC.SI", "777", "USD")))
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert result.failed == ("Orchid Bank",)
    assert rows(conn, one) == []
    found = instruments.get(conn, one)
    assert found
    assert found.ticker_currency is None


class Broken(FakeFeed):
    """Fails the way it is told, symbol by symbol, and counts the asking."""

    def __init__(self, answers: Mapping[str, Quote | type[Exception]]) -> None:
        super().__init__({})
        self.answers = answers

    def quote(self, symbol: str) -> Quote:
        self.calls.append(symbol)
        answer = self.answers.get(symbol, FeedUnavailable)
        if isinstance(answer, Quote):
            return answer
        raise answer("broken")


def test_three_failures_at_the_start_end_the_run(conn: sqlite3.Connection) -> None:
    ids = [add(conn, f"Name {n}", f"N{n}") for n in range(5)]
    add(conn, "Zed", "ZED", "USD")
    feed = Broken({})
    result = refresh_prices(conn, feed, TODAY, "manual")
    # Rates are asked for first, and count among the three.
    assert feed.calls == ["USDSGD=X", "N0", "N1"]
    assert result.unavailable
    assert result.failed == (*(f"Name {n}" for n in range(5)), "Zed")
    assert result.rates_failed == ("USD-SGD",)
    assert all(state(conn, one) == (False, TODAY) for one in ids)


@pytest.mark.parametrize(
    "first", [quote("N0", "1"), UnknownSymbol], ids=["a price", "unknown"]
)
def test_an_answer_among_the_first_three_keeps_the_run_going(
    conn: sqlite3.Connection, first: Quote | type[Exception]
) -> None:
    for n in range(5):
        add(conn, f"Name {n}", f"N{n}")
    feed = Broken({"N2": first, "N4": quote("N4", "4")})
    result = refresh_prices(conn, feed, TODAY, "manual")
    assert len(feed.calls) == 5
    assert not result.unavailable
    assert result.updated == (2 if isinstance(first, Quote) else 1)


def test_a_second_run_at_once_is_told_one_is_running(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    add(conn, "Alpha", "ALP.SI")
    asking, release = threading.Event(), threading.Event()

    class Slow(FakeFeed):
        def quote(self, symbol: str) -> Quote:
            asking.set()
            assert release.wait(5)
            return super().quote(symbol)

    def first() -> None:
        other = connect(tmp_path / "portfolio.db")
        refresh_prices(other, Slow(quotes(quote("ALP.SI", "2"))), TODAY, "daily")
        other.close()

    thread = threading.Thread(target=first)
    thread.start()
    assert asking.wait(5)
    with pytest.raises(RefreshRunning):
        refresh_prices(conn, FakeFeed({}), TODAY, "manual")
    release.set()
    thread.join(5)
    # The lock was let go.
    assert refresh_prices(conn, FakeFeed({}), TODAY, "daily").failed == ("Alpha",)


def test_the_lock_is_let_go_after_an_error(conn: sqlite3.Connection) -> None:
    add(conn, "Alpha", "ALP.SI")
    with pytest.raises(ZeroDivisionError):
        refresh_prices(conn, Broken({"ALP.SI": ZeroDivisionError}), TODAY, "daily")
    assert refresh_prices(conn, FakeFeed({}), TODAY, "daily").updated == 0


def test_a_manual_run_waits_a_minute_after_the_last_one(
    conn: sqlite3.Connection, now: list[dt.datetime]
) -> None:
    add(conn, "Alpha", "ALP.SI")
    feed = FakeFeed(quotes(quote("ALP.SI", "2")))
    assert seconds_until_next_manual(conn, NOW) == 0
    refresh_prices(conn, feed, TODAY, "manual")
    assert seconds_until_next_manual(conn, NOW) == 60
    now[0] = NOW + dt.timedelta(seconds=20.5)
    assert seconds_until_next_manual(conn, now[0]) == 40
    with pytest.raises(RefreshTooSoon) as refused:
        refresh_prices(conn, feed, TODAY, "manual")
    assert refused.value.seconds == 40
    assert len(feed.calls) == 1
    # The daily job is not held to it.
    assert refresh_prices(conn, feed, TODAY, "daily").updated == 1
    now[0] = NOW + dt.timedelta(seconds=60)
    assert refresh_prices(conn, feed, TODAY, "manual").updated == 1


def test_a_daily_run_does_not_delay_a_manual_one(conn: sqlite3.Connection) -> None:
    add(conn, "Alpha", "ALP.SI")
    refresh_prices(conn, FakeFeed({}), TODAY, "daily")
    assert seconds_until_next_manual(conn, NOW) == 0


def test_a_clock_put_back_does_not_block(conn: sqlite3.Connection) -> None:
    add(conn, "Alpha", "ALP.SI")
    refresh_prices(conn, FakeFeed({}), TODAY, "manual")
    assert seconds_until_next_manual(conn, NOW - dt.timedelta(hours=1)) == 0


def test_each_run_is_recorded(conn: sqlite3.Connection) -> None:
    add(conn, "Alpha", "ALP.SI")
    add(conn, "Bravo", "BRV.SI")
    refresh_prices(conn, FakeFeed(quotes(quote("ALP.SI", "2"))), TODAY, "daily")
    [row] = conn.execute("SELECT * FROM feed_runs").fetchall()
    assert tuple(row)[1:] == (
        "2026-12-31T16:05:00+00:00",
        "2026-12-31T16:05:00+00:00",
        "daily",
        1,
        1,
    )


def test_an_instrument_edited_during_the_run_gets_no_price(
    conn: sqlite3.Connection,
) -> None:
    one = add(conn, "Alpha", "ALP.SI")

    class Edits(FakeFeed):
        def quote(self, symbol: str) -> Quote:
            conn.execute("UPDATE instruments SET ticker = 'NEW' WHERE id = ?", (one,))
            conn.commit()
            return super().quote(symbol)

    refresh_prices(conn, Edits(quotes(quote("ALP.SI", "2"))), TODAY, "manual")
    assert rows(conn, one) == []


def test_a_changed_ticker_starts_unchecked(conn: sqlite3.Connection) -> None:
    one = add(conn, "Alpha", "ALP.SI")
    conn.execute(
        "UPDATE instruments SET ticker_checked = 1, "
        "last_fetch_failed_on = '2027-01-01' WHERE id = ?",
        (one,),
    )
    for ticker, expected in (("ALP.SI", (True, TODAY)), ("ALQ.SI", (False, None))):
        instruments.update_details(
            conn,
            one,
            category="Growth",
            sector=None,
            ticker=ticker,
            manual_price=None,
            annual_dividend_per_unit=None,
            today=TODAY,
        )
        assert state(conn, one) == expected


def test_the_demo_feed_knows_every_demo_ticker(conn: sqlite3.Connection) -> None:
    seed(conn, today=TODAY)
    unchecked = conn.execute(
        "SELECT COUNT(*) FROM instruments "
        "WHERE ticker IS NOT NULL AND ticker_checked = 0"
    ).fetchone()[0]
    assert unchecked == 0
    result = refresh_prices(conn, FakeFeed(demo_quotes(TODAY)), TODAY, "manual")
    assert (result.failed, result.rates_failed) == ((), ())
    assert result.updated == 14
