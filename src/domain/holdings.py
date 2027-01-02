"""Priced positions read from the database, shared by the pages and the daily
snapshot, so that the two cannot disagree about one."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from domain.conversion import BASE_CURRENCY, rate_pair
from domain.ledger import Valuation, compute_position, value
from domain.pricing import adjust_price_for_splits
from repository import instruments, markets, prices, transactions
from repository.instruments import Instrument

# A feed price older than this is flagged.
OLD_AFTER = timedelta(days=4)


@dataclass(frozen=True)
class Holding:
    instrument: Instrument
    valuation: Valuation
    price_date: date | None  # of the feed price, when that is the one used
    old: bool  # that price is more than a few days old
    stale: bool  # the latest fetch of it failed
    unchecked: bool  # has a ticker the feed has never answered for
    traded: bool  # has at least one transaction
    split_adjusted: bool  # the price is from before a split, and divided by it
    converted_from: str | None  # the currency the price in use was quoted in

    @property
    def closed(self) -> bool:
        return not self.valuation.position.units

    @property
    def unpriced(self) -> bool:
        return not self.closed and self.valuation.last_price is None


def load_holding(
    conn: sqlite3.Connection, instrument: Instrument, today: date
) -> Holding:
    history = transactions.list_for_instrument(conn, instrument.id)
    feed = prices.latest_feed_price(conn, instrument.id)
    manual = instrument.manual_price
    feed_price = feed[0] if feed else None
    adjusted = False
    # Only the price that will be used can be the one to tag.
    if manual is not None:
        manual, adjusted = adjust_price_for_splits(
            manual, instrument.manual_price_date, history
        )
    elif feed:
        feed_price, adjusted = adjust_price_for_splits(feed[0], feed[1], history)
    valuation = value(
        compute_position(history),
        manual,
        feed_price,
        instrument.annual_dividend_per_unit,
    )
    price_date = feed[1] if feed and valuation.price_source == "feed" else None
    # Only what is still held, and has a price from the feed, can be behind.
    shown = price_date if valuation.position.units else None
    old = bool(shown and today - shown > OLD_AFTER)
    # Without a ticker nothing is fetched, so nothing can be stale.
    stale = bool(shown and instrument.ticker and instrument.last_fetch_failed_on)
    unchecked = bool(instrument.ticker and not instrument.ticker_checked)
    quoted = instrument.ticker_currency
    converted = (
        quoted
        if price_date
        and quoted
        and quoted != markets.currency_of(conn, instrument.market_code)
        else None
    )
    return Holding(
        instrument,
        valuation,
        price_date,
        old,
        stale,
        unchecked,
        bool(history),
        adjusted,
        converted,
    )


def load_market(
    conn: sqlite3.Connection, market_code: str, today: date
) -> list[Holding]:
    """Every instrument of a market that has transactions, by name."""
    listed = instruments.list_by_market(conn, market_code, include_archived=True)
    holdings = (load_holding(conn, instrument, today) for instrument in listed)
    return [holding for holding in holdings if holding.traded]


def rates_to_base(
    conn: sqlite3.Connection, currencies: Iterable[str]
) -> dict[str, tuple[Decimal, date | None]]:
    """``rate_to_base`` of each; one with no rate is not in the answer."""
    found = {c: rate_to_base(conn, c) for c in currencies}
    return {c: rate for c, rate in found.items() if rate}


def rate_to_base(
    conn: sqlite3.Connection, currency: str
) -> tuple[Decimal, date | None] | None:
    """What one unit of ``currency`` is worth in the base currency, if known.

    With it, the day the rate is from; the base currency needs none.
    """
    if currency == BASE_CURRENCY:
        return Decimal(1), None
    return prices.latest_rate(conn, rate_pair(currency))
