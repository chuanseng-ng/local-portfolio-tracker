"""The history: one row of totals for each day. The caller commits."""

from __future__ import annotations

import datetime as dt
import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from domain.history import Day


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
    """Record the day's totals, replacing any already there; no skip is then
    outstanding. They count holdings, other holdings and cash."""
    conn.execute("DELETE FROM snapshot_skips")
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
        "realised, dividends_collected, expected_annual_dividends, scope) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'all')",
        (day.isoformat(), *map(str, amounts)),
    )


@dataclass(frozen=True)
class Skip:
    day: dt.date
    currencies: tuple[str, ...]  # those there was no exchange rate for


def record_skip(
    conn: sqlite3.Connection, day: dt.date, currencies: tuple[str, ...]
) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO snapshot_skips (date, currencies) VALUES (?, ?)",
        (day.isoformat(), ",".join(currencies)),
    )


def latest_skip(conn: sqlite3.Connection) -> Skip | None:
    """The newest day skipped since a row was last written."""
    row = conn.execute(
        "SELECT date, currencies FROM snapshot_skips ORDER BY date DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    return Skip(dt.date.fromisoformat(row["date"]), tuple(row["currencies"].split(",")))


def skips(conn: sqlite3.Connection) -> list[Skip]:
    """Every day skipped since a row was last written, oldest first."""
    rows = conn.execute("SELECT date, currencies FROM snapshot_skips ORDER BY date")
    return [
        Skip(dt.date.fromisoformat(r["date"]), tuple(r["currencies"].split(",")))
        for r in rows
    ]


def days(conn: sqlite3.Connection) -> list[Day]:
    """Every row of history, oldest first."""
    return _days(
        conn.execute("SELECT date, cost, value, scope FROM snapshots ORDER BY date")
    )


def recent(conn: sqlite3.Connection) -> list[Day]:
    """The rows of the thirteen months to the latest one that counts
    everything (or else the latest), and any after it, oldest first. A year is
    wanted; the month over is because SQLite counts one back from 29 Feb to
    1 Mar, where the chart's year begins on 28 Feb."""
    return _days(
        conn.execute(
            "SELECT date, cost, value, scope FROM snapshots WHERE date >= "
            "(SELECT date(COALESCE("
            "MAX(CASE WHEN scope IS NOT 'holdings' THEN date END), MAX(date)"
            "), '-13 months') FROM snapshots) ORDER BY date"
        )
    )


def _days(rows: sqlite3.Cursor) -> list[Day]:
    return [
        Day(
            dt.date.fromisoformat(r["date"]),
            Decimal(r["cost"]),
            Decimal(r["value"]),
            r["scope"] != "holdings",
        )
        for r in rows
    ]


def exists(conn: sqlite3.Connection, day: dt.date) -> bool:
    row = conn.execute(
        "SELECT 1 FROM snapshots WHERE date = ?", (day.isoformat(),)
    ).fetchone()
    return row is not None
