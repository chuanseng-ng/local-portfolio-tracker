import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from domain.ledger import Txn, compute_position
from repository import instruments, transactions
from setup.db import connect


def txn(
    day: str,
    kind: str = "Buy",
    units: str = "10",
    price: str = "1.50",
    fees: str = "0",
    ratio: str | None = None,
) -> Txn:
    assert kind in ("Buy", "Sell", "Div", "Split")
    return Txn(
        id=None,
        date=date.fromisoformat(day),
        type=kind,  # type: ignore[arg-type]
        units=Decimal(units),
        price=Decimal(price),
        fees=Decimal(fees),
        split_ratio=Decimal(ratio) if ratio else None,
    )


@pytest.fixture
def orchid(conn: sqlite3.Connection) -> int:
    return instruments.create(
        conn, name="Orchid Bank", market_code="SGD", category="Dividend"
    )


@pytest.fixture
def northwind(conn: sqlite3.Connection) -> int:
    return instruments.create(
        conn, name="Northwind Tech", market_code="USD", category="Growth"
    )


def test_decimal_text_round_trips(conn: sqlite3.Connection, orchid: int) -> None:
    new_id = transactions.insert(
        conn, orchid, txn("2024-03-01", units="13.9951", price="1234.500000"), None
    )
    stored = conn.execute("SELECT units, price FROM transactions").fetchone()
    assert tuple(stored) == ("13.9951", "1234.500000")
    row = transactions.get(conn, new_id)
    assert row
    assert row.units == Decimal("13.9951")
    assert str(row.price) == "1234.500000"
    assert row.split_ratio is None
    assert (row.instrument_id, row.instrument_name) == (orchid, "Orchid Bank")
    assert (row.market_code, row.remarks) == ("SGD", None)


def test_split_ratio_round_trips(conn: sqlite3.Connection, orchid: int) -> None:
    new_id = transactions.insert(
        conn, orchid, txn("2024-03-01", "Split", "0", "0", ratio="4"), "4 for 1"
    )
    row = transactions.get(conn, new_id)
    assert row
    assert row.split_ratio == Decimal("4")
    assert row.remarks == "4 for 1"


def test_list_for_instrument_is_in_ledger_order(
    conn: sqlite3.Connection, orchid: int, northwind: int
) -> None:
    later = transactions.insert(conn, orchid, txn("2024-05-01", "Sell", "5"), None)
    first = transactions.insert(conn, orchid, txn("2024-01-01"), None)
    transactions.insert(conn, northwind, txn("2024-02-01"), None)
    listed = transactions.list_for_instrument(conn, orchid)
    assert [t.id for t in listed] == [first, later]
    assert compute_position(listed).units == Decimal("5")


def test_list_filtered(conn: sqlite3.Connection, orchid: int, northwind: int) -> None:
    a = transactions.insert(conn, orchid, txn("2023-12-31"), None)
    b = transactions.insert(conn, orchid, txn("2024-01-01", "Div"), None)
    c = transactions.insert(conn, northwind, txn("2024-12-31"), None)
    d = transactions.insert(conn, northwind, txn("2025-01-01"), None)

    def ids(**filters: object) -> list[int | None]:
        rows = transactions.list_filtered(conn, **filters)  # type: ignore[arg-type]
        return [row.id for row in rows]

    assert ids() == [d, c, b, a]
    assert ids(market_code="SGD") == [b, a]
    assert ids(instrument_id=northwind) == [d, c]
    assert ids(type="Div") == [b]
    assert ids(year=2024) == [c, b]
    assert ids(year=2024, market_code="USD", type="Buy") == [c]
    assert ids(limit=2, offset=1) == [c, b]
    assert transactions.years(conn) == [2025, 2024, 2023]


def test_update(conn: sqlite3.Connection, orchid: int) -> None:
    new_id = transactions.insert(conn, orchid, txn("2024-01-01"), "first")
    transactions.update(conn, new_id, txn("2024-02-02", units="7"), "changed")
    row = transactions.get(conn, new_id)
    assert row
    assert (row.date, row.units, row.remarks) == (
        date(2024, 2, 2),
        Decimal("7"),
        "changed",
    )


def test_missing_rows(conn: sqlite3.Connection) -> None:
    assert transactions.get(conn, 99) is None
    with pytest.raises(LookupError):
        transactions.delete(conn, 99)
    with pytest.raises(LookupError):
        transactions.update(conn, 99, txn("2024-01-01"), None)


def test_delete_returns_the_row_and_it_can_be_put_back(
    conn: sqlite3.Connection, orchid: int
) -> None:
    buy = transactions.insert(conn, orchid, txn("2024-01-01"), "opening")
    transactions.insert(conn, orchid, txn("2024-01-01", "Sell", "5"), None)
    before = transactions.get(conn, buy)
    removed = transactions.delete(conn, buy)
    assert removed == before
    assert transactions.get(conn, buy) is None

    restored = transactions.insert(
        conn, removed.instrument_id, removed, removed.remarks
    )
    # Same id, so it keeps its place ahead of the same day's sale.
    assert restored == buy
    assert transactions.get(conn, buy) == before
    compute_position(transactions.list_for_instrument(conn, orchid))


def test_insert_takes_a_new_id_if_the_old_one_is_in_use(
    conn: sqlite3.Connection, orchid: int
) -> None:
    first = transactions.insert(conn, orchid, txn("2024-01-01"), None)
    removed = transactions.delete(conn, first)
    reused = transactions.insert(conn, orchid, txn("2024-02-01"), None)
    assert reused == first
    again = transactions.insert(conn, orchid, removed, None)
    assert again != reused


def test_writes_are_left_for_the_caller_to_commit(
    conn: sqlite3.Connection, db_path: Path, orchid: int
) -> None:
    conn.commit()
    transactions.insert(conn, orchid, txn("2024-01-01"), None)
    other = connect(db_path)
    try:
        assert transactions.list_filtered(other) == []
        conn.rollback()
        assert transactions.list_filtered(conn) == []
    finally:
        other.close()
