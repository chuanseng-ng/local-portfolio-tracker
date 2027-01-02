"""Markets are the owner's: an export carries them and a restore puts them back."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from tests.restore import filled, files

from repository import imports, markets
from restore import reader, service
from setup.db import connect

NEW = "0016_manage_markets.sql"
SEEDED = [
    ("SGD", "SGD", "S$", "SGD", False),
    ("USD", "USD", "US$", "USD", False),
    ("GBP", "USD", "US$", "UK", False),
    ("TWD", "TWD", "NT$", "TWD", False),
]


def listed(conn: sqlite3.Connection) -> list[tuple[str, str, str, str, bool]]:
    return [
        (m.code, m.currency, m.symbol, m.label, m.hidden)
        for m in markets.list_markets(conn)
    ]


def change_markets(conn: sqlite3.Connection) -> None:
    """One added with an instrument in it, one hidden, and another order."""
    code = markets.create(conn, currency="HKD", symbol="HK$", label="Hong Kong")
    conn.execute(
        "INSERT INTO instruments (name, market_code, category) "
        "VALUES ('Harbour Bank', ?, 'Growth')",
        (code,),
    )
    markets.set_hidden(conn, "TWD", True)
    markets.reorder(conn, [code, "SGD", "USD", "GBP", "TWD"])
    conn.commit()


@pytest.fixture
def source(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    path = tmp_path / "source.db"
    filled.make(path)
    with closing(connect(path)) as conn:
        change_markets(conn)
        yield conn


@pytest.fixture
def target(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A database with markets of its own, which the export's replace."""
    path = tmp_path / "target.db"
    filled.empty(path)
    with closing(connect(path)) as conn:
        markets.create(conn, currency="JPY", symbol="¥", label="Tokyo")
        markets.delete(conn, "TWD")
        conn.commit()
        yield conn


def restore(conn: sqlite3.Connection, data: bytes) -> dict[str, int]:
    with closing(service.prepare(reader.read(data))) as prepared:
        return service.restore(conn, prepared)


def test_a_round_trip_brings_the_markets_and_exports_the_same(
    source: sqlite3.Connection, target: sqlite3.Connection
) -> None:
    data = files.export(source)

    counts = restore(target, data)

    assert counts["markets"] == 5
    assert listed(target) == listed(source)
    assert files.members(files.export(target)) == files.members(data)


def test_the_export_lists_the_markets_for_a_person(
    source: sqlite3.Connection,
) -> None:
    text = files.members(files.export(source))["markets.csv"].decode("utf-8-sig")

    assert text.splitlines()[0] == "Market,Name,Currency,Currency symbol,Order,Hidden"
    assert ",Hong Kong,HKD,HK$,1,No" in text
    assert "TWD,TWD,TWD,NT$,5,Yes" in text


def before_markets(data: bytes) -> bytes:
    """The export as a version without 0016 would have made it."""

    def change(found: files.Document) -> None:
        found["migrations"] = [n for n in found["migrations"] if n < NEW]
        del found["tables"]["markets"]

    return files.changed(data, change)


def test_an_older_export_restores_with_the_seeded_markets(
    tmp_path: Path, target: sqlite3.Connection
) -> None:
    filled.make(tmp_path / "old.db")

    restore(target, before_markets(files.export_of(tmp_path / "old.db")))

    assert listed(target) == SEEDED


def test_deleting_everything_keeps_the_markets(source: sqlite3.Connection) -> None:
    before = listed(source)

    imports.delete_all(source)
    source.commit()

    assert listed(source) == before


@pytest.mark.parametrize(
    ("column", "row", "value"),
    [
        ("currency", 2, "HKD"),  # the base market's
        ("hidden", 2, 1),  # the base market
        ("hidden", 1, 2),
        ("currency", 1, "dollars"),
        ("label", 1, ""),
        ("label", 1, "A name that is far too long"),
        ("label", 1, "SGD"),
        ("symbol", 1, ""),
        ("symbol", 1, "9"),
        ("code", 1, "../up"),
    ],
)
def test_markets_the_app_could_not_have_made_are_refused(
    source: sqlite3.Connection,
    target: sqlite3.Connection,
    column: str,
    row: int,
    value: object,
) -> None:
    # Rows are in the order of their code: the added one, then GBP, SGD...
    rows = files.document(files.export(source))["tables"]["markets"]
    codes = [each[rows["columns"].index("code")] for each in rows["rows"]]
    base = codes.index("SGD") + 1
    before = listed(target)
    data = files.changed(
        files.export(source),
        lambda found: files.cell(
            found, "markets", base if row == 2 else row, column, value
        ),
    )

    with pytest.raises(reader.Refused):
        restore(target, data)

    assert listed(target) == before


def test_an_export_without_the_base_market_is_refused(
    source: sqlite3.Connection, target: sqlite3.Connection
) -> None:
    def change(found: files.Document) -> None:
        table = found["tables"]["markets"]
        at = table["columns"].index("code")
        table["rows"] = [r for r in table["rows"] if r[at] != "SGD"]

    with pytest.raises(reader.Refused):
        restore(target, files.changed(files.export(source), change))
