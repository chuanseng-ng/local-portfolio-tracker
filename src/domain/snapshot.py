"""The day's row of history: the totals the summary page shows."""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3

# The summary reads holdings with these, so the two cannot disagree about one.
from domain.holdings import load_market, rate_to_base, rates_to_base
from domain.net_worth import Bucket, net_worth
from domain.summary import bucket_for_market, totals
from repository import cash_entries, markets, other_assets, snapshots

log = logging.getLogger(__name__)


def take_snapshot(conn: sqlite3.Connection, day: dt.date) -> tuple[str, ...]:
    """Write and commit the row for ``day``.

    As on the summary, a holding without a price is left out. A market without
    an exchange rate cannot be: a row of history without it would understate the
    day for good, so none is written, the skip is noted, and the currencies
    there is no rate for are returned. Cash is the ledger's balance.

    Cost and value are those of the listed holdings, the unlisted funds and the
    cash together, as the spreadsheet's history rows have them; CPF and SRS are
    no part of them. A fund whose currency has no rate is left out, as on the
    pages.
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
    funds = other_assets.funds(conn)
    rates = rates_to_base(conn, {fund.currency for fund in funds})
    worth = net_worth(
        Bucket(total.cost, total.value),
        funds,
        [],  # CPF and SRS are not in a row of history
        cash_entries.balance(conn),
        {currency: rate for currency, (rate, _) in rates.items()},
        day,
    )
    if worth.left_out:
        log.warning(
            "Unlisted funds left out of the snapshot for want of a rate: %d",
            len(worth.left_out),
        )
    snapshots.save(
        conn,
        day,
        cost=worth.invested_cost,
        value=worth.invested_value,
        cash=worth.cash,
        # Value less cost. Cash adds the same to both, and the listed part is the
        # summary's own figure, so that the two agree to the last digit.
        unrealised=total.unrealised + worth.unlisted.value - worth.unlisted.cost,
        realised=total.realised,
        dividends_collected=total.dividends,
        expected_annual_dividends=total.expected_annual_dividends,
    )
    conn.commit()
    return ()
