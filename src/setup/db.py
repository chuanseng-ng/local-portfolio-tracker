"""SQLite connection handling and the schema migration runner.

Money, units and prices are stored as TEXT and read back with ``Decimal``.

To change the schema, add the next ``NNNN_name.sql`` file under
``setup/migrations/``. Never edit a file that has already been released.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Collection, Iterator
from pathlib import Path

from flask import current_app, g

DB_FILENAME = "portfolio.db"
# How long to wait for another connection to finish writing.
BUSY_TIMEOUT_S = 30
MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def connect(path: Path) -> sqlite3.Connection:
    """Open the database at ``path``, creating the file if needed."""
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_S)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _use_wal(conn)
    return conn


def _use_wal(conn: sqlite3.Connection) -> None:
    """Switch to write-ahead logging, waiting out anyone else who is writing.

    The busy timeout alone does not cover this: while another connection is
    writing, SQLite refuses to change the journal mode without waiting, which
    two processes starting together would run into.
    """
    give_up = time.monotonic_ns() + BUSY_TIMEOUT_S * 1_000_000_000
    while True:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                raise
            if time.monotonic_ns() > give_up:
                raise
        time.sleep(0.02)


def _statements(script: str) -> Iterator[str]:
    """Cut a script into statements.

    Needed because executescript() commits the open transaction first.
    """
    start = 0
    for end, char in enumerate(script, 1):
        if char == ";" and sqlite3.complete_statement(script[start:end]):
            yield script[start:end]
            start = end
    if script[start:].strip():
        yield script[start:]


def _apply(conn: sqlite3.Connection, path: Path) -> bool:
    """Run one migration unless it is recorded already; True if it ran."""
    # The write lock comes before the check, so that two processes starting
    # together cannot both decide to run the same file.
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute(
            "SELECT 1 FROM schema_migrations WHERE name = ?", (path.name,)
        ).fetchone():
            conn.rollback()
            return False
        for statement in _statements(path.read_text("utf-8")):
            conn.execute(statement)
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise sqlite3.IntegrityError(f"{path.name} breaks a foreign key")
        conn.execute("INSERT INTO schema_migrations (name) VALUES (?)", (path.name,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return True


def _migration_paths() -> list[Path]:
    return sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))


def migration_names() -> list[str]:
    """Every migration this app has, in order."""
    return [path.name for path in _migration_paths()]


def migrate(conn: sqlite3.Connection, only: Collection[str] | None = None) -> int:
    """Apply the migrations not yet recorded, in order; return how many ran.

    With ``only``, just those of them that it names: the schema of an export.

    Each file runs in its own transaction together with its record, so a
    failing file leaves no trace. A file must not BEGIN or COMMIT itself.

    Foreign keys are not enforced while a file runs, so that rebuilding a table
    does not cascade into the rows linked to it; they are checked before the
    commit instead.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "name TEXT PRIMARY KEY, "
        "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    enforced = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    # Has no effect inside a transaction, so it is set before any begins.
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        return sum(
            _apply(conn, path)
            for path in _migration_paths()
            if only is None or path.name in only
        )
    finally:
        conn.execute(f"PRAGMA foreign_keys = {'ON' if enforced else 'OFF'}")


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
