"""The way back from the latest change. Writes are left for the caller to commit."""

from __future__ import annotations

import sqlite3


def keep(conn: sqlite3.Connection, token: str, payload: str) -> None:
    """Store this entry in place of any before it."""
    conn.execute("DELETE FROM undo_entries")
    conn.execute(
        "INSERT INTO undo_entries (token, payload) VALUES (?, ?)", (token, payload)
    )


def latest(conn: sqlite3.Connection) -> tuple[str, str] | None:
    """The token and payload that are kept, if any."""
    row = conn.execute("SELECT token, payload FROM undo_entries").fetchone()
    return (row["token"], row["payload"]) if row else None


def take(conn: sqlite3.Connection, token: str) -> str | None:
    """Remove the entry of this token and return its payload, once only."""
    row = conn.execute(
        "SELECT payload FROM undo_entries WHERE token = ?", (token,)
    ).fetchone()
    removed = conn.execute("DELETE FROM undo_entries WHERE token = ?", (token,))
    if row is None or removed.rowcount != 1:
        return None
    payload: str = row["payload"]
    return payload
