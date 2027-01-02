"""The dividend columns, added to a database that already has instruments."""

import shutil
from contextlib import closing
from pathlib import Path

import pytest

from repository import instruments
from setup import db

NEW = "0011_dividend_feed.sql"


def test_existing_instruments_keep_their_figure_without_a_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = tmp_path / "migrations"
    before.mkdir()
    for path in db.MIGRATIONS_DIR.glob("*.sql"):
        if path.name < NEW:
            shutil.copy(path, before)
    with closing(db.connect(tmp_path / "portfolio.db")) as conn:
        with monkeypatch.context() as patched:
            patched.setattr(db, "MIGRATIONS_DIR", before)
            db.migrate(conn)
        conn.execute(
            "INSERT INTO instruments (name, market_code, category, "
            "annual_dividend_per_unit) "
            "VALUES ('Heron Wharf', 'SGD', 'Dividend', '0.36')"
        )
        conn.commit()

        db.migrate(conn)

        found = instruments.find_by_name(conn, "SGD", "Heron Wharf")
        assert found
        assert str(found.annual_dividend_per_unit) == "0.36"
        assert found.dividend_date is None
        assert found.feed_dividend is None
