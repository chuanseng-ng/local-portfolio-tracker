"""The markets seeded by the schema."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class Market:
    code: str
    currency: str
    symbol: str


def list_markets(conn: sqlite3.Connection) -> list[Market]:
    rows = conn.execute(
        "SELECT code, currency, symbol FROM markets ORDER BY sort_order"
    )
    return [Market(row["code"], row["currency"], row["symbol"]) for row in rows]
