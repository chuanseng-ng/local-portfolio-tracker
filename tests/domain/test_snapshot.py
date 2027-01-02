"""The day's row of history says what the summary says."""

import datetime as dt
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from flask import Flask, template_rendered
from tests.conftest import PASSWORD, USERNAME, today

from domain.cash import cents
from domain.snapshot import take_snapshot
from main import create_app
from repository import prices, snapshots
from setup.config import Config
from setup.db import DB_FILENAME, connect


@pytest.fixture
def seeded(config: Config) -> Flask:
    """The demo's listed holdings alone: each test adds what else it wants."""
    app = create_app(replace(config, demo=True))
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        conn.executescript(
            "DELETE FROM cash_entries; DELETE FROM manual_holdings;"
            "DELETE FROM retirement_balances; DELETE FROM snapshots;"
        )
    return app


def summary_total(app: Flask) -> Any:
    seen: list[dict[str, Any]] = []

    def keep(_sender: Flask, template: Any, context: dict[str, Any], **_: Any) -> None:
        seen.append(context)

    client = app.test_client()
    client.post("/login", data={"username": USERNAME, "password": PASSWORD})
    with template_rendered.connected_to(keep, app):
        assert client.get("/").status_code == 200
    return seen[-1]["total"]


def stored(config: Config) -> Iterator[dict[str, Any]]:
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        for row in conn.execute("SELECT * FROM snapshots ORDER BY date"):
            yield dict(row)


def take(config: Config, day: dt.date) -> None:
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        take_snapshot(conn, day)
        assert not conn.in_transaction


def test_it_holds_the_summarys_totals(seeded: Flask, config: Config) -> None:
    total = summary_total(seeded)
    assert total.value > 0
    take(config, today())
    [row] = stored(config)
    assert row["date"] == today().isoformat()
    assert row.pop("scope") == "all"
    assert {key: Decimal(value) for key, value in row.items() if key != "date"} == {
        # Cost and value are stored to cents, as the summary shows them.
        "cost": cents(total.cost),
        "value": cents(total.value),
        "cash": Decimal(0),
        "unrealised": cents(total.value) - cents(total.cost),
        "realised": total.realised,
        "dividends_collected": total.dividends,
        "expected_annual_dividends": total.expected_annual_dividends,
    }


def test_a_rerun_replaces_the_days_row(seeded: Flask, config: Config) -> None:
    take(config, today())
    [before] = stored(config)
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        conn.execute(
            "UPDATE instruments SET manual_price = '1000', manual_price_date = ?",
            (today().isoformat(),),
        )
        conn.commit()
    take(config, today())
    [after] = stored(config)
    assert after["value"] != before["value"]


def test_earlier_days_are_kept(seeded: Flask, config: Config) -> None:
    take(config, today() - dt.timedelta(days=1))
    take(config, today())
    assert len(list(stored(config))) == 2


def test_cash_is_the_ledgers_balance(app: Flask, config: Config) -> None:
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        for flow, amount in [("Inflow", "0.1"), ("Inflow", "0.2"), ("Outflow", "5")]:
            conn.execute(
                "INSERT INTO cash_entries (date, flow, sub_flow, amount) "
                "VALUES ('2024-01-02', ?, 'x', ?)",
                (flow, amount),
            )
        conn.commit()
    take(config, today())
    [row] = stored(config)
    assert Decimal(row["cash"]) == Decimal("-4.7")


def test_cost_value_and_unrealised_are_the_invested_figures(
    seeded: Flask, config: Config
) -> None:
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        conn.executescript(
            "INSERT INTO cash_entries (date, flow, sub_flow, amount) "
            "VALUES ('2024-01-02', 'Inflow', 'x', '250.25');"
            "INSERT INTO manual_holdings (name, cost, current_value, currency, "
            "as_of_date) VALUES ('Harbour Growth Fund', '500', '650', 'SGD', "
            "'2024-01-02'), ('Maple Note', '100', '200', 'USD', '2024-01-02'), "
            "('Lantern Income Plan', '1000', '900', 'SGD', '2024-01-02');"
            "INSERT INTO retirement_balances (account, amount, as_of_date) "
            "VALUES ('Ordinary', '9999', '2024-01-02');"
            "DELETE FROM fx_rates WHERE pair = 'TWD-SGD';"
            "DELETE FROM transactions WHERE instrument_id IN "
            "(SELECT id FROM instruments WHERE market_code = 'TWD');"
            "UPDATE fx_rates SET rate = '1.5' WHERE pair = 'USD-SGD';"
        )
    listed = summary_total(seeded)
    take(config, today())
    [row] = stored(config)
    # Listed, then 500 + 100 x 1.5 + 1000 of funds, then the cash; CPF is no
    # part of it.
    cost = cents(listed.cost) + Decimal(1650) + Decimal("250.25")
    value = cents(listed.value) + Decimal(1850) + Decimal("250.25")
    assert Decimal(row["cost"]) == cost
    assert Decimal(row["value"]) == value
    assert Decimal(row["cash"]) == Decimal("250.25")
    assert Decimal(row["unrealised"]) == value - cost
    assert Decimal(row["realised"]) == listed.realised


def test_a_fund_without_a_rate_skips_the_day(app: Flask, config: Config) -> None:
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        conn.executescript(
            "INSERT INTO manual_holdings (name, cost, current_value, currency, "
            "as_of_date) VALUES ('Harbour Growth Fund', '5', '6', 'SGD', "
            "'2024-01-02'), ('Maple Note', '1', '2', 'USD', '2024-01-02'), "
            "('Lantern Income Plan', '1', '2', 'TWD', '2024-01-02'), "
            "('Quill Note', '1', '2', 'USD', '2024-01-02');"
        )
        assert take_snapshot(conn, today()) == ("TWD", "USD")
        assert not conn.in_transaction
        assert not snapshots.exists(conn, today())
        skip = snapshots.latest_skip(conn)
        assert skip is not None
        assert (skip.day, skip.currencies) == (today(), ("TWD", "USD"))
        # Tried again once the rates are there.
        for pair in ("TWD-SGD", "USD-SGD"):
            prices.set_rate(conn, pair, today(), Decimal(2))
        assert take_snapshot(conn, today()) == ()
        assert snapshots.latest_skip(conn) is None
    [row] = stored(config)
    assert Decimal(row["value"]) == Decimal(18)  # 6 + 3 x (2 x 2)


def test_an_empty_portfolio_is_a_row_of_noughts(app: Flask, config: Config) -> None:
    take(config, today())
    [row] = stored(config)
    assert row.pop("scope") == "all"
    assert {Decimal(value) for key, value in row.items() if key != "date"} == {
        Decimal(0)
    }
