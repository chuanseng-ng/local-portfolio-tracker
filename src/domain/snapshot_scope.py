"""Which rows of history counted holdings only.

Once, cost and value were those of the listed holdings; other holdings and cash
came with migration 0008. A row does not say which kind it is, but when it was
written does. Rows imported from the spreadsheet counted all three.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from zoneinfo import ZoneInfo

# A database whose 0008 ran this soon after its 0001 was created with it.
_AT_ONCE = dt.timedelta(minutes=1)


def _applied_at(conn: sqlite3.Connection, number: str) -> dt.datetime:
    row = conn.execute(
        "SELECT applied_at FROM schema_migrations WHERE name LIKE ?",
        (f"{number}_%",),
    ).fetchone()
    # SQLite's CURRENT_TIMESTAMP, which is UTC.
    return dt.datetime.fromisoformat(row["applied_at"]).replace(tzinfo=dt.UTC)


def _last_import_day(conn: sqlite3.Connection, zone: ZoneInfo) -> dt.date | None:
    found = [
        dt.datetime.fromisoformat(row["imported_at"])
        for row in conn.execute("SELECT imported_at FROM import_runs")
    ]
    return max(found).astimezone(zone).date() if found else None


def _mark_holdings_only(
    conn: sqlite3.Connection, zone: ZoneInfo, job_time: dt.time
) -> int:
    upgraded = _applied_at(conn, "0008")
    if upgraded - _applied_at(conn, "0001") < _AT_ONCE:
        return 0
    # Without either, the older rows and the newer mean the same.
    if not conn.execute(
        "SELECT EXISTS (SELECT 1 FROM cash_entries) "
        "OR EXISTS (SELECT 1 FROM manual_holdings)"
    ).fetchone()[0]:
        return 0
    local = upgraded.astimezone(zone)
    # The upgrade day's row was the old version's if its job had run by then.
    last = local.date()
    if local.time() < job_time:
        last -= dt.timedelta(days=1)
    imported = _last_import_day(conn, zone)
    return conn.execute(
        "UPDATE snapshots SET scope = 'holdings' "
        "WHERE scope IS NULL AND date <= ? AND date > ?",
        (last.isoformat(), imported.isoformat() if imported else ""),
    ).rowcount


def classify(conn: sqlite3.Connection, zone: ZoneInfo, job_time: dt.time) -> int:
    """Give every row that has no scope one, and commit; return how many were
    found to count holdings only.

    Every row written from now on has one, so this does something only at the
    first start after the column was added. ``zone`` and ``job_time`` are the
    owner's, in which the rows were dated and written.
    """
    unmarked = "SELECT 1 FROM snapshots WHERE scope IS NULL LIMIT 1"
    if conn.execute(unmarked).fetchone() is None:
        return 0
    # All or nothing, and the lock first, for two processes starting together.
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        marked = _mark_holdings_only(conn, zone, job_time)
        conn.execute("UPDATE snapshots SET scope = 'all' WHERE scope IS NULL")
    return marked
