"""The daily job: when it runs, what it does, and the thread it runs on."""

import datetime as dt
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from flask import Flask

from feed.base import Quote
from feed.fake import FakeFeed
from jobs import daily
from jobs.daily import missed, next_run, run_daily, start_scheduler
from repository import instruments
from setup.config import Config
from setup.db import DB_FILENAME, connect

SINGAPORE = ZoneInfo("Asia/Singapore")
LONDON = ZoneInfo("Europe/London")
AT = dt.time(0, 5)
# 00:05 on 1 January 2027 in Singapore.
NOW = dt.datetime(2026, 12, 31, 16, 5, tzinfo=dt.UTC)
DAY = dt.date(2027, 1, 1)


def utc(*parts: int) -> dt.datetime:
    return dt.datetime(*parts, tzinfo=dt.UTC)  # type: ignore[misc,arg-type]


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (utc(2026, 12, 31, 16, 0), NOW),  # five minutes before
        (NOW, utc(2027, 1, 1, 16, 5)),  # at the time: the next one
        (utc(2026, 12, 31, 16, 6), utc(2027, 1, 1, 16, 5)),
        (utc(2026, 12, 31, 15, 59), NOW),  # still 31 December there
    ],
)
def test_the_next_run_without_summer_time(
    now: dt.datetime, expected: dt.datetime
) -> None:
    assert next_run(now, AT, SINGAPORE) == expected


@pytest.mark.parametrize(
    ("now", "at", "expected"),
    [
        # Winter, then the same clock time an hour earlier in UTC in summer.
        (utc(2027, 3, 27, 12), dt.time(23, 0), utc(2027, 3, 27, 23, 0)),
        (utc(2027, 3, 28, 12), dt.time(23, 0), utc(2027, 3, 28, 22, 0)),
        # 01:30 does not happen on 28 March: it runs once, as the clock jumps.
        (utc(2027, 3, 28, 0, 0), dt.time(1, 30), utc(2027, 3, 28, 1, 30)),
        (utc(2027, 3, 28, 1, 30), dt.time(1, 30), utc(2027, 3, 29, 0, 30)),
        # 01:30 happens twice on 31 October: only the first counts.
        (utc(2027, 10, 31, 0, 0), dt.time(1, 30), utc(2027, 10, 31, 0, 30)),
        (utc(2027, 10, 31, 0, 30), dt.time(1, 30), utc(2027, 11, 1, 1, 30)),
    ],
)
def test_the_next_run_across_summer_time(
    now: dt.datetime, at: dt.time, expected: dt.datetime
) -> None:
    assert next_run(now, at, LONDON) == expected


@pytest.fixture
def connected(app: Flask, config: Config) -> Callable[[], sqlite3.Connection]:
    def factory() -> sqlite3.Connection:
        return connect(config.data_dir / DB_FILENAME)

    with closing(factory()) as conn:
        instruments.create(
            conn,
            name="Orchid Bank",
            market_code="SGD",
            category="Growth",
            ticker="ORC.SI",
        )
        conn.execute(
            "INSERT INTO transactions (instrument_id, date, type, units, price, fees) "
            "SELECT id, '2026-12-01', 'Buy', '10', '1', '0' FROM instruments"
        )
        conn.commit()
    return factory


FEED = FakeFeed({"ORC.SI": Quote("ORC.SI", "Orchid", "SGD", Decimal("2"), DAY)})


def count(factory: Callable[[], sqlite3.Connection], table: str) -> int:
    with closing(factory()) as conn:
        return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])  # noqa: S608


def backup_of(config: Config) -> bool:
    return (config.data_dir / "backups" / "portfolio-2027-01-01.sqlite3").is_file()


def test_it_fetches_writes_the_days_row_and_backs_up(
    connected: Callable[[], sqlite3.Connection], config: Config
) -> None:
    run_daily(connected, FEED, config, NOW)
    with closing(connected()) as conn:
        [run] = conn.execute("SELECT kind, updated FROM feed_runs").fetchall()
        assert tuple(run) == ("daily", 1)
        [row] = conn.execute("SELECT date, value FROM snapshots").fetchall()
        # The day where the owner is, and the price just fetched.
        assert row["date"] == "2027-01-01"
        assert Decimal(row["value"]) == Decimal(20)
    assert backup_of(config)


def test_with_the_feed_off_it_still_writes_and_backs_up(
    connected: Callable[[], sqlite3.Connection], config: Config
) -> None:
    run_daily(connected, None, config, NOW)
    assert count(connected, "feed_runs") == 0
    assert count(connected, "snapshots") == 1
    assert backup_of(config)


@pytest.mark.parametrize("broken", ["refresh_prices", "take_snapshot"])
def test_each_step_runs_whatever_became_of_the_one_before(
    connected: Callable[[], sqlite3.Connection],
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    broken: str,
) -> None:
    def fail(*_args: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(daily, broken, fail)
    run_daily(connected, FEED, config, NOW)  # nothing is raised
    assert count(connected, "snapshots") == (broken != "take_snapshot")
    assert backup_of(config)
    assert "boom" in caplog.text


def test_a_backup_that_fails_is_only_logged(
    connected: Callable[[], sqlite3.Connection],
    config: Config,
    caplog: pytest.LogCaptureFixture,
) -> None:
    (config.data_dir / "backups").write_text("in the way")
    run_daily(connected, FEED, config, NOW)
    assert count(connected, "snapshots") == 1
    assert "backup failed" in caplog.text


def test_a_run_is_missed_once_the_time_has_passed(
    connected: Callable[[], sqlite3.Connection], config: Config
) -> None:
    config = replace(config, daily_job_time=dt.time(9, 0))
    before, after = utc(2027, 1, 1, 0, 59), utc(2027, 1, 1, 1, 0)
    with closing(connected()) as conn:
        assert not missed(conn, config, before)
        assert missed(conn, config, after)


@pytest.mark.parametrize("feed", [FEED, None], ids=["fetched", "feed off"])
def test_a_run_is_not_repeated_on_the_day_it_happened(
    connected: Callable[[], sqlite3.Connection],
    config: Config,
    feed: FakeFeed | None,
) -> None:
    run_daily(connected, feed, config, NOW)
    with closing(connected()) as conn:
        assert not missed(conn, config, NOW + dt.timedelta(hours=3))
        # The day after, it has been missed again.
        assert missed(conn, config, NOW + dt.timedelta(days=1, hours=1))


def test_a_daily_fetch_counts_even_without_its_row(
    connected: Callable[[], sqlite3.Connection], config: Config
) -> None:
    run_daily(connected, FEED, config, NOW)
    with closing(connected()) as conn:
        conn.execute("DELETE FROM snapshots")
        assert not missed(conn, config, NOW + dt.timedelta(hours=1))


def test_the_thread_catches_up_and_then_waits_for_the_time(
    app: Flask, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [NOW + dt.timedelta(hours=1)]
    ran: list[dt.datetime] = []
    waits: list[float] = []

    class Done(BaseException):
        pass

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += dt.timedelta(seconds=seconds)
        if len(ran) == 3:
            raise Done

    def run(*args: object) -> None:
        ran.append(now[0])
        if len(ran) == 2:
            raise RuntimeError("one bad night must not end the job")

    monkeypatch.setattr(daily, "utc_now", lambda: now[0])
    monkeypatch.setattr("jobs.daily.time.sleep", sleep)
    monkeypatch.setattr(daily, "run_daily", run)
    with pytest.raises(Done):
        daily.run_forever(app)
    assert ran == [
        NOW + dt.timedelta(hours=1),  # caught up at once
        NOW + dt.timedelta(days=1),
        NOW + dt.timedelta(days=2),
    ]
    # Short waits, so that a clock that is put right is soon noticed.
    assert max(waits) <= 60


def test_there_is_one_daemon_thread_however_often_it_is_started(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    started: list[Flask] = []

    def forever(given: Flask) -> None:
        started.append(given)
        release.wait(5)

    monkeypatch.setattr(daily, "run_forever", forever)
    start_scheduler(app)
    thread = app.extensions["scheduler"]
    start_scheduler(app)
    assert app.extensions["scheduler"] is thread
    assert thread.daemon
    release.set()
    thread.join(5)
    assert started == [app]


def test_making_an_app_starts_no_thread(app: Flask) -> None:
    assert "scheduler" not in app.extensions
    assert "daily-job" not in {t.name for t in threading.enumerate()}


def test_the_servers_entry_point_starts_it(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    import main

    started: list[Flask] = []
    monkeypatch.setattr(main, "_config", lambda: config)
    monkeypatch.setattr(main, "start_scheduler", started.append)
    assert started == [main.app_from_env()]
