"""What the feed has done: its runs, and how each ticker last fared.

Writes are left for the caller to commit. Times are aware, and kept in UTC.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Literal

Kind = Literal["daily", "manual"]


def mark_fetched(
    conn: sqlite3.Connection,
    instrument_id: int,
    ticker: str,
    currency: str,
    *,
    differs: bool = False,
) -> bool:
    """Note a good answer for this ticker, in the currency accepted for it.

    ``differs`` says that is not the market's, so there is no price to store.
    False if the instrument no longer has the ticker.
    """
    cursor = conn.execute(
        "UPDATE instruments SET ticker_checked = 1, last_fetch_failed_on = NULL, "
        "ticker_currency = ?, currency_differs = ? WHERE id = ? AND ticker = ?",
        (currency, differs, instrument_id, ticker),
    )
    return cursor.rowcount == 1


def mark_failed(
    conn: sqlite3.Connection,
    instrument_id: int,
    ticker: str,
    day: dt.date,
    *,
    differs: bool | None = None,
) -> None:
    """``differs`` is None when there was no quote to compare."""
    conn.execute(
        "UPDATE instruments SET last_fetch_failed_on = ?, "
        "currency_differs = coalesce(?, currency_differs) "
        "WHERE id = ? AND ticker = ?",
        (day.isoformat(), differs, instrument_id, ticker),
    )


def start_run(conn: sqlite3.Connection, kind: Kind, at: dt.datetime) -> int:
    cursor = conn.execute(
        "INSERT INTO feed_runs (started_at, kind) VALUES (?, ?)",
        (at.isoformat(timespec="seconds"), kind),
    )
    assert cursor.lastrowid is not None  # noqa: S101 - always set by an INSERT
    return cursor.lastrowid


def finish_run(
    conn: sqlite3.Connection, run_id: int, at: dt.datetime, updated: int, failed: int
) -> None:
    conn.execute(
        "UPDATE feed_runs SET finished_at = ?, updated = ?, failed = ? WHERE id = ?",
        (at.isoformat(timespec="seconds"), updated, failed, run_id),
    )


def last_started(conn: sqlite3.Connection, kind: Kind) -> dt.datetime | None:
    """When the latest run of a kind began, finished or not."""
    row = conn.execute(
        "SELECT started_at FROM feed_runs WHERE kind = ? ORDER BY id DESC LIMIT 1",
        (kind,),
    ).fetchone()
    return dt.datetime.fromisoformat(row["started_at"]) if row else None


def last_finished(
    conn: sqlite3.Connection, kind: Kind | None = None
) -> dt.datetime | None:
    """When the latest run to finish did so, of one kind or of either."""
    row = conn.execute(
        "SELECT finished_at FROM feed_runs "
        "WHERE finished_at IS NOT NULL AND (? IS NULL OR kind = ?) "
        "ORDER BY id DESC LIMIT 1",
        (kind, kind),
    ).fetchone()
    return dt.datetime.fromisoformat(row["finished_at"]) if row else None


def last_updated(conn: sqlite3.Connection) -> dt.datetime | None:
    """When prices were last brought in: the latest run that got any."""
    row = conn.execute(
        "SELECT finished_at FROM feed_runs "
        "WHERE finished_at IS NOT NULL AND updated > 0 "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return dt.datetime.fromisoformat(row["finished_at"]) if row else None
