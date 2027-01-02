"""The app's own notes about this database. Writes are left to the caller."""

from __future__ import annotations

import secrets
import sqlite3

# A mark that changes whenever the owner's data is replaced.
GENERATION = "data_generation"
# The day History cannot vouch for, as the export that was restored said it:
# empty for none. Absent where nothing was restored.
UNSURE_DAY = "restored_unsure_day"


def get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return str(row[0]) if row else None


def put(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def forget(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM settings WHERE key = ?", (key,))


def generation(conn: sqlite3.Connection) -> str:
    """Empty until the data is first replaced."""
    return get(conn, GENERATION) or ""


def new_generation(conn: sqlite3.Connection) -> None:
    # At random, so that no database ever has another's.
    put(conn, GENERATION, secrets.token_hex(8))
