"""The daily job: fetch prices, write the day's totals, back up the database.

It runs on a thread of the web process. The time is looked at every minute
rather than slept through, so a clock that is put right, or a machine that was
suspended, does not move the job.
"""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import closing
from functools import partial
from zoneinfo import ZoneInfo

from flask import Flask

from domain.refresh import refresh_prices
from domain.snapshot import take_snapshot
from feed.base import Feed
from jobs.backup import write_backup
from repository import feed_state, snapshots
from setup.clock import utc_now
from setup.config import Config
from setup.db import DB_FILENAME, connect

_LOOK_EVERY_S = 60

log = logging.getLogger(__name__)

Connections = Callable[[], sqlite3.Connection]


def _due(day: dt.date, at: dt.time, zone: ZoneInfo) -> dt.datetime:
    """When the run of ``day`` is due, in UTC.

    A time the clock skips comes an hour later; one it passes twice counts the
    first time.
    """
    return dt.datetime.combine(day, at, tzinfo=zone).astimezone(dt.UTC)


def next_run(now: dt.datetime, at: dt.time, zone: ZoneInfo) -> dt.datetime:
    """The first time after ``now`` that the job is due."""
    day = now.astimezone(zone).date()
    due = _due(day, at, zone)
    return due if due > now else _due(day + dt.timedelta(days=1), at, zone)


def missed(conn: sqlite3.Connection, config: Config, now: dt.datetime) -> bool:
    """Whether today's run is due and not done.

    A day is done when its row of totals is there: a fetch alone does not show
    that the rest followed.
    """
    day = now.astimezone(config.timezone).date()
    if now < _due(day, config.daily_job_time, config.timezone):
        return False
    return not snapshots.exists(conn, day)


def _step(name: str, work: Callable[[], object]) -> None:
    try:
        work()
    # Nothing one step does wrong may stop the next, or the thread.
    except Exception:
        log.exception("Daily job: the %s failed", name)


def run_daily(
    conn_factory: Connections, feed: Feed | None, config: Config, now: dt.datetime
) -> None:
    """Do each step for the day of ``now``; failures are logged, not raised."""
    day = now.astimezone(config.timezone).date()

    def fetch(found: Feed) -> None:
        with closing(conn_factory()) as conn:
            # When catching up on a day whose fetch was made, it is not repeated.
            done = feed_state.last_finished(conn, "daily")
            if done is None or done.astimezone(config.timezone).date() != day:
                refresh_prices(conn, found, day, "daily")

    def snapshot() -> None:
        with closing(conn_factory()) as conn:
            if missing := take_snapshot(conn, day):
                log.warning(
                    "Daily job: the history snapshot of %s was skipped: "
                    "no exchange rate for %s",
                    day.isoformat(),
                    ", ".join(missing),
                )

    def backup() -> None:
        write_backup(config.data_dir / DB_FILENAME, config.data_dir / "backups", day)

    if feed is not None:
        _step("price fetch", partial(fetch, feed))
    _step("snapshot", snapshot)
    _step("backup", backup)


def run_forever(app: Flask) -> None:
    """Run each day once its time has passed, starting with today if it has.

    What is due is worked out afresh from the clock at every look, so that
    putting it forward or back does not leave the job waiting for a far day.
    """
    config: Config = app.extensions["portfolio_config"]
    feed: Feed | None = app.extensions["feed"]
    factory = partial(connect, config.data_dir / DB_FILENAME)
    # A day is tried once by this thread, whatever came of it.
    tried: set[dt.date] = set()

    def look() -> None:
        now = utc_now()
        day = now.astimezone(config.timezone).date()
        if day in tried:
            return
        with closing(factory()) as conn:
            due = missed(conn, config, now)
        if due:
            tried.add(day)
            run_daily(factory, feed, config, now)

    while True:
        _step("run", look)
        now = utc_now()
        left = next_run(now, config.daily_job_time, config.timezone) - now
        time.sleep(min(left.total_seconds(), _LOOK_EVERY_S))


def start_scheduler(app: Flask) -> None:
    """Start the daily job's thread, once for an app."""
    if "scheduler" in app.extensions:
        return
    # A daemon, so that it never keeps the process from ending.
    thread = threading.Thread(
        target=run_forever, args=(app,), name="daily-job", daemon=True
    )
    app.extensions["scheduler"] = thread
    thread.start()
