"""The demo's history, cash and what it holds outside the market."""

import datetime as dt
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from flask import Flask, template_rendered
from flask.testing import FlaskClient
from tests.conftest import PASSWORD, USERNAME, today

from demo.seed import demo_closes, seed
from domain.cash import cents, trade_entries, with_running
from domain.conversion import rate_book
from domain.snapshot import take_snapshot
from feed.base import fx_symbol
from feed.fake import FakeFeed
from main import create_app
from repository import cash_entries, other_assets, prices, snapshots, transactions
from setup.config import Config
from setup.db import DB_FILENAME, connect, migrate

TODAY = dt.date(2027, 1, 2)
_OWNERS_TABLES = (
    "instruments",
    "transactions",
    "prices",
    "fx_rates",
    "cash_entries",
    "manual_holdings",
    "retirement_balances",
    "snapshots",
    "snapshot_skips",
    "feed_runs",
)


def _open(path: Path) -> sqlite3.Connection:
    conn = connect(path)
    migrate(conn)
    return conn


@pytest.fixture
def seeded(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    with closing(_open(tmp_path / "demo.db")) as conn:
        seed(conn, today=TODAY)
        yield conn


@pytest.fixture
def demo(config: Config) -> Flask:
    app = create_app(replace(config, demo=True))
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    return app


def _client(app: Flask) -> FlaskClient:
    client = app.test_client()
    client.post("/login", data={"username": USERNAME, "password": PASSWORD})
    return client


def _page(app: Flask, path: str) -> tuple[str, dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    def keep(_sender: Flask, template: Any, context: dict[str, Any], **_: Any) -> None:
        seen.append(context)

    client = _client(app)
    with template_rendered.connected_to(keep, app):
        response = client.get(path)
    assert response.status_code == 200
    return response.text, seen[-1]


def _rows(conn: sqlite3.Connection) -> list[tuple[Any, ...]]:
    return [tuple(r) for r in conn.execute("SELECT * FROM snapshots ORDER BY date")]


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
        for table in _OWNERS_TABLES
    }


def test_the_history_page_has_a_chart_and_rows(demo: Flask) -> None:
    text, context = _page(demo, "/history")
    assert context["chart"] is not None
    assert context["history_begins"] is None  # a year is covered
    assert context["missing"] == 0
    assert context["income"].periods
    assert context["table"]
    assert "chart-plot" in text
    assert "No history yet" not in text


def test_every_demo_row_counts_everything(demo: Flask, config: Config) -> None:
    text, context = _page(demo, "/history?range=all")
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        scopes = {r[0] for r in conn.execute("SELECT scope FROM snapshots")}
    assert scopes == {"all"}
    assert context["holdings_only"] == []
    assert context["unsure"] is None
    assert "holdings only" not in text


def test_the_summary_has_the_small_chart(demo: Flask) -> None:
    text, context = _page(demo, "/")
    assert context["glance"].whole_year
    assert context["glance"].current
    assert "summary-chart" in text


def test_there_are_about_thirteen_months_of_days(
    seeded: sqlite3.Connection,
) -> None:
    days = [row.date for row in snapshots.days(seeded)]
    assert days[-1] == TODAY
    assert 390 <= len(days) <= 400
    assert days == [days[0] + dt.timedelta(days=n) for n in range(len(days))]


def test_the_last_row_is_what_the_summary_says(demo: Flask, config: Config) -> None:
    _, context = _page(demo, "/")
    [total] = [line.amount for line in context["together"] if line.label == "Total"]
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        stored = _rows(conn)
        # Working the day out afresh changes nothing.
        assert take_snapshot(conn, today()) == ()
        assert _rows(conn) == stored
        last = snapshots.days(conn)[-1]
    assert (last.date, last.value) == (today(), total)


def test_cost_steps_up_on_the_days_of_the_buys(seeded: sqlite3.Connection) -> None:
    cost = {row.date: row.cost for row in snapshots.days(seeded)}
    bought = {
        row.date
        for row in transactions.list_filtered(seeded, type="Buy", limit=1000)
        if row.date - dt.timedelta(days=1) in cost and row.date in cost
    }
    assert len(bought) >= 3
    for day in bought:
        assert cost[day] > cost[day - dt.timedelta(days=1)], day
    # And it moves on no more days than something happened.
    moved = {d for d in cost if d - dt.timedelta(days=1) in cost}
    moved = {d for d in moved if cost[d] != cost[d - dt.timedelta(days=1)]}
    happened = {r.date for r in transactions.list_filtered(seeded, limit=1000)}
    happened |= {e.date for e in cash_entries.page(seeded, -1, 0)}
    assert moved <= happened


def test_value_varies_gently(seeded: sqlite3.Connection) -> None:
    rows = snapshots.days(seeded)
    assert len({row.value - row.cost for row in rows}) > 300
    for before, after in zip(rows, rows[1:], strict=False):
        step = (after.value - after.cost) - (before.value - before.cost)
        assert abs(step) < before.value / 40, after.date


def test_two_fresh_seeds_give_the_same_rows(tmp_path: Path) -> None:
    found = []
    for name in ("a.db", "b.db"):
        with closing(_open(tmp_path / name)) as conn:
            seed(conn, today=TODAY)
            found.append(
                (
                    _rows(conn),
                    cash_entries.page(conn, -1, 0),
                    other_assets.funds(conn),
                    other_assets.balances(conn),
                )
            )
    assert found[0] == found[1]


def test_the_cash_ledger_follows_the_trades(seeded: sqlite3.Connection) -> None:
    entries = cash_entries.page(seeded, -1, 0)[::-1]
    assert 8 <= len(entries) <= 20
    assert all(total >= 0 for _, total in with_running(entries))
    assert all(entry.date <= TODAY for entry in entries)
    linked = [e for e in entries if e.transaction_id]
    assert {e.sub_flow for e in linked} >= {"Purchase of Asset", "Dividend Income"}
    for entry in linked:
        assert entry.transaction_id
        txn = transactions.get(seeded, entry.transaction_id)
        assert txn
        amount = txn.units * txn.price + (txn.fees if txn.type == "Buy" else -txn.fees)
        ratio = Decimal(1) if txn.market_code == "SGD" else Decimal("1.30")
        made = trade_entries(
            txn.type,
            amount,
            ratio,
            True,
            date=txn.date,
            asset=txn.instrument_name,
            transaction_id=entry.transaction_id,
        )
        assert replace(entry, id=None) in made


def test_every_demo_sale_and_dividend_has_a_rate_of_its_day(demo: Flask) -> None:
    for path in ("/yearly", "/history?range=all", "/"):
        text, context = _page(demo, path)
        assert "no exchange rate on file" not in text
        assert "latest rate used" not in text
    _, context = _page(demo, "/yearly")
    assert context["report"].at_latest == 0


def test_the_demos_rates_vary_and_its_feed_has_them(
    seeded: sqlite3.Connection,
) -> None:
    for pair in ("USD-SGD", "GBP-SGD"):
        found = prices.rates(seeded, pair)
        assert len({rate for _, rate in found}) > 20
        assert found[0][0] < dt.date(2022, 1, 1)
        assert max(b[0] - a[0] for a, b in pairwise(found)) <= dt.timedelta(days=7)
        symbol = fx_symbol(pair)
        closes = FakeFeed({}, closes=demo_closes(TODAY)).closes(
            symbol, "SGD", found[0][0], TODAY
        )
        assert [(c.date, c.price) for c in closes] == found[:-1]


def test_a_demo_row_counts_its_dividends_at_their_days_rates(
    seeded: sqlite3.Connection,
) -> None:
    day = TODAY - dt.timedelta(days=1)
    book = rate_book(seeded, ["USD", "GBP"])
    currencies = {"SGD": "SGD", "USD": "USD", "GBP": "GBP"}
    total = Decimal(0)
    for paid in transactions.dividends(seeded):
        if paid.date <= day:
            rate = book.on(currencies[paid.currency], paid.date)
            assert rate
            total += paid.amount * rate.rate
    [row] = seeded.execute(
        "SELECT dividends_collected FROM snapshots WHERE date = ?", (day.isoformat(),)
    )
    assert Decimal(row[0]) == cents(total)


def test_there_are_holdings_outside_the_market(seeded: sqlite3.Connection) -> None:
    assert len(other_assets.funds(seeded)) == 2
    [balance] = other_assets.balances(seeded)
    assert balance.account == "SRS"
    dated = [fund.as_of for fund in other_assets.funds(seeded)] + [balance.as_of]
    for as_of in dated:
        assert dt.timedelta(0) <= TODAY - as_of <= dt.timedelta(days=90)


def test_dividends_keep_coming_in_later_years(tmp_path: Path) -> None:
    later = dt.date(2030, 6, 30)
    with closing(_open(tmp_path / "later.db")) as conn:
        seed(conn, today=later)
        paid = [d.date for d in transactions.dividends(conn)]
        assert {2029, 2030} <= {day.year for day in paid}
        assert max(paid) <= later


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO cash_entries (date, flow, sub_flow, amount) "
        "VALUES ('2024-01-02', 'Inflow', 'Money Injection', '5')",
        "INSERT INTO manual_holdings (name, cost, current_value, as_of_date) "
        "VALUES ('Mine', '1', '1', '2024-01-02')",
        "INSERT INTO retirement_balances (account, amount, as_of_date) "
        "VALUES ('SRS', '1', '2024-01-02')",
        "INSERT INTO snapshots VALUES "
        "('2024-01-02', '1', '1', '0', '0', '0', '0', '0', 'all')",
    ],
)
def test_a_database_with_anything_in_it_is_left_alone(
    tmp_path: Path, statement: str
) -> None:
    """The demo must never be written among someone's own figures."""
    with closing(_open(tmp_path / "real.db")) as conn:
        conn.execute(statement)
        conn.commit()
        before = _counts(conn)
        seed(conn, today=TODAY)
        assert _counts(conn) == before
        assert sum(before.values()) == 1


def test_a_start_without_demo_writes_none_of_it(config: Config) -> None:
    create_app(config)
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        assert set(_counts(conn).values()) == {0}
