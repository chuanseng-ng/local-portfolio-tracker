"""The day's row of history: the totals the summary page shows."""

from __future__ import annotations

import datetime as dt
import sqlite3
from decimal import Decimal

from domain.summary import bucket_for_market, totals
from repository import markets, snapshots

# The summary reads holdings with these, so the two cannot disagree about one.
from routes.portfolio import load_market, rate_to_base


def take_snapshot(conn: sqlite3.Connection, day: dt.date) -> None:
    """Write and commit the row for ``day``.

    As on the summary, a market without an exchange rate is left out, and so is
    a holding without a price. The cash ledger is not built yet: cash is 0.
    """
    buckets = []
    for market in markets.list_markets(conn):
        holdings = load_market(conn, market.code, day)
        found = rate_to_base(conn, market.currency)
        if holdings and found:
            valuations = [holding.valuation for holding in holdings]
            buckets.append(
                bucket_for_market(market.code, market.code, valuations, found[0])
            )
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
