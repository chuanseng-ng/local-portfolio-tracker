"""A small invented portfolio whose totals are easy to work out by hand."""

import secrets
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

import pytest
from flask import Flask
from tests.conftest import today

from domain.ledger import Txn
from repository import instruments, prices, transactions
from setup.db import DB_FILENAME, connect


def sent() -> dict[str, str]:
    """The one-time id a form is sent with, as a new page would give it."""
    return {"submission_id": secrets.token_urlsafe(16)}


@dataclass
class Portfolio:
    conn: sqlite3.Connection

    def instrument(
        self,
        name: str,
        market_code: str = "SGD",
        *,
        price: str | None = None,
        age_days: int = 0,
        manual: str | None = None,
        manual_age: int = 0,
        dividend: str | None = None,
    ) -> int:
        new_id = instruments.create(
            self.conn, name=name, market_code=market_code, category="Growth"
        )
        instruments.update_details(
            self.conn,
            new_id,
            category="Growth",
            sector=None,
            ticker=None,
            manual_price=None if manual is None else Decimal(manual),
            annual_dividend_per_unit=None if dividend is None else Decimal(dividend),
            today=today() - timedelta(days=manual_age),
        )
        if price is not None:
            day = today() - timedelta(days=age_days)
            prices.set_price(self.conn, new_id, day, Decimal(price), "feed")
        self.conn.commit()
        return new_id

    def txn(
        self,
        instrument_id: int,
        kind: Literal["Buy", "Sell", "Div", "Split"],
        units: str,
        price: str,
        day: str = "2024-01-02",
        ratio: str | None = None,
        fees: str = "0",
    ) -> None:
        txn = Txn(
            None,
            date.fromisoformat(day),
            kind,
            Decimal(units),
            Decimal(price),
            Decimal(fees),
            None if ratio is None else Decimal(ratio),
        )
        transactions.insert(self.conn, instrument_id, txn, None)
        self.conn.commit()

    def rate(self, pair: str, rate: str, age_days: int = 0) -> None:
        day = today() - timedelta(days=age_days)
        prices.set_rate(self.conn, pair, day, Decimal(rate))
        self.conn.commit()


@pytest.fixture
def portfolio(app: Flask) -> Iterator[Portfolio]:
    """Empty until a test adds to it."""
    data_dir = app.extensions["portfolio_config"].data_dir
    conn = connect(data_dir / DB_FILENAME)
    yield Portfolio(conn)
    conn.close()


@pytest.fixture
def two_markets(portfolio: Portfolio) -> Portfolio:
    """Cost S$ 1,260.00 and value S$ 1,525.00 in all; US$ 1 = S$ 1.30."""
    orchid = portfolio.instrument("Orchid Bank", price="12", dividend="0.4")
    portfolio.txn(orchid, "Buy", "100", "10")
    portfolio.txn(orchid, "Div", "100", "0.5", day="2024-06-01")
    cobalt = portfolio.instrument("Cobalt Cloud", "USD", price="25")
    portfolio.txn(cobalt, "Buy", "10", "20")
    portfolio.rate("USD-SGD", "1.30")
    return portfolio
