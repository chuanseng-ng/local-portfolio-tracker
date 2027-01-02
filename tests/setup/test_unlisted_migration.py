"""Migration 0012 on a database that already holds instruments and funds."""

import shutil
import sqlite3
from pathlib import Path

import pytest

from setup import db

NEW = "0012_unlisted.sql"


def test_existing_rows_are_given_what_they_were(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = tmp_path / "migrations"
    before.mkdir()
    for path in db.MIGRATIONS_DIR.glob("*.sql"):
        if path.name != NEW:
            shutil.copy(path, before / path.name)
    conn = db.connect(tmp_path / "portfolio.db")
    with monkeypatch.context() as patched:
        patched.setattr(db, "MIGRATIONS_DIR", before)
        db.migrate(conn)
    for name, ticker in (
        ("Orchid Bank", "ORCB.DEMO"),
        ("Quiet Bond", None),
        ("Lantern Note", ""),
        ("Maple Share", "  "),
    ):
        conn.execute(
            "INSERT INTO instruments (name, market_code, category, ticker) "
            "VALUES (?, 'SGD', 'Growth', ?)",
            (name, ticker),
        )
    conn.execute(
        "INSERT INTO manual_holdings (name, cost, current_value, as_of_date) "
        "VALUES ('Harbour Fund', '100.00', '120.00', '2026-01-02')"
    )
    conn.commit()

    assert db.migrate(conn) == 1

    found = conn.execute("SELECT name, unlisted FROM instruments ORDER BY id")
    assert [tuple(row) for row in found] == [
        ("Orchid Bank", 0),
        ("Quiet Bond", 1),
        ("Lantern Note", 1),
        ("Maple Share", 1),
    ]
    fund = conn.execute("SELECT * FROM manual_holdings").fetchone()
    assert (fund["kind"], fund["cost"], fund["current_value"]) == (
        "fund",
        "100.00",
        "120.00",
    )
    conn.close()


def test_the_database_holds_both_columns_to_their_values(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "portfolio.db")
    db.migrate(conn)
    kinds = (
        "fund",
        "private_shares",
        "property",
        "fixed_deposit",
        "insurance",
        "crypto",
        "other",
    )
    insert = (
        "INSERT INTO manual_holdings (name, cost, current_value, as_of_date, kind) "
        "VALUES (?, '1', '1', '2026-01-02', ?)"
    )
    for kind in kinds:
        conn.execute(insert, (kind, kind))
    for wrong in ("shares", "Fund", "", None):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, ("wrong", wrong))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO instruments (name, market_code, category, unlisted) "
            "VALUES ('X', 'SGD', 'Growth', 2)"
        )
    conn.close()
