"""0016: markets get a name of their own and can be hidden."""

import sqlite3
from collections.abc import Iterator

import pytest

from setup.db import migrate, migration_names

NEW = "0016_manage_markets.sql"


@pytest.fixture
def old() -> Iterator[sqlite3.Connection]:
    """A database at 0015, holding something in a market."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn, only=[name for name in migration_names() if name < NEW])
    conn.execute(
        "INSERT INTO instruments (name, market_code, category) "
        "VALUES ('Orchid Bank', 'GBP', 'Growth')"
    )
    conn.execute(
        "INSERT INTO transactions (date, type, instrument_id, units, price) "
        "VALUES ('2024-01-02', 'Buy', 1, '100', '10')"
    )
    conn.commit()
    yield conn
    conn.close()


def test_the_seeded_markets_get_the_names_they_showed(old: sqlite3.Connection) -> None:
    migrate(old)

    rows = old.execute(
        "SELECT code, currency, symbol, sort_order, label, hidden FROM markets "
        "ORDER BY sort_order"
    )
    assert [tuple(row) for row in rows] == [
        ("SGD", "SGD", "S$", 1, "SGD", 0),
        ("USD", "USD", "US$", 2, "USD", 0),
        ("GBP", "USD", "US$", 3, "UK", 0),
        ("TWD", "TWD", "NT$", 4, "TWD", 0),
    ]


def test_what_was_recorded_is_untouched(old: sqlite3.Connection) -> None:
    before = [tuple(row) for row in old.execute("SELECT * FROM transactions")]

    migrate(old)

    assert [tuple(row) for row in old.execute("SELECT * FROM transactions")] == before
    found = old.execute("SELECT name, market_code FROM instruments").fetchone()
    assert tuple(found) == ("Orchid Bank", "GBP")
    assert old.execute("PRAGMA foreign_key_check").fetchall() == []


def test_two_markets_cannot_share_a_name(old: sqlite3.Connection) -> None:
    migrate(old)

    with pytest.raises(sqlite3.IntegrityError):
        old.execute(
            "INSERT INTO markets (code, currency, symbol, sort_order, label) "
            "VALUES ('X', 'HKD', 'HK$', 9, 'uk')"
        )
