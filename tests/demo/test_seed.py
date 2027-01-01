import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from tests.conftest import today as app_today

from demo.seed import seed
from domain.ledger import Valuation, compute_position, value
from main import create_app
from repository import instruments, markets, prices, transactions
from setup.config import Config
from setup.db import connect, migrate

TODAY = date(2027, 1, 1)


def _open(path: Path) -> sqlite3.Connection:
    conn = connect(path)
    migrate(conn)
    return conn


@pytest.fixture
def seeded(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    with closing(_open(tmp_path / "demo.db")) as conn:
        seed(conn, today=TODAY)
        yield conn


def _all_instruments(conn: sqlite3.Connection) -> list[instruments.Instrument]:
    return [
        instrument
        for market in markets.list_markets(conn)
        for instrument in instruments.list_by_market(
            conn, market.code, include_archived=True
        )
    ]


def _valuations(conn: sqlite3.Connection) -> dict[str, Valuation]:
    result = {}
    for instrument in _all_instruments(conn):
        feed = prices.latest_feed_price(conn, instrument.id)
        result[instrument.name] = value(
            compute_position(transactions.list_for_instrument(conn, instrument.id)),
            instrument.manual_price,
            feed[0] if feed else None,
            instrument.annual_dividend_per_unit,
        )
    return result


def test_seed_makes_a_valid_ledger(seeded: sqlite3.Connection) -> None:
    listed = _all_instruments(seeded)
    assert Counter(i.market_code for i in listed) == {"SGD": 6, "USD": 6, "GBP": 4}
    for instrument in listed:
        history = transactions.list_for_instrument(seeded, instrument.id)
        compute_position(history)  # never raises
    rows = transactions.list_filtered(seeded, limit=1000)
    assert 105 <= len(rows) <= 135
    kinds = Counter(row.type for row in rows)
    assert set(kinds) == {"Buy", "Sell", "Div", "Split"}
    assert kinds["Split"] == 1
    assert min(row.date for row in rows).year == 2022
    assert max(row.date for row in rows).year == 2026


def test_seed_dividends_are_paid_on_the_units_held(
    seeded: sqlite3.Connection,
) -> None:
    for instrument in _all_instruments(seeded):
        history = transactions.list_for_instrument(seeded, instrument.id)
        for index, txn in enumerate(history):
            if txn.type == "Div":
                assert txn.units == compute_position(history[:index]).units


def test_seed_holdings_look_believable(seeded: sqlite3.Connection) -> None:
    valuations = _valuations(seeded).values()
    held = [v for v in valuations if v.position.units]
    assert len(held) == 14  # two positions are fully closed
    priced = [v for v in held if v.market_value is not None]
    assert len(priced) == len(held) - 1  # one has no price at all
    for v in priced:
        assert v.market_value is not None
        assert Decimal(300) <= v.market_value <= Decimal(50_000)
    assert any(v.unrealised and v.unrealised > 0 for v in priced)
    assert any(v.unrealised and v.unrealised < 0 for v in priced)
    closed = [v for v in valuations if not v.position.units]
    assert any(v.position.realised > 0 for v in closed)
    assert any(v.position.realised < 0 for v in closed)


def test_seed_prices_and_rates(seeded: sqlite3.Connection) -> None:
    ages = []
    manual_only = 0
    for instrument in _all_instruments(seeded):
        feed = prices.latest_feed_price(seeded, instrument.id)
        if instrument.manual_price is not None:
            assert feed is None
            manual_only += 1
        elif feed:
            ages.append((TODAY - feed[1]).days)
    assert manual_only == 1
    assert len(ages) == 14
    assert sorted(ages)[-1] == 10
    assert all(0 <= age <= 2 for age in sorted(ages)[:-1])
    assert prices.latest_rate(seeded, "USD-SGD") == (Decimal("1.30"), TODAY)
    assert prices.latest_rate(seeded, "GBP-SGD") == (Decimal("1.30"), TODAY)


def _dump(conn: sqlite3.Connection) -> list[str]:
    return [line for line in conn.iterdump() if "CURRENT_TIMESTAMP" not in line]


def test_seed_is_deterministic(tmp_path: Path) -> None:
    dumps = []
    for name in ("a.db", "b.db"):
        with closing(_open(tmp_path / name)) as conn:
            seed(conn, today=TODAY)
            conn.execute("UPDATE transactions SET created_at = ''")
            conn.execute("UPDATE schema_migrations SET applied_at = ''")
            dumps.append(_dump(conn))
    assert dumps[0] == dumps[1]


def test_seed_defaults_to_the_current_date(tmp_path: Path) -> None:
    with closing(_open(tmp_path / "now.db")) as conn:
        before = app_today()
        seed(conn)
        newest = max(
            found[1]
            for i in _all_instruments(conn)
            if (found := prices.latest_feed_price(conn, i.id))
        )
    assert before - timedelta(days=2) <= newest <= app_today()


def test_seed_is_skipped_when_instruments_exist(tmp_path: Path) -> None:
    with closing(_open(tmp_path / "real.db")) as conn:
        instruments.create(
            conn, name="Already Here", market_code="SGD", category="Growth"
        )
        conn.commit()
        seed(conn, today=TODAY)
        assert [i.name for i in _all_instruments(conn)] == ["Already Here"]
        assert transactions.list_filtered(conn) == []


def test_seed_waits_for_someone_else_who_is_filling_the_database(
    tmp_path: Path,
) -> None:
    """Two processes starting together must not both fill it."""
    path = tmp_path / "shared.db"
    opened, locked, asked = threading.Event(), threading.Event(), threading.Event()
    failures: list[BaseException] = []

    def second() -> None:
        try:
            # Opened first: starting up takes the write lock too.
            with closing(_open(path)) as conn:
                opened.set()
                assert locked.wait(10)
                conn.set_trace_callback(lambda _statement: asked.set())
                seed(conn, today=TODAY)
        except BaseException as error:
            failures.append(error)

    with closing(_open(path)) as first:
        thread = threading.Thread(target=second)
        thread.start()
        assert opened.wait(10)
        first.execute("BEGIN IMMEDIATE")
        instruments.create(
            first, name="Already Here", market_code="SGD", category="Growth"
        )
        locked.set()
        assert asked.wait(10)
        time.sleep(0.3)  # time to read the still empty table, if it is going to
        first.commit()
        thread.join(30)
        assert failures == []
        assert [i.name for i in _all_instruments(first)] == ["Already Here"]


@pytest.mark.parametrize(("demo", "expected"), [(True, 16), (False, 0)])
def test_app_seeds_only_in_demo_mode(config: Config, demo: bool, expected: int) -> None:
    demo_config = replace(config, demo=demo)
    create_app(demo_config)
    create_app(demo_config)  # a restart must not add a second copy
    with closing(connect(config.data_dir / "portfolio.db")) as conn:
        assert len(_all_instruments(conn)) == expected
