"""Migration 0013 on tickers imported before the importer corrected them.

Every name, ticker and figure here is invented.
"""

import datetime as dt
import itertools
import shutil
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from domain.refresh import refresh_prices
from feed.base import Quote
from feed.fake import FakeFeed
from importer import parser
from setup import clock, db

NEW = "0013_dotted_tickers.sql"
TODAY = dt.date(2027, 1, 2)


@pytest.fixture
def before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[sqlite3.Connection]:
    """A database with every migration but the new one."""
    directory = tmp_path / "migrations"
    directory.mkdir()
    for path in db.MIGRATIONS_DIR.glob("*.sql"):
        if path.name < NEW:
            shutil.copy(path, directory / path.name)
    conn = db.connect(tmp_path / "portfolio.db")
    with monkeypatch.context() as patched:
        patched.setattr(db, "MIGRATIONS_DIR", directory)
        db.migrate(conn)
    yield conn
    conn.close()


def add(conn: sqlite3.Connection, name: str, ticker: str | None) -> int:
    """An instrument as it stands after a check of its ticker that failed."""
    cursor = conn.execute(
        "INSERT INTO instruments (name, market_code, category, ticker, "
        "ticker_checked, last_fetch_failed_on, manual_price, manual_price_date) "
        "VALUES (?, 'SGD', 'Growth', ?, 1, '2027-01-01', '3.50', '2026-12-01')",
        (name, ticker),
    )
    conn.commit()
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def rows(conn: sqlite3.Connection, table: str) -> list[dict[str, object]]:
    found = conn.execute(f"SELECT * FROM {table} ORDER BY id")  # noqa: S608
    return [dict(row) for row in found]


def invented_tickers() -> list[str | None]:
    heads = [
        "",
        "A",
        "ABCD",
        "XY12",
        "123",
        "abcd",
        "Abcd",
        "AB CD",
        " ABCD",
        "AB.CD",
        "AB-CD",
        "AB=CD",
        "^ABC",
        "AB*",
        "AB?",
        "AB[C]",
        "AB'C",
        "ÄBCD",
        "ＡＢ",  # full-width letters
        "АВ",  # Cyrillic letters
        "AB\x00CD",
        "LSEX",
        "XLSE",
        "lse",
        *parser._EXCHANGES,
    ]
    colons = ["", ":", "::", ".", "：", " :", ": "]
    tails = [
        "",
        "L",
        "SI",
        "TWO",
        "LSEX",
        "ABCD",
        "l",
        "Si",
        "1",
        "S1",
        " L",
        "L ",
        "L\n",
        "L\x00",
        "L\x00X",
        "\x00",
        "É",
        "L:SI",
        "L.SI",
        "D05",
        "LSE",
    ]
    made = [
        head + colon + tail
        for head, colon, tail in itertools.product(heads, colons, tails)
    ]
    return [None, "   ", ":::", "A:B:L", "LSE:XXXX", "ABCD:L", *made]


def test_the_migration_does_what_the_importer_does(
    before: sqlite3.Connection,
) -> None:
    tickers = invented_tickers()
    for number, ticker in enumerate(tickers):
        add(before, f"Invented {number}", ticker)
    old = rows(before, "instruments")

    assert db.migrate(before) == 1

    new = rows(before, "instruments")
    wrong = [
        (ticker, row["ticker"])
        for ticker, row in zip(tickers, new, strict=True)
        if row["ticker"] != parser._dotted(ticker)
    ]
    assert wrong == []
    changed = 0
    for was, now in zip(old, new, strict=True):
        if was["ticker"] == now["ticker"]:
            assert now == was
        else:
            changed += 1
            assert now == was | {
                "ticker": now["ticker"],
                "ticker_checked": 0,
                "last_fetch_failed_on": None,
            }
    assert changed > 40  # the comparison above has cases on both sides of the rule


def test_running_it_again_changes_nothing(before: sqlite3.Connection) -> None:
    for number, ticker in enumerate(invented_tickers()):
        add(before, f"Invented {number}", ticker)
    db.migrate(before)
    once = rows(before, "instruments")
    written = before.total_changes

    before.execute((db.MIGRATIONS_DIR / NEW).read_text("utf-8"))

    assert before.total_changes == written
    assert rows(before, "instruments") == once


def test_the_instrument_keeps_what_it_holds_and_is_then_priced(
    before: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        clock, "utc_now", lambda: dt.datetime(2027, 1, 1, 16, 5, tzinfo=dt.UTC)
    )
    repaired = add(before, "Orchid Bank", "ORCB:SI")
    # Two accounts, say: one ticker on two instruments, which stay two.
    twin = add(before, "Orchid Bank again", "ORCB.SI")
    prefixed = add(before, "Lantern Works", "LSE:ABCD")
    for instrument_id in (repaired, twin):
        before.execute(
            "INSERT INTO transactions "
            "(date, type, instrument_id, units, price, remarks) "
            "VALUES ('2026-03-02', 'Buy', ?, '10', '3', 'a note')",
            (instrument_id,),
        )
    before.execute(
        "INSERT INTO prices (instrument_id, date, price, source) "
        "VALUES (?, '2026-12-01', '3.40', 'manual')",
        (repaired,),
    )
    before.commit()
    transactions = rows(before, "transactions")
    prices = [tuple(row) for row in before.execute("SELECT * FROM prices")]

    db.migrate(before)

    assert rows(before, "transactions") == transactions
    assert [tuple(row) for row in before.execute("SELECT * FROM prices")] == prices
    found = rows(before, "instruments")
    assert [(row["id"], row["ticker"], row["manual_price"]) for row in found] == [
        (repaired, "ORCB.SI", "3.50"),
        (twin, "ORCB.SI", "3.50"),
        (prefixed, "LSE:ABCD", "3.50"),
    ]

    quote = Quote("ORCB.SI", "Orchid Bank Ltd", "SGD", Decimal("4.20"), TODAY)
    result = refresh_prices(before, FakeFeed({"ORCB.SI": quote}), TODAY, "manual")

    assert (result.updated, result.failed) == (2, ("Lantern Works",))
    for instrument_id in (repaired, twin):
        fed = before.execute(
            "SELECT date, price FROM prices "
            "WHERE instrument_id = ? AND source = 'feed'",
            (instrument_id,),
        )
        assert [tuple(row) for row in fed] == [(TODAY.isoformat(), "4.20")]
