"""Asking the feed for past exchange rates. All names and rates invented."""

import datetime as dt
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from domain import rate_history, refresh
from domain.conversion import DayRate, rate_book
from domain.ledger import Txn
from domain.refresh import refresh_prices
from feed.base import BadQuote, DayClose, FeedUnavailable, Quote, UnknownSymbol
from feed.fake import FakeFeed
from repository import imports, instruments, prices, transactions
from setup.db import connect, migrate

D = Decimal
TODAY = dt.date(2027, 1, 2)
YESTERDAY = TODAY - dt.timedelta(days=1)
IN_2024 = dt.date(2024, 5, 10)
IN_2026 = dt.date(2026, 3, 13)
RATE = Quote("USDSGD=X", "USD/SGD", "SGD", D("1.30"), TODAY)
CLOSES = {"USDSGD=X": {IN_2024: D("1.35"), IN_2026: D("1.28")}}


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "test.db")
    migrate(conn)
    yield conn
    conn.close()


@pytest.fixture(autouse=True)
def now(monkeypatch: pytest.MonkeyPatch) -> None:
    moment = dt.datetime(2027, 1, 2, 12, tzinfo=dt.UTC)
    monkeypatch.setattr("setup.clock.utc_now", lambda: moment)


def add(
    conn: sqlite3.Connection,
    *dated: tuple[str, dt.date],
    market: str = "USD",
    ticker: str | None = None,
) -> int:
    new_id = instruments.create(
        conn,
        name=f"Invented {market} {ticker}",
        market_code=market,
        category="Growth",
        ticker=ticker,
    )
    bought = Txn(None, dt.date(2000, 1, 3), "Buy", D(100), D(3), D(0), None)
    transactions.insert(conn, new_id, bought, None)
    for kind, day in dated:
        txn = Txn(None, day, kind, D(1), D(3), D(0), None)  # type: ignore[arg-type]
        transactions.insert(conn, new_id, txn, None)
    conn.commit()
    return new_id


def run(conn: sqlite3.Connection, feed: FakeFeed, today: dt.date = TODAY) -> None:
    refresh_prices(conn, feed, today, "daily")


def asked(feed: FakeFeed) -> list[int]:
    """The year each request for past rates was about."""
    return [end.year for _, _, end in feed.closes_calls]


def test_wanted_is_the_years_with_a_day_that_has_no_rate_of_its_own(
    conn: sqlite3.Connection,
) -> None:
    add(conn, ("Div", IN_2024), ("Sell", IN_2026), ("Div", dt.date(2025, 2, 3)))
    add(conn, ("Div", dt.date(2023, 2, 3)), market="SGD")
    add(conn, ("Div", dt.date(2022, 2, 3)), ticker="OWN")
    # Serves 2025's dividend, four days later: it could still move.
    prices.set_rate(conn, "USD-SGD", dt.date(2025, 1, 30), D("1.33"))
    # 2022's has the rate of its own day.
    prices.set_rate(conn, "USD-SGD", dt.date(2022, 2, 3), D("1.36"))
    conn.commit()
    assert rate_history.wanted(conn, TODAY) == [
        ("USD", 2026),
        ("USD", 2025),
        ("USD", 2024),
    ]


def test_a_second_dividend_does_not_move_the_first(
    conn: sqlite3.Connection,
) -> None:
    saturday = dt.date(2024, 5, 11)
    before, friday = dt.date(2024, 5, 7), dt.date(2024, 5, 10)
    first = add(conn, ("Div", saturday))
    # Serves the Saturday from four days before.
    prices.set_rate(conn, "USD-SGD", before, D("1.31"))
    conn.commit()
    feed = FakeFeed({}, closes={"USDSGD=X": {friday: D("1.36")}})
    run(conn, feed)
    assert asked(feed) == [2024]
    settled = rate_book(conn, ["USD"]).on("USD", saturday)
    assert settled == DayRate(D("1.36"), friday, True)

    txn = Txn(None, dt.date(2024, 9, 2), "Div", D(1), D(1), D(0), None)
    transactions.insert(conn, first, txn, None)
    conn.commit()
    run(conn, feed, TODAY + dt.timedelta(days=30))
    assert rate_book(conn, ["USD"]).on("USD", saturday) == settled


def test_a_served_day_is_not_asked_about_again_once_answered(
    conn: sqlite3.Connection,
) -> None:
    add(conn, ("Div", dt.date(2024, 5, 11)))
    feed = FakeFeed({}, closes={"USDSGD=X": {IN_2024: D("1.36")}})
    run(conn, feed)
    run(conn, feed, TODAY + dt.timedelta(days=400))
    assert asked(feed) == [2024]


def test_a_day_after_the_last_answer_is_asked_about_at_once(
    conn: sqlite3.Connection,
) -> None:
    first = add(conn, ("Div", dt.date(2026, 3, 14)))
    feed = FakeFeed({}, closes=CLOSES)
    run(conn, feed, dt.date(2026, 3, 16))
    txn = Txn(None, dt.date(2026, 3, 17), "Div", D(1), D(1), D(0), None)
    transactions.insert(conn, first, txn, None)
    conn.commit()
    run(conn, feed, dt.date(2026, 3, 18))
    assert [end for _, _, end in feed.closes_calls] == [
        dt.date(2026, 3, 15),
        dt.date(2026, 3, 17),
    ]
    run(conn, feed, dt.date(2026, 3, 19))
    assert len(feed.closes_calls) == 2


class Stuck(FakeFeed):
    """Gives no answer about the US dollar."""

    def closes(
        self, symbol: str, currency: str, start: dt.date, end: dt.date
    ) -> tuple[DayClose, ...]:
        if symbol != "USDSGD=X":
            return super().closes(symbol, currency, start, end)
        self.closes_calls.append((symbol, start, end))
        raise FeedUnavailable("HTTP 500")


def test_a_stuck_currency_does_not_starve_another(conn: sqlite3.Connection) -> None:
    add(conn, *[("Div", dt.date(year, 5, 10)) for year in (2024, 2025, 2026)])
    add(conn, ("Div", dt.date(2020, 5, 10)), market="TWD")
    feed = Stuck({}, closes={"TWDSGD=X": {dt.date(2020, 5, 8): D("0.04")}})
    run(conn, feed)
    assert asked(feed) == [2026, 2025, 2024]
    run(conn, feed)
    assert asked(feed)[3] == 2020
    assert prices.rates(conn, "TWD-SGD") == [(dt.date(2020, 5, 8), D("0.04"))]


def test_years_that_went_unanswered_take_their_turns(
    conn: sqlite3.Connection,
) -> None:
    add(conn, *[("Div", dt.date(year, 5, 10)) for year in range(2022, 2027)])
    feed = Stuck({})
    for _ in range(3):
        run(conn, feed)
    # Never-tried first, then the one left longest.
    assert asked(feed) == [2026, 2025, 2024, 2023, 2022, 2026, 2025, 2024, 2023]


def test_looking_is_whether_a_missing_rate_would_be_asked_for(
    conn: sqlite3.Connection,
) -> None:
    add(conn, ("Div", IN_2024))
    assert rate_history.looking(conn, TODAY, ["USD"])
    assert not rate_history.looking(conn, TODAY, ["GBP"])
    run(conn, FakeFeed({}, closes={"USDSGD=X": {}}))
    assert not rate_history.looking(conn, TODAY + dt.timedelta(days=6), ["USD"])
    assert rate_history.looking(conn, TODAY + dt.timedelta(days=7), ["USD"])


def test_an_entry_dated_after_today_is_not_asked_about(
    conn: sqlite3.Connection,
) -> None:
    add(conn, ("Div", dt.date(2027, 3, 1)))
    assert rate_history.wanted(conn, TODAY) == []


def test_a_year_is_asked_newest_first_and_stored(conn: sqlite3.Connection) -> None:
    add(conn, ("Div", IN_2024), ("Sell", IN_2026))
    feed = FakeFeed({RATE.symbol: RATE}, closes=CLOSES)
    run(conn, feed)
    assert feed.closes_calls == [
        ("USDSGD=X", dt.date(2025, 12, 25), dt.date(2026, 12, 31)),
        ("USDSGD=X", dt.date(2023, 12, 25), dt.date(2024, 12, 31)),
    ]
    assert prices.rates(conn, "USD-SGD") == [
        (IN_2024, D("1.35")),
        (IN_2026, D("1.28")),
        (TODAY, D("1.30")),
    ]


def test_this_year_ends_yesterday(conn: sqlite3.Connection) -> None:
    today = dt.date(2026, 6, 15)
    add(conn, ("Div", IN_2026))
    feed = FakeFeed({})
    run(conn, feed, today)
    assert feed.closes_calls == [
        ("USDSGD=X", dt.date(2025, 12, 25), dt.date(2026, 6, 14))
    ]


def test_a_rate_already_on_file_is_kept(conn: sqlite3.Connection) -> None:
    add(conn, ("Div", IN_2024), ("Div", dt.date(2024, 9, 2)))
    prices.set_rate(conn, "USD-SGD", IN_2024, D("1.40"))
    conn.commit()
    run(conn, FakeFeed({}, closes=CLOSES))
    assert prices.rates(conn, "USD-SGD")[0] == (IN_2024, D("1.40"))
    assert not prices.add_rate_if_missing(conn, "USD-SGD", IN_2024, D(2))


@pytest.mark.parametrize("error", [None, BadQuote("odd"), UnknownSymbol("USDSGD=X")])
def test_any_answer_is_not_asked_for_again_until_seven_days_on(
    conn: sqlite3.Connection, error: Exception | None
) -> None:
    class Answers(FakeFeed):
        def closes(
            self, symbol: str, currency: str, start: dt.date, end: dt.date
        ) -> tuple[DayClose, ...]:
            super().closes(symbol, currency, start, end)
            if error:
                raise error
            return ()

    add(conn, ("Div", IN_2024))
    feed = Answers({}, closes=CLOSES)
    run(conn, feed)
    run(conn, feed, TODAY + dt.timedelta(days=6))
    assert asked(feed) == [2024]
    run(conn, feed, TODAY + dt.timedelta(days=7))
    assert asked(feed) == [2024, 2024]


def test_a_feed_that_gives_no_answer_is_asked_again_next_time(
    conn: sqlite3.Connection,
) -> None:
    add(conn, ("Div", IN_2024))
    feed = FakeFeed({}, unavailable=True)
    run(conn, feed)
    run(conn, feed)
    assert asked(feed) == [2024, 2024]
    assert prices.rates(conn, "USD-SGD") == []


def test_three_years_without_an_answer_and_no_more_are_asked(
    conn: sqlite3.Connection,
) -> None:
    add(conn, *[("Div", dt.date(year, 5, 10)) for year in range(2020, 2027)])
    feed = FakeFeed({}, unavailable=True)
    run(conn, feed)
    assert asked(feed) == [2026, 2025, 2024]


def test_the_run_time_limit_covers_past_rates_and_the_rest_continues(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [0.0]
    monkeypatch.setattr(refresh, "_seconds", lambda: clock[0])

    class Slow(FakeFeed):
        def closes(
            self, symbol: str, currency: str, start: dt.date, end: dt.date
        ) -> tuple[DayClose, ...]:
            clock[0] += refresh.RUN_LIMIT_S
            return super().closes(symbol, currency, start, end)

    add(conn, ("Div", IN_2024), ("Sell", IN_2026))
    feed = Slow({}, closes=CLOSES)
    run(conn, feed)
    assert asked(feed) == [2026]
    clock[0] = 0
    run(conn, feed)
    assert asked(feed) == [2026, 2024]


def test_prices_and_dividend_rates_come_before_past_rates(
    conn: sqlite3.Connection,
) -> None:
    order: list[str] = []

    class Watching(FakeFeed):
        def quote(self, symbol: str) -> Quote:
            order.append(symbol)
            return super().quote(symbol)

        def closes(
            self, symbol: str, currency: str, start: dt.date, end: dt.date
        ) -> tuple[DayClose, ...]:
            order.append("closes " + symbol)
            raise FeedUnavailable("slow")

    add(conn, ("Div", IN_2024), ticker="HERON")
    heron = Quote("HERON", "Heron", "USD", D(4), TODAY)
    result = refresh_prices(
        conn, Watching({"HERON": heron, RATE.symbol: RATE}), TODAY, "daily"
    )
    assert order == ["USDSGD=X", "HERON", "closes USDSGD=X"]
    assert (result.updated, result.failed, result.unavailable) == (1, (), False)


def test_past_rates_going_unanswered_are_counted_apart() -> None:
    class Silent(FakeFeed):
        def closes(
            self, symbol: str, currency: str, start: dt.date, end: dt.date
        ) -> tuple[DayClose, ...]:
            self.closes_calls.append((symbol, start, end))
            raise FeedUnavailable("timed out")

    feed = Silent({RATE.symbol: RATE})
    asker = refresh._Asker(feed)
    for _ in range(5):
        assert asker.closes("USDSGD=X", "SGD", IN_2024, IN_2026) is None
    assert len(feed.closes_calls) == 3
    assert asker.quote(RATE.symbol) == RATE


def test_past_rates_are_fetched_when_nothing_else_is_wanted(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(conn, ("Div", IN_2024))
    monkeypatch.setattr(instruments, "markets_in_use", lambda conn: set())
    feed = FakeFeed({}, closes=CLOSES)
    run(conn, feed)
    assert asked(feed) == [2024]
    assert prices.rates(conn, "USD-SGD") == [(IN_2024, D("1.35"))]


def test_a_wipe_clears_what_was_asked_so_it_is_fetched_again(
    conn: sqlite3.Connection,
) -> None:
    add(conn, ("Div", IN_2024))
    feed = FakeFeed({}, closes=CLOSES)
    run(conn, feed)
    imports.delete_all(conn)
    conn.commit()
    add(conn, ("Div", IN_2024))
    run(conn, feed)
    assert asked(feed) == [2024, 2024]
    assert prices.rates(conn, "USD-SGD") == [(IN_2024, D("1.35"))]
