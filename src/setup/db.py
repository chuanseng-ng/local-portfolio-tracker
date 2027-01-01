"""SQLite connection handling and the schema migration runner.

Money, units and prices are stored as TEXT and read back with ``Decimal``.

To change the schema, add the next ``NNNN_name.sql`` file under
``setup/migrations/``. Never edit a file that has already been released.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from flask import current_app, g

DB_FILENAME = "portfolio.db"
MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def connect(path: Path) -> sqlite3.Connection:
    """Open the database at ``path``, creating the file if needed."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    """Apply the migrations not yet recorded, in order; return how many ran.

    Each file runs in its own transaction together with its record, so a
    failing file leaves no trace. A file must not BEGIN or COMMIT itself.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "name TEXT PRIMARY KEY, "
        "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    applied = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
    count = 0
    for path in sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql")):
        if path.name in applied:
            continue
        try:
            # executescript() does not open a transaction by itself.
            conn.executescript("BEGIN IMMEDIATE;\n" + path.read_text("utf-8"))
            conn.execute(
                "INSERT INTO schema_migrations (name) VALUES (?)", (path.name,)
            )
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
            raise
        count += 1
    return count


def database_path() -> Path:
    """Return the database file of the current app."""
    data_dir: Path = current_app.extensions["portfolio_config"].data_dir
    return data_dir / DB_FILENAME


def get_db() -> sqlite3.Connection:
    """Return this request's connection, opening it on first use."""
    if "db" not in g:
        g.db = connect(database_path())
    conn: sqlite3.Connection = g.db
    return conn


def close_db(_error: BaseException | None = None) -> None:
    conn: sqlite3.Connection | None = g.pop("db", None)
    if conn is not None:
        conn.close()
