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

from domain.snapshot import take_snapshot
from main import create_app
from setup.config import Config
from setup.db import DB_FILENAME, connect


@pytest.fixture
def seeded(config: Config) -> Flask:
    app = create_app(replace(config, demo=True))
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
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
    assert {key: Decimal(value) for key, value in row.items() if key != "date"} == {
        "cost": total.cost,
        "value": total.value,
        "cash": Decimal(0),
        "unrealised": total.unrealised,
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


def test_an_empty_portfolio_is_a_row_of_noughts(app: Flask, config: Config) -> None:
    take(config, today())
    [row] = stored(config)
    assert {Decimal(value) for key, value in row.items() if key != "date"} == {
        Decimal(0)
    }
