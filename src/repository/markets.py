"""The markets: four seeded by the schema, and those the owner adds. The caller
commits."""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Market:
    code: str  # never changes, and is never given to another market
    currency: str
    symbol: str
    label: str  # the name shown on tabs and rows
    hidden: bool = False


@dataclass(frozen=True)
class Recorded:
    """How much is recorded in one market."""

    instruments: int = 0
    transactions: int = 0


_SELECT = "SELECT code, currency, symbol, label, hidden FROM markets"


def _market(row: sqlite3.Row) -> Market:
    return Market(
        row["code"], row["currency"], row["symbol"], row["label"], bool(row["hidden"])
    )


def currency_of(conn: sqlite3.Connection, code: str) -> str:
    row = conn.execute(
        "SELECT currency FROM markets WHERE code = ?", (code,)
    ).fetchone()
    return str(row["currency"])


def list_markets(conn: sqlite3.Connection) -> list[Market]:
    """Every market, hidden ones too, in the owner's order."""
    rows = conn.execute(f"{_SELECT} ORDER BY sort_order, code")
    return [_market(row) for row in rows]


def visible(conn: sqlite3.Connection) -> list[Market]:
    """Those offered on the tabs and the forms that add."""
    return [market for market in list_markets(conn) if not market.hidden]


def get(conn: sqlite3.Connection, code: str) -> Market | None:
    row = conn.execute(f"{_SELECT} WHERE code = ?", (code,)).fetchone()
    return None if row is None else _market(row)


def labels(listed: Sequence[Market]) -> dict[str, str]:
    return {market.code: market.label for market in listed}


def symbols_by_currency(conn: sqlite3.Connection) -> dict[str, str]:
    """Of each currency some market has, the symbol of the first that has it."""
    found: dict[str, str] = {}
    for market in list_markets(conn):
        found.setdefault(market.currency, market.symbol)
    return found


def recorded(conn: sqlite3.Connection) -> dict[str, Recorded]:
    """By code, for the markets with an instrument, archived and expired ones
    included."""
    rows = conn.execute(
        "SELECT i.market_code AS code, COUNT(DISTINCT i.id) AS instruments, "
        "COUNT(t.id) AS transactions FROM instruments i "
        "LEFT JOIN transactions t ON t.instrument_id = i.id GROUP BY i.market_code"
    )
    return {
        row["code"]: Recorded(row["instruments"], row["transactions"]) for row in rows
    }


def label_taken(conn: sqlite3.Connection, label: str, besides: str = "") -> bool:
    row = conn.execute(
        "SELECT 1 FROM markets WHERE label = ? COLLATE NOCASE AND code <> ?",
        (label, besides),
    ).fetchone()
    return row is not None


def _new_code(conn: sqlite3.Connection, currency: str) -> str:
    """Random, so that the code of a removed market does not come back: a link or
    an open page would then lead to another market."""
    while True:
        code = f"{currency}-{secrets.token_hex(4)}"
        if get(conn, code) is None:
            return code


def create(
    conn: sqlite3.Connection,
    *,
    currency: str,
    symbol: str,
    label: str,
    code: str | None = None,
) -> str:
    """Add a market after the others and return its code. ``code`` is given only
    to bring back a seeded one."""
    code = code or _new_code(conn, currency)
    last = _renumber(conn)
    conn.execute(
        "INSERT INTO markets (code, currency, symbol, label, sort_order) "
        "VALUES (?, ?, ?, ?, ?)",
        (code, currency, symbol, label, last + 1),
    )
    return code


def _renumber(conn: sqlite3.Connection) -> int:
    """Number the order 1 up, whatever it held, and return the last number."""
    codes = [market.code for market in list_markets(conn)]
    reorder(conn, codes)
    return len(codes)


def update(
    conn: sqlite3.Connection, code: str, *, currency: str, symbol: str, label: str
) -> None:
    conn.execute(
        "UPDATE markets SET currency = ?, symbol = ?, label = ? WHERE code = ?",
        (currency, symbol, label, code),
    )


def set_hidden(conn: sqlite3.Connection, code: str, hidden: bool) -> None:
    conn.execute("UPDATE markets SET hidden = ? WHERE code = ?", (int(hidden), code))


def delete(conn: sqlite3.Connection, code: str) -> None:
    conn.execute("DELETE FROM markets WHERE code = ?", (code,))
    _renumber(conn)


def reorder(conn: sqlite3.Connection, codes: Sequence[str]) -> None:
    conn.executemany(
        "UPDATE markets SET sort_order = ? WHERE code = ?",
        [(place, code) for place, code in enumerate(codes, 1)],
    )
