"""Database connection, migrations and schema."""

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import closing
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
    "undo_entries",
    "form_submissions",
    "feed_runs",
    "snapshot_skips",
    "import_runs",
    "import_sheet_figures",
    "fx_history_asked",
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


def test_connect_waits_for_another_process_starting_up(tmp_path: Path) -> None:
    """SQLite refuses the switch to WAL outright while another connection writes."""
    path = tmp_path / "portfolio.db"
    other = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")
    other.execute("CREATE TABLE t (x)")
    finish = threading.Timer(0.3, lambda: other.execute("COMMIT"))
    finish.start()
    try:
        with closing(db.connect(path)) as conn:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        finish.join()
        other.close()


def test_migrate_creates_all_tables(conn: sqlite3.Connection) -> None:
    assert db.migrate(conn) == len(list(db.MIGRATIONS_DIR.glob("*.sql")))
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


def test_a_concurrent_start_does_not_apply_a_migration_twice(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    other = db.connect(tmp_path / "portfolio.db")
    ran: list[int] = []

    def overtake(statement: str) -> None:
        # Another process migrates just before this one takes the write lock.
        if statement.startswith("BEGIN IMMEDIATE") and not ran:
            ran.append(db.migrate(other))

    conn.set_trace_callback(overtake)
    assert db.migrate(conn) == 0
    assert ran == [len(list(db.MIGRATIONS_DIR.glob("*.sql")))]
    other.close()


def second_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sql: str) -> None:
    """Point the runner at a copy of the real schema followed by ``sql``."""
    directory = tmp_path / "migrations"
    directory.mkdir()
    real = db.MIGRATIONS_DIR / "0001_initial.sql"
    (directory / real.name).write_text(real.read_text("utf-8"), "utf-8")
    (directory / "0002_change.sql").write_text(sql, "utf-8")
    monkeypatch.setattr(db, "MIGRATIONS_DIR", directory)


def add_transaction_with_cash_entry(conn: sqlite3.Connection) -> None:
    add_instrument(conn)
    conn.execute(
        "INSERT INTO transactions (id, date, type, instrument_id, units, price) "
        "VALUES (1, '2024-01-02', 'Buy', 1, '1', '1')"
    )
    conn.execute(
        "INSERT INTO cash_entries (date, flow, sub_flow, amount, transaction_id) "
        "VALUES ('2024-01-02', 'Outflow', 'Purchase of Asset', '1', 1)"
    )
    conn.commit()


def test_table_rebuild_migration_keeps_linked_rows(
    migrated: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_transaction_with_cash_entry(migrated)
    second_migration(
        tmp_path,
        monkeypatch,
        "-- Rebuild a table; it has rows linked to it.\n"
        "CREATE TABLE rebuilt AS SELECT * FROM transactions;\n"
        "DROP TABLE transactions;\n"
        "CREATE TABLE transactions (id INTEGER PRIMARY KEY, date TEXT, type TEXT,\n"
        "    instrument_id INTEGER, units TEXT, price TEXT, fees TEXT,\n"
        "    split_ratio TEXT, split_new TEXT, split_old TEXT, remarks TEXT,\n"
        "    created_at TEXT, closing TEXT);\n"
        "INSERT INTO transactions SELECT * FROM rebuilt; DROP TABLE rebuilt;\n",
    )

    assert db.migrate(migrated) == 1

    rows = migrated.execute("SELECT transaction_id FROM cash_entries").fetchall()
    assert [row[0] for row in rows] == [1]
    assert migrated.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_migration_that_breaks_a_foreign_key_is_rolled_back(
    migrated: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_transaction_with_cash_entry(migrated)
    second_migration(tmp_path, monkeypatch, "DELETE FROM transactions;\n")

    with pytest.raises(sqlite3.IntegrityError, match="foreign key"):
        db.migrate(migrated)

    assert migrated.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1
    names = migrated.execute("SELECT name FROM schema_migrations").fetchall()
    assert [row[0] for row in names] == [
        "0001_initial.sql",
        "0002_price_feed.sql",
        "0003_ticker_currency.sql",
        "0004_snapshot_skips.sql",
        "0005_import.sql",
        "0006_import_adjustments.sql",
        "0007_cash_links.sql",
        "0008_other_assets.sql",
        "0010_expiry.sql",
        "0011_dividend_feed.sql",
        "0012_unlisted.sql",
        "0013_dotted_tickers.sql",
        "0014_snapshot_scope.sql",
        "0015_rate_history.sql",
        "0016_manage_markets.sql",
    ]
    assert migrated.execute("PRAGMA foreign_keys").fetchone()[0] == 1


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO transactions (date, type, instrument_id, units, price) "
        "VALUES (?, 'Buy', 1, '1', '1')",
        "INSERT INTO prices (instrument_id, date, price, source) "
        "VALUES (1, ?, '1', 'feed')",
        "INSERT INTO fx_rates (pair, date, rate) VALUES ('USD-SGD', ?, '1')",
        "INSERT INTO cash_entries (date, flow, sub_flow, amount) "
        "VALUES (?, 'Inflow', 'x', '1')",
        "INSERT INTO manual_holdings (name, cost, current_value, as_of_date) "
        "VALUES ('x', '1', '1', ?)",
        "INSERT INTO retirement_balances (account, amount, as_of_date) "
        "VALUES ('x', '1', ?)",
        "INSERT INTO snapshots (date, cost, value, cash, unrealised, realised, "
        "dividends_collected, expected_annual_dividends) "
        "VALUES (?, '1', '1', '1', '1', '1', '1', '1')",
    ],
)
def test_dates_must_be_year_month_day(
    migrated: sqlite3.Connection, statement: str
) -> None:
    add_instrument(migrated)
    for bad in ("2024-1-2", "02/01/2024", "2024-01-02T00:00", ""):
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            migrated.execute(statement, (bad,))
    migrated.execute(statement, ("2024-01-02",))


def test_split_needs_a_ratio(migrated: sqlite3.Connection) -> None:
    add_instrument(migrated)
    insert = (
        "INSERT INTO transactions "
        "(date, type, instrument_id, units, price, split_ratio, split_new, split_old) "
        "VALUES ('2024-01-02', 'Split', 1, '0', '0', ?, ?, ?)"
    )
    for missing in ((None, "4", "1"), ("4", None, "1"), ("4", "4", None)):
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            migrated.execute(insert, missing)
    migrated.execute(insert, ("4", "4", "1"))


def test_instrument_name_ignores_case_within_a_market(
    migrated: sqlite3.Connection,
) -> None:
    add_instrument(migrated)
    insert = (
        "INSERT INTO instruments (name, market_code, category) "
        "VALUES ('ORCHID bank', ?, 'Growth')"
    )
    migrated.execute(insert, ("USD",))
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        migrated.execute(insert, ("SGD",))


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
