"""Priced positions read from the database, shared by the pages and the daily
snapshot, so that the two cannot disagree about one."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from domain.conversion import BASE_CURRENCY, rate_pair
from domain.earned import Event, events
from domain.ledger import Valuation, compute_position, value
from domain.pricing import (
    ChosenDividend,
    Price,
    adjust_price_for_splits,
    choose_dividend,
    choose_price,
)
from repository import instruments, markets, prices, transactions
from repository.instruments import Instrument

# A feed price older than this is flagged.
OLD_AFTER = timedelta(days=4)
# When the feed last spoke of dividends is said once it is longer ago than this.
CHECK_OLD_AFTER = timedelta(days=7)


@dataclass(frozen=True)
class Holding:
    instrument: Instrument
    valuation: Valuation
    used: Price | None  # the price the holding is valued with
    unused: Price | None  # the other one, when there are both
    price_date: date | None  # of the price in use
    old: bool  # that price is more than a few days old
    stale: bool  # the latest fetch of it failed
    unchecked: bool  # has a ticker the feed has never answered for
    traded: bool  # has at least one transaction
    split_adjusted: bool  # the price is from before a split, and divided by it
    converted_from: str | None  # the currency the price in use was quoted in
    dividend: ChosenDividend  # the yearly one per unit that is expected
    dividend_split_adjusted: bool  # the feed's is from before a split
    dividend_checked: date | None  # when the feed last said, if over a week ago
    own_dividend: Decimal | None  # the owner's figure, per present-day unit
    own_dividend_split_adjusted: bool  # it was typed before a split
    own_dividend_undated_split: bool  # it has no date, and there is a split
    events: tuple[Event, ...]  # its dividends and sales, dated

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

    def per_unit(
        source: Literal["manual", "feed"], amount: Decimal, day: date | None
    ) -> Price:
        amount, adjusted = adjust_price_for_splits(amount, day, history)
        return Price(source, amount, day, adjusted)

    manual = instrument.manual_price
    feed = (
        None if instrument.unlisted else prices.latest_feed_price(conn, instrument.id)
    )
    used, unused = choose_price(
        None
        if manual is None
        else per_unit("manual", manual, instrument.manual_price_date),
        per_unit("feed", *feed) if feed else None,
    )
    source = used.source if used else None
    # Per present-day unit, as a price is: a split since the feed was asked.
    # An unlisted one's yearly dividend is only ever the owner's figure.
    feed_dividend = None if instrument.unlisted else instrument.feed_dividend
    checked = None if instrument.unlisted else instrument.feed_dividend_checked
    dividend_split = False
    if feed_dividend and feed_dividend.per_unit is not None:
        amount, dividend_split = adjust_price_for_splits(
            feed_dividend.per_unit, checked, history
        )
        feed_dividend = replace(feed_dividend, per_unit=amount)
    # The stored figure is left as typed, so that undoing or editing a split
    # needs nothing put back.
    own_dividend, own_split = instrument.annual_dividend_per_unit, False
    if own_dividend is not None:
        own_dividend, own_split = adjust_price_for_splits(
            own_dividend, instrument.dividend_date, history
        )
    dividend = choose_dividend(
        own_dividend,
        instrument.dividend_date,
        feed_dividend,
        today=today,
    )
    valuation = value(
        compute_position(history),
        used.amount if used and source == "manual" else None,
        used.amount if used and source == "feed" else None,
        dividend.per_unit,
    )
    price_date = used.date if used else None
    # Only what is still held, and is priced by the feed, can be behind; a
    # price the owner typed is never flagged.
    shown = price_date if valuation.position.units and source == "feed" else None
    old = bool(shown and today - shown > OLD_AFTER)
    # Without a ticker nothing is fetched, so nothing can be stale.
    stale = bool(shown and instrument.ticker and instrument.last_fetch_failed_on)
    unchecked = bool(instrument.ticker and not instrument.ticker_checked)
    quoted = instrument.ticker_currency
    converted = (
        quoted
        if source == "feed"
        and quoted
        and quoted != markets.currency_of(conn, instrument.market_code)
        else None
    )
    return Holding(
        instrument,
        valuation,
        used,
        unused,
        price_date,
        old,
        stale,
        unchecked,
        bool(history),
        bool(used and used.split_adjusted),
        converted,
        dividend,
        dividend_split,
        checked if checked and today - checked > CHECK_OLD_AFTER else None,
        own_dividend,
        own_split,
        # Nothing says whether it is from before the split, so it is not guessed.
        own_dividend is not None
        and instrument.dividend_date is None
        and any(txn.type == "Split" for txn in history),
        tuple(events(history)),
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
