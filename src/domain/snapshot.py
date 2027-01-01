"""The day's row of history: the totals the summary page shows."""

from __future__ import annotations

import datetime as dt
import sqlite3
from decimal import Decimal

# The summary reads holdings with these, so the two cannot disagree about one.
from domain.holdings import load_market, rate_to_base
from domain.summary import bucket_for_market, totals
from repository import markets, snapshots


def take_snapshot(conn: sqlite3.Connection, day: dt.date) -> tuple[str, ...]:
    """Write and commit the row for ``day``.

    As on the summary, a holding without a price is left out. A market without
    an exchange rate cannot be: a row of history without it would understate the
    day for good, so none is written, the skip is noted, and the currencies
    there is no rate for are returned. The cash ledger is not built yet: cash
    is 0.
    """
    buckets = []
    missing: list[str] = []
    for market in markets.list_markets(conn):
        holdings = load_market(conn, market.code, day)
        if not holdings:
            continue
        found = rate_to_base(conn, market.currency)
        if found is None:
            missing.append(market.currency)
            continue
        valuations = [holding.valuation for holding in holdings]
        buckets.append(
            bucket_for_market(market.code, market.code, valuations, found[0])
        )
    if missing:
        snapshots.record_skip(conn, day, tuple(missing))
        conn.commit()
        return tuple(missing)
    total = totals(buckets)
    snapshots.save(
        conn,
        day,
        cost=total.cost,
        value=total.value,
        cash=Decimal(0),
        unrealised=total.unrealised,
        realised=total.realised,
        dividends_collected=total.dividends,
        expected_annual_dividends=total.expected_annual_dividends,
    )
    conn.commit()
    return ()
