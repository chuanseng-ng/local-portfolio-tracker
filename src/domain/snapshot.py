"""The day's row of history: the totals the summary page shows."""

from __future__ import annotations

import datetime as dt
import sqlite3

from domain.conversion import rate_book
from domain.earned import in_base

# The summary reads holdings with these, so the two cannot disagree about one.
from domain.holdings import load_market, rate_to_base, rates_to_base
from domain.net_worth import Bucket, net_worth
from domain.summary import bucket_for_market, totals
from repository import cash_entries, markets, other_assets, snapshots


def take_snapshot(conn: sqlite3.Connection, day: dt.date) -> tuple[str, ...]:
    """``write_snapshot``, committed.

    The write lock is taken before anything is read, so that the row is never
    of records that were replaced while it was worked out, as by a restore.
    """
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        missing = write_snapshot(conn, day)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return missing


def write_snapshot(conn: sqlite3.Connection, day: dt.date) -> tuple[str, ...]:
    """Write the row for ``day``. The caller commits.

    As on the summary, a holding without a price is left out. A market or an
    other holding without an exchange rate cannot be: a row of history without
    it would understate the day for good, so none is written, the skip is noted,
    and the currencies there is no rate for are returned. Cash is the ledger's
    balance.

    Cost and value are those of the listed holdings, the other holdings and the
    cash together, as the spreadsheet's history rows have them; CPF and SRS are
    no part of them.
    """
    buckets = []
    missing: list[str] = []
    listed = markets.list_markets(conn)
    book = rate_book(conn, [market.currency for market in listed])
    for market in listed:
        holdings = load_market(conn, market.code, day)
        if not holdings:
            continue
        found = rate_to_base(conn, market.currency)
        if found is None:
            missing.append(market.currency)
            continue
        valuations = [holding.valuation for holding in holdings]
        earned = [event for holding in holdings for event in holding.events]
        realised, dividends, _ = in_base(earned, market.currency, book)
        buckets.append(
            bucket_for_market(
                market.code,
                market.code,
                valuations,
                found[0],
                realised=realised,
                dividends=dividends,
            )
        )
    funds = other_assets.funds(conn)
    held = {fund.currency for fund in funds}
    rates = rates_to_base(conn, held)
    missing += sorted(held - rates.keys() - set(missing))
    if missing:
        snapshots.record_skip(conn, day, tuple(missing))
        return tuple(missing)
    total = totals(buckets)
    worth = net_worth(
        Bucket(total.cost, total.value),
        funds,
        [],  # CPF and SRS are not in a row of history
        cash_entries.balance(conn),
        {currency: rate for currency, (rate, _) in rates.items()},
        day,
    )
    snapshots.save(
        conn,
        day,
        cost=worth.invested_cost,
        value=worth.invested_value,
        cash=worth.cash,
        # Value less cost, each to cents. Cash adds the same to both.
        unrealised=worth.invested_value - worth.invested_cost,
        realised=total.realised,
        dividends_collected=total.dividends,
        expected_annual_dividends=total.expected_annual_dividends,
    )
    return ()
