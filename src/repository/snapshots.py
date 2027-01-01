"""The history: one row of totals for each day. The caller commits."""

from __future__ import annotations

import datetime as dt
import sqlite3
from decimal import Decimal


def save(
    conn: sqlite3.Connection,
    day: dt.date,
    *,
    cost: Decimal,
    value: Decimal,
    cash: Decimal,
    unrealised: Decimal,
    realised: Decimal,
    dividends_collected: Decimal,
    expected_annual_dividends: Decimal,
) -> None:
    """Record the day's totals, replacing any already there."""
    amounts = (
        cost,
        value,
        cash,
        unrealised,
        realised,
        dividends_collected,
        expected_annual_dividends,
    )
    conn.execute(
        "INSERT OR REPLACE INTO snapshots (date, cost, value, cash, unrealised, "
        "realised, dividends_collected, expected_annual_dividends) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (day.isoformat(), *map(str, amounts)),
    )


def exists(conn: sqlite3.Connection, day: dt.date) -> bool:
    row = conn.execute(
        "SELECT 1 FROM snapshots WHERE date = ?", (day.isoformat(),)
    ).fetchone()
    return row is not None
