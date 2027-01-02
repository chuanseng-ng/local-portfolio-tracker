"""A day is done when its row is written; the clock may be moved; a total that
would leave a market out is not recorded."""

import datetime as dt
import sqlite3
from collections.abc import Callable
from contextlib import closing

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.jobs.test_daily import (
    DAY,
    FEED,
    NOW,
    backup_of,
    connected,
    count,
)
from tests.routes.test_summary_routes import visible_text

from jobs import daily
from jobs.daily import missed, run_daily
from setup import clock
from setup.config import Config
from setup.db import DB_FILENAME, connect

__all__ = ["connected"]  # a fixture

Factory = Callable[[], sqlite3.Connection]


@pytest.fixture(autouse=True)
def at_job_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utc_now", lambda: NOW)


class Done(BaseException):
    pass


def run_thread(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
    now: list[dt.datetime],
    on_sleep: Callable[[], None],
) -> None:
    def sleep(seconds: float) -> None:
        assert 0 < seconds <= 60
        now[0] += dt.timedelta(seconds=seconds)
        on_sleep()

    monkeypatch.setattr(daily, "utc_now", lambda: now[0])
    monkeypatch.setattr("jobs.daily.time.sleep", sleep)
    with pytest.raises(Done):
        daily.run_forever(app)


def test_a_fetch_without_the_days_row_is_not_a_day_done(
    connected: Factory, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(*_args: object) -> None:
        raise KeyboardInterrupt  # the machine stops; no step catches this

    monkeypatch.setattr(daily, "take_snapshot", crash)
    with pytest.raises(KeyboardInterrupt):
        run_daily(connected, FEED, config, NOW)
    monkeypatch.undo()
    monkeypatch.setattr(clock, "utc_now", lambda: NOW)
    assert not backup_of(config)
    with closing(connected()) as conn:
        assert missed(conn, config, NOW + dt.timedelta(hours=1))

    run_daily(connected, FEED, config, NOW + dt.timedelta(hours=1))
    assert count(connected, "feed_runs") == 1  # not fetched a second time
    assert count(connected, "snapshots") == 1
    assert backup_of(config)


def test_a_fetch_that_never_finished_is_made_again(
    connected: Factory, config: Config
) -> None:
    with closing(connected()) as conn:
        conn.execute(
            "INSERT INTO feed_runs (started_at, kind) VALUES (?, 'daily')",
            (NOW.isoformat(),),
        )
        conn.commit()
    run_daily(connected, FEED, config, NOW)
    assert count(connected, "feed_runs") == 2


def test_runs_resume_after_the_clock_is_put_forward_and_back(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [NOW + dt.timedelta(hours=1)]  # 01:05 on 1 January there
    ran: list[dt.date] = []
    slept = [0]

    zone = app.extensions["portfolio_config"].timezone

    def run(*args: object) -> None:
        ran.append(now[0].astimezone(zone).date())

    def on_sleep() -> None:
        slept[0] += 1
        if len(ran) == 1 and slept[0] == 5:
            now[0] += dt.timedelta(days=31)
        elif len(ran) == 2 and slept[0] == 10:
            now[0] -= dt.timedelta(days=31)
        if len(ran) == 4 or slept[0] > 10_000:
            raise Done

    monkeypatch.setattr(daily, "run_daily", run)
    run_thread(app, monkeypatch, now, on_sleep)
    assert ran == [
        DAY,
        DAY + dt.timedelta(days=31),
        DAY + dt.timedelta(days=1),
        DAY + dt.timedelta(days=2),
    ]


def test_a_day_with_its_row_is_not_run_when_the_clock_returns_to_it(
    app: Flask, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [NOW]
    ran: list[dt.datetime] = []
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        conn.execute(
            "INSERT INTO snapshots "
            "VALUES (?, '0', '0', '0', '0', '0', '0', '0', 'all')",
            (DAY.isoformat(),),
        )
        conn.commit()

    def on_sleep() -> None:
        if now[0] > NOW + dt.timedelta(hours=2):
            raise Done

    monkeypatch.setattr(daily, "run_daily", lambda *a: ran.append(now[0]))
    run_thread(app, monkeypatch, now, on_sleep)
    assert ran == []


# --- a market with no exchange rate ------------------------------------------

SKIPPED = "Today's history snapshot was skipped: no exchange rate for TWD."


def hold_in_taiwan(factory: Factory) -> None:
    with closing(factory()) as conn:
        conn.execute(
            "INSERT INTO instruments (name, market_code, category) "
            "VALUES ('Chip Maker', 'TWD', 'Growth')"
        )
        conn.execute(
            "INSERT INTO transactions (instrument_id, date, type, units, price, fees) "
            "SELECT id, '2026-12-01', 'Buy', '10', '1', '0' FROM instruments "
            "WHERE name = 'Chip Maker'"
        )
        conn.commit()


def test_a_total_without_a_market_is_not_recorded_and_the_summary_says_so(
    connected: Factory,
    config: Config,
    auth_client: FlaskClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    hold_in_taiwan(connected)
    run_daily(connected, None, config, NOW)
    assert count(connected, "snapshots") == 0
    assert "no exchange rate for TWD" in caplog.text
    assert backup_of(config)
    assert SKIPPED in visible_text(auth_client.get("/").text).replace("&#39;", "'")

    with closing(connected()) as conn:
        conn.execute("INSERT INTO fx_rates VALUES ('TWD-SGD', '2027-01-01', '0.04')")
        conn.commit()
    run_daily(connected, None, config, NOW)
    assert count(connected, "snapshots") == 1
    assert "snapshot was skipped" not in auth_client.get("/").text


def test_a_skip_of_an_earlier_day_says_which_day(
    connected: Factory, config: Config, auth_client: FlaskClient
) -> None:
    hold_in_taiwan(connected)
    run_daily(connected, None, config, NOW - dt.timedelta(days=2))
    text = visible_text(auth_client.get("/").text)
    assert "history snapshot for 30 Dec 2026 was skipped" in text
    assert "Today" not in text
