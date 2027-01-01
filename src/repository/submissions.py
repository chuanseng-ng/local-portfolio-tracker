"""Forms already saved. Writes are left for the caller to commit."""

from __future__ import annotations

import sqlite3


def result_of(conn: sqlite3.Connection, id: str) -> str | None:
    """Where saving this form led, if it has been saved."""
    row = conn.execute(
        "SELECT result_url FROM form_submissions WHERE id = ?", (id,)
    ).fetchone()
    return row["result_url"] if row else None


def record(conn: sqlite3.Connection, id: str, result_url: str) -> None:
    """Note a saved form, and forget those of more than a day ago."""
    conn.execute(
        "DELETE FROM form_submissions WHERE created_at < datetime('now', '-1 day')"
    )
    conn.execute(
        "INSERT INTO form_submissions (id, result_url) VALUES (?, ?)", (id, result_url)
    )
