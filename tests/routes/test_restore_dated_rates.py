"""Restoring an export, and the exchange rates of past days. All figures invented."""

import datetime as dt
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.restore import files
from tests.routes.conftest import Portfolio
from tests.routes.test_restore_routes import (
    confirm,
    database,
    upload,
    words,
)
from werkzeug.test import TestResponse

from domain import rate_history, refresh
from domain.refresh import refresh_prices
from feed.base import DayClose
from feed.fake import FakeFeed
from repository import imports, prices
from restore import reader, service
from routes import restore_routes
from setup.db import connect, migration_names

D = Decimal
# A dividend's own day with a rate, a sale served by the Friday before, and a
# dividend with no rate near it, which the latest one stands in for.
ON_ITS_DAY = dt.date(2025, 3, 3)
FRIDAY = dt.date(2025, 9, 5)
NO_RATE = dt.date(2024, 5, 6)
LATEST = dt.date(2026, 12, 30)
ON_FILE = {ON_ITS_DAY: D("1.40"), FRIDAY: D("1.35"), LATEST: D("1.30")}
# What the feed now says of those days: other than what is on file.
NOW_SAYS = {
    ON_ITS_DAY: D("1.49"),
    FRIDAY: D("1.44"),
    NO_RATE: D("1.20"),
}
AMOUNT = re.compile(r'<span class="amount-value">([^<]*)</span>')


def add_records(portfolio: Portfolio) -> None:
    cobalt = portfolio.instrument("Cobalt Cloud", "USD", price="25")
    portfolio.txn(cobalt, "Buy", "100", "10", day="2024-01-02")
    portfolio.txn(cobalt, "Div", "7", "1", day=NO_RATE.isoformat())
    portfolio.txn(cobalt, "Div", "100", "1", day=ON_ITS_DAY.isoformat())
    portfolio.txn(cobalt, "Sell", "10", "15", day="2025-09-08")
    for day, value in ON_FILE.items():
        prices.set_rate(portfolio.conn, "USD-SGD", day, value)
    # The feed had nothing for 2024, and this app has been told so.
    prices.set_year_asked(portfolio.conn, "USD-SGD", 2024, today())
    portfolio.conn.commit()


def rates(conn: sqlite3.Connection) -> dict[dt.date, Decimal]:
    return dict(prices.rates(conn, "USD-SGD"))


def empty_the_app(conn: sqlite3.Connection) -> None:
    imports.delete_all(conn)
    conn.commit()


def yearly(client: FlaskClient) -> tuple[list[str], str]:
    response = client.get("/yearly")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    return AMOUNT.findall(html), words(html)


def test_the_same_export_and_the_same_figures_come_back(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_records(portfolio)
    figures, said = yearly(auth_client)
    # 100 at 1.40, 7 at the latest 1.30 for want of its day's, a gain of 50 at 1.35.
    assert {"S$ 140.00", "S$ 9.10", "+S$ 67.50"} <= set(figures)
    assert "1 entry has no exchange rate on file for its day" in said
    export = files.export_of(database(app))

    empty_the_app(portfolio.conn)
    assert yearly(auth_client)[0] != figures
    assert confirm(auth_client, export).status_code == 302

    assert yearly(auth_client)[0] == figures
    assert rates(portfolio.conn) == ON_FILE
    again = files.members(files.export_of(database(app)))
    assert again == files.members(export)


def test_the_years_are_asked_again_and_no_rate_on_file_is_overwritten(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_records(portfolio)
    export = files.export_of(database(app))
    figures, _ = yearly(auth_client)
    assert prices.years_asked(portfolio.conn)

    # Into the same app, which had asked about 2024 already.
    assert confirm(auth_client, export).status_code == 302
    assert prices.years_asked(portfolio.conn) == {}
    assert rate_history.wanted(portfolio.conn, today()) == [
        ("USD", 2025),
        ("USD", 2024),
    ]

    feed = FakeFeed({}, closes={"USDSGD=X": NOW_SAYS})
    refresh_prices(portfolio.conn, feed, today(), "daily")
    assert [end.year for _, _, end in feed.closes_calls] == [2025, 2024]
    # The day the export lacked is filled; the others stand as they were.
    found = rates(portfolio.conn)
    assert found[NO_RATE] == D("1.20")
    assert {day: found[day] for day in ON_FILE} == ON_FILE
    after, said = yearly(auth_client)
    assert "no exchange rate on file" not in said
    changed = [(a, b) for a, b in zip(figures, after, strict=True) if a != b]
    # Only what the dividend of that day, and the totals over it, come to.
    assert ("S$ 9.10", "S$ 8.40") in changed
    assert "S$ 140.00" in after
    assert "+S$ 67.50" in after


class RestoringFeed(FakeFeed):
    """One that has a restore sent while a run waits for its past rates."""

    def __init__(self, send: Callable[[], TestResponse]) -> None:
        super().__init__({}, closes={"USDSGD=X": NOW_SAYS})
        self.send = send
        self.answers: list[str] = []

    def closes(
        self, symbol: str, currency: str, start: dt.date, end: dt.date
    ) -> tuple[DayClose, ...]:
        self.answers.append(words(self.send().text))
        return super().closes(symbol, currency, start, end)


def test_no_restore_while_past_rates_are_being_filled(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add_records(portfolio)
    export = files.export_of(database(app))
    feed = RestoringFeed(lambda: confirm(auth_client, export))
    refresh_prices(portfolio.conn, feed, today(), "daily")
    assert feed.answers
    assert all(restore_routes.REFRESHING in said for said in feed.answers)
    assert not (database(app).parent / "backups").exists()


def test_no_past_rate_is_asked_for_during_a_restore(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_records(portfolio)
    export = files.export_of(database(app))
    feed = FakeFeed({}, closes={"USDSGD=X": NOW_SAYS})
    tried: list[str] = []
    restore = service.restore

    def meanwhile(
        conn: sqlite3.Connection,
        prepared: sqlite3.Connection,
        *,
        commit: bool = True,
    ) -> dict[str, int]:
        monkeypatch.setattr(refresh, "DAILY_WAIT_S", 0)
        with closing(connect(database(app))) as other:
            for kind in ("manual", "daily"):
                with pytest.raises(refresh.RefreshRunning):
                    refresh_prices(other, feed, today(), kind)
                tried.append(kind)
        return restore(conn, prepared, commit=commit)

    monkeypatch.setattr(service, "restore", meanwhile)
    assert confirm(auth_client, export).status_code == 302
    assert tried == ["manual", "daily"]
    assert feed.closes_calls == []
    assert rates(portfolio.conn) == ON_FILE


def test_the_first_version_ends_fully_upgraded_and_its_pages_show(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    folder = Path(__file__).parents[1] / "restore"
    version_1 = files.holding((folder / "version1-restore.json").read_bytes())
    file = reader.read(version_1)
    assert file.migrations[-1] == "0012_unlisted.sql"
    with closing(service.prepare(file)) as prepared:
        rows = prepared.execute("SELECT name FROM schema_migrations")
        done = [row[0] for row in rows]
        assert sorted(done) == sorted(migration_names())
        assert "0015_rate_history.sql" in done
        assert prices.years_asked(prepared) == {}

    assert "What would be restored" in upload(auth_client, version_1).text
    response = confirm(auth_client, version_1)
    assert response.status_code == 302
    summary = words(auth_client.get("/").text)
    assert restore_routes.DONE_UPGRADED in summary
    assert "S$ 25.00" in summary  # the cost of the one purchase
    # Neither a dividend nor a sale in it, so the page renders with no figures.
    assert yearly(auth_client)[0] == []
    history = auth_client.get("/history?range=all")
    assert history.status_code == 200
    assert "2 Jan 2026" in words(history.text)
