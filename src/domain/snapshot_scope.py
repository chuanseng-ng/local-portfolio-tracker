"""Which rows of history counted holdings only.

Once, cost and value were those of the listed holdings; other holdings and cash
came with migration 0008. A row does not say which kind it is, nor when it was
written, but its day, the times of the upgrade and of the import, and at times
its figures tell. Rows imported from the spreadsheet counted all three.
"""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from zoneinfo import ZoneInfo

from repository import settings

log = logging.getLogger(__name__)

# A database whose 0008 ran this soon after its 0001 was created with it.
_AT_ONCE = dt.timedelta(minutes=1)
# What reading a time that is missing or spoiled raises.
_UNREADABLE = (LookupError, TypeError, ValueError)


@dataclass(frozen=True)
class _Upgrade:
    at: dt.datetime
    last: dt.date  # the newest day whose row the old version may have written
    imported: dt.datetime | None  # the latest import


def _time(text: str, unsaid: dt.tzinfo) -> dt.datetime:
    """The instant a stored time says; one without an offset is ``unsaid``'s."""
    found = dt.datetime.fromisoformat(text)
    return found if found.tzinfo else found.replace(tzinfo=unsaid)


def _applied_at(conn: sqlite3.Connection, number: str) -> dt.datetime:
    row = conn.execute(
        "SELECT applied_at FROM schema_migrations WHERE name LIKE ?",
        (f"{number}_%",),
    ).fetchone()
    if row is None:
        raise LookupError(f"migration {number} is not recorded")
    # SQLite's CURRENT_TIMESTAMP is UTC and says no offset.
    return _time(row["applied_at"], dt.UTC)


def _upgrade(
    conn: sqlite3.Connection, zone: ZoneInfo, job_time: dt.time
) -> _Upgrade | None:
    """None for a database that never had rows of the old kind."""
    at = _applied_at(conn, "0008")
    if at - _applied_at(conn, "0001") < _AT_ONCE:
        return None
    local = at.astimezone(zone)
    # The upgrade day's row was the old version's if its job had run by then.
    last = local.date()
    if local.time() < job_time:
        last -= dt.timedelta(days=1)
    imports = conn.execute("SELECT imported_at FROM import_runs")
    # The app records an import in the owner's zone.
    imported = max((_time(r["imported_at"], zone) for r in imports), default=None)
    return _Upgrade(at, last, imported)


def _proven(
    conn: sqlite3.Connection, upgrade: _Upgrade, day: dt.date
) -> list[tuple[str]]:
    """The days to the import's whose rows the app wrote without the rest.

    A row of the import's day whose figures are all nothing, or whose cost is
    less than its cash, cannot have counted both. Before that day, a row of
    nothing after one that was not is no row of the spreadsheet's: what was
    collected and realised does not return to nothing.
    """
    found: list[tuple[str]] = []
    held = False
    rows = conn.execute(
        "SELECT date, cost, value, cash, unrealised, realised, "
        "dividends_collected, expected_annual_dividends FROM snapshots "
        "WHERE date <= ? ORDER BY date",
        (min(day, upgrade.last).isoformat(),),
    )
    for row in rows:
        when, *figures = row
        nothing = not any(Decimal(figure) for figure in figures)
        if when == day.isoformat():
            marked = nothing or Decimal(row["cost"]) < Decimal(row["cash"])
        else:
            marked = nothing and held
        if marked:
            found.append((when,))
        held = held or not nothing
    return found


def _mark_holdings_only(
    conn: sqlite3.Connection, zone: ZoneInfo, job_time: dt.time
) -> int:
    upgrade = _upgrade(conn, zone, job_time)
    if upgrade is None:
        return 0
    # Without either, the older rows and the newer mean the same.
    if not conn.execute(
        "SELECT EXISTS (SELECT 1 FROM cash_entries) "
        "OR EXISTS (SELECT 1 FROM manual_holdings)"
    ).fetchone()[0]:
        return 0
    day = upgrade.imported.astimezone(zone).date() if upgrade.imported else None
    proven = _proven(conn, upgrade, day) if day else []
    marked = conn.execute(
        "UPDATE snapshots SET scope = 'holdings' "
        "WHERE scope IS NULL AND date <= ? AND date > ?",
        (upgrade.last.isoformat(), day.isoformat() if day else ""),
    ).rowcount
    return (
        marked
        + conn.executemany(
            "UPDATE snapshots SET scope = 'holdings' WHERE scope IS NULL AND date = ?",
            proven,
        ).rowcount
    )


def _own_unsure_day(
    conn: sqlite3.Connection, zone: ZoneInfo, job_time: dt.time
) -> dt.date | None:
    upgrade = _upgrade(conn, zone, job_time)
    if upgrade is None or upgrade.imported is None or upgrade.imported >= upgrade.at:
        return None
    day = upgrade.imported.astimezone(zone).date()
    return day if day <= upgrade.last else None


def latest_import_day(conn: sqlite3.Connection) -> dt.date | None:
    """The day of the latest import, as its own time dates it: all that can be
    doubted where nothing says when the database was upgraded."""
    rows = conn.execute("SELECT imported_at FROM import_runs")
    try:
        times = [_time(row[0], dt.UTC) for row in rows]
    except _UNREADABLE:
        return None
    return max(times).date() if times else None


def unsure_day(
    conn: sqlite3.Connection, zone: ZoneInfo, job_time: dt.time
) -> dt.date | None:
    """The day of an import made before the upgrade, if its row is unmarked.

    The spreadsheet may have brought that row, or the app may have written it
    afterwards as it then did, and nothing stored tells which. After a restore
    the export says which day, as this database's upgrade is not the one meant.
    """
    said = settings.get(conn, settings.UNSURE_DAY)
    try:
        if said is None:
            day = _own_unsure_day(conn, zone, job_time)
        else:
            day = dt.date.fromisoformat(said) if said else None
    except _UNREADABLE:
        return None  # ``classify`` has said so in the log
    if day is None:
        return None
    unmarked = conn.execute(
        "SELECT 1 FROM snapshots WHERE date = ? AND scope = 'all'",
        (day.isoformat(),),
    ).fetchone()
    return day if unmarked else None


def classify(conn: sqlite3.Connection, zone: ZoneInfo, job_time: dt.time) -> int:
    """Give every row that has no scope one, and commit; return how many were
    found to count holdings only.

    Every row written from now on has one, so this does something only at the
    first start after the column was added. ``zone`` and ``job_time`` are the
    owner's, in which the rows were dated and written. Where a time it needs
    cannot be read, nothing is marked and the log says so.
    """
    unmarked = "SELECT 1 FROM snapshots WHERE scope IS NULL LIMIT 1"
    if conn.execute(unmarked).fetchone() is None:
        return 0
    # All or nothing, and the lock first, for two processes starting together.
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            marked = _mark_holdings_only(conn, zone, job_time)
        except _UNREADABLE as error:
            log.warning(
                "No history row is marked 'holdings only': the time of the "
                "upgrade or of the import could not be read (%s)",
                error,
            )
            marked = 0
        conn.execute("UPDATE snapshots SET scope = 'all' WHERE scope IS NULL")
    return marked
