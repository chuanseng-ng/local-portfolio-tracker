"""Database connection, migrations and schema."""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from flask import Flask

from setup import db

TABLES = {
    "markets",
    "instruments",
    "transactions",
    "prices",
    "fx_rates",
    "cash_entries",
    "manual_holdings",
    "retirement_balances",
    "snapshots",
    "settings",
}


def table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    )
    return {row["name"] for row in rows}


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = db.connect(tmp_path / "portfolio.db")
    yield connection
    connection.close()


@pytest.fixture
def migrated(conn: sqlite3.Connection) -> sqlite3.Connection:
    db.migrate(conn)
    return conn


def add_instrument(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO instruments (id, name, market_code, category) "
        "VALUES (1, 'Orchid Bank', 'SGD', 'Dividend')"
    )


def test_connect_sets_pragmas(conn: sqlite3.Connection) -> None:
    assert conn.row_factory is sqlite3.Row
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_migrate_creates_all_tables(conn: sqlite3.Connection) -> None:
    assert db.migrate(conn) == 1
    assert table_names(conn) == TABLES | {"schema_migrations"}


def test_migrate_is_idempotent(migrated: sqlite3.Connection) -> None:
    assert db.migrate(migrated) == 0


def test_failed_migration_leaves_nothing_behind(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "0001_broken.sql").write_text(
        "CREATE TABLE half_done (id INTEGER);\nNOT VALID SQL;\n"
    )
    monkeypatch.setattr(db, "MIGRATIONS_DIR", directory)

    with pytest.raises(sqlite3.OperationalError):
        db.migrate(conn)

    assert table_names(conn) == {"schema_migrations"}
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 0


def test_markets_seeded(migrated: sqlite3.Connection) -> None:
    rows = migrated.execute(
        "SELECT code, currency, symbol FROM markets ORDER BY sort_order"
    ).fetchall()
    assert [tuple(row) for row in rows] == [
        ("SGD", "SGD", "S$"),
        ("USD", "USD", "US$"),
        ("GBP", "USD", "US$"),
        ("TWD", "TWD", "NT$"),
    ]


def test_foreign_keys_enforced(migrated: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        migrated.execute(
            "INSERT INTO transactions (date, type, instrument_id, units, price) "
            "VALUES ('2024-01-02', 'Buy', 999, '1', '1')"
        )


def test_type_check_rejects_unknown_type(migrated: sqlite3.Connection) -> None:
    add_instrument(migrated)
    with pytest.raises(sqlite3.IntegrityError):
        migrated.execute(
            "INSERT INTO transactions (date, type, instrument_id, units, price) "
            "VALUES ('2024-01-02', 'Gift', 1, '1', '1')"
        )


def test_instrument_name_is_unique_per_market(migrated: sqlite3.Connection) -> None:
    add_instrument(migrated)
    insert = (
        "INSERT INTO instruments (name, market_code, category) "
        "VALUES ('Orchid Bank', ?, 'Growth')"
    )
    migrated.execute(insert, ("USD",))
    with pytest.raises(sqlite3.IntegrityError):
        migrated.execute(insert, ("SGD",))


def test_app_migrates_at_start(app: Flask) -> None:
    config = app.extensions["portfolio_config"]
    connection = db.connect(config.data_dir / "portfolio.db")
    assert table_names(connection) >= TABLES
    connection.close()


def test_get_db_is_per_context_and_closed_after(app: Flask) -> None:
    with app.app_context():
        first = db.get_db()
        assert db.get_db() is first
    with pytest.raises(sqlite3.ProgrammingError):
        first.execute("SELECT 1")
